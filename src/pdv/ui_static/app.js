(() => {
  'use strict';

  const root = document.querySelector('#app');
  const csrfCookie = () => document.cookie.split('; ').find(row => row.startsWith('pdv_csrf='))?.split('=').slice(1).join('') || '';
  const savedTheme = localStorage.getItem('pdv-theme');
  const state = {
    csrf: sessionStorage.getItem('pdv_csrf') || csrfCookie(),
    me: null,
    cart: [],
    selectedSession: null,
    selectedGroupId: '',
    products: [],
    theme: savedTheme === 'dark' ? 'dark' : 'light',
    adminPanel: null,
    resetUserId: null,
    catalogEditingProductId: null,
    catalogFilterGroupId: '',
    reportDate: '',
    toast: null,
    dialog: null,
    toastTimeout: null,
    kitchenTimerId: null,
  };

  const money = cents => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format((cents || 0) / 100);
  const esc = value => String(value ?? '').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
  const id = () => crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
  const can = permission => state.me?.permissions?.includes(permission);
  const setNotice = (text, kind = 'success') => showToast(text, kind);
  const productImage = (product, className = 'product-image') => product.image_url
    ? `<img class="${className}" src="${esc(product.image_url)}" alt="" loading="lazy">`
    : `<span class="${className} product-image-empty" aria-hidden="true">Sem imagem</span>`;

  function renderToast() {
    root.querySelector('#app-toast')?.remove();
    if (!state.toast) return;
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="app-toast ${esc(state.toast.kind)}" id="app-toast" role="status" aria-live="polite">${esc(state.toast.text)}</div>`,
    );
  }

  function showToast(text, kind = 'success') {
    state.toast = { text, kind };
    renderToast();
    window.clearTimeout(state.toastTimeout);
    state.toastTimeout = window.setTimeout(() => {
      state.toast = null;
      renderToast();
    }, 5000);
  }

  function dismissDialog(confirmed) {
    const dialog = state.dialog;
    state.dialog = null;
    renderDialog();
    dialog?.opener?.focus?.();
    dialog?.resolve(confirmed);
  }

  function renderDialog() {
    root.querySelector('#app-dialog')?.remove();
    if (!state.dialog) return;
    const confirmClass = state.dialog.destructive ? 'danger' : 'primary';
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="dialog-backdrop" id="app-dialog"><section class="app-dialog" role="alertdialog" aria-modal="true" aria-labelledby="dialog-title" aria-describedby="dialog-message" tabindex="-1"><h2 id="dialog-title">${esc(state.dialog.title)}</h2><p id="dialog-message">${esc(state.dialog.message)}</p><div class="dialog-actions"><button class="secondary" data-dialog-cancel>${esc(state.dialog.cancelLabel)}</button><button class="${confirmClass}" data-dialog-confirm>${esc(state.dialog.confirmLabel)}</button></div></section></div>`,
    );
    const dialog = root.querySelector('#app-dialog');
    dialog.querySelector('[data-dialog-cancel]').addEventListener('click', () => dismissDialog(false));
    dialog.querySelector('[data-dialog-confirm]').addEventListener('click', () => dismissDialog(true));
    dialog.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        dismissDialog(false);
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = [...dialog.querySelectorAll('button:not([disabled])')];
      const first = focusable[0];
      const last = focusable.at(-1);
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    window.requestAnimationFrame(() => dialog.querySelector('[data-dialog-confirm]').focus());
  }

  function confirmAction({ title, message, confirmLabel, destructive = false }) {
    return new Promise(resolve => {
      state.dialog = { title, message, confirmLabel, cancelLabel: 'Cancelar', destructive, resolve, opener: document.activeElement };
      renderDialog();
    });
  }

  function setTheme(theme) {
    state.theme = theme;
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('pdv-theme', theme);
  }

  setTheme(state.theme);

  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body && !(options.body instanceof FormData) && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
    if (!['GET', 'HEAD'].includes((options.method || 'GET').toUpperCase())) headers['X-CSRF-Token'] = state.csrf;
    const response = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'same-origin' });
    if (response.status === 204) return null;
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) {
        state.me = null;
        state.csrf = '';
        sessionStorage.removeItem('pdv_csrf');
        renderLogin();
        showToast('Sua sessão expirou. Entre novamente.', 'error');
      }
      throw new Error(body.error?.message || 'Não foi possível concluir a operação.');
    }
    return body.data;
  }

  function page(title, description, content, actions = '') {
    return `<section><div class="view-heading"><div><h1>${esc(title)}</h1><p>${esc(description)}</p></div>${actions}</div>${content}</section>`;
  }

  function nav(active) {
    const items = [
      ['tables', 'Mesas', 'tables:view'],
      ['kitchen', 'Cozinha', 'kitchen:view'],
      ['notifications', 'Avisos', null],
      ['catalog', 'Catálogo', 'products:read'],
      ['admin', 'Administração', 'users:manage'],
      ['reports', 'Relatórios', 'reports:view'],
    ].filter(([, , permission]) => !permission || can(permission));
    return `<nav class="nav" aria-label="Navegação principal"><div class="nav-links">${items.map(([key, label]) => `<button data-nav="${key}" ${key === active ? 'aria-current="page"' : ''}>${label}</button>`).join('')}</div></nav>`;
  }

  function shell(active, content) {
    if (active !== 'kitchen') stopKitchenTimers();
    const themeLabel = state.theme === 'dark' ? 'Ativar modo claro' : 'Ativar modo escuro';
    root.innerHTML = `<header class="app-header"><span class="brand">PDV Restaurante</span><div class="user-actions"><button class="theme-switch" data-theme-toggle role="switch" aria-checked="${state.theme === 'dark'}" aria-label="${themeLabel}"><span aria-hidden="true"></span></button><span>${esc(state.me.user.display_name)}</span><button data-action="logout">Sair</button></div></header><div class="layout">${nav(active)}<main class="content ${active === 'kitchen' ? 'kitchen-content' : ''}" id="main-content" tabindex="-1">${content}</main></div>`;
    root.querySelectorAll('[data-nav]').forEach(button => button.addEventListener('click', () => {
      state.toast = null;
      if (button.dataset.nav === 'admin') state.adminPanel = null;
      routes[button.dataset.nav]();
    }));
    root.querySelector('[data-action="logout"]')?.addEventListener('click', logout);
    root.querySelector('[data-theme-toggle]')?.addEventListener('click', event => {
      const nextTheme = state.theme === 'dark' ? 'light' : 'dark';
      setTheme(nextTheme);
      event.currentTarget.setAttribute('aria-checked', String(nextTheme === 'dark'));
      event.currentTarget.setAttribute(
        'aria-label',
        nextTheme === 'dark' ? 'Ativar modo claro' : 'Ativar modo escuro',
      );
    });
    renderToast();
    renderDialog();
  }

  function renderLogin() {
    stopKitchenTimers();
    root.innerHTML = `<main class="login"><form class="login-card" id="login-form"><h1>Entrar no PDV</h1><p>Use sua credencial individual.</p><label>Usuário<input name="username" autocomplete="username" required></label><label>Senha<input type="password" name="password" autocomplete="current-password" required minlength="8"></label><button class="primary">Entrar</button></form></main>`;
    renderToast();
    document.querySelector('#login-form').addEventListener('submit', async event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      const button = event.currentTarget.querySelector('button');
      button.disabled = true;
      try {
        const data = await api('/auth/login', { method: 'POST', body: JSON.stringify({ username: form.get('username'), password: form.get('password') }) });
        state.csrf = data.csrf_token;
        sessionStorage.setItem('pdv_csrf', state.csrf);
        state.me = { user: data.user, permissions: data.permissions };
        state.toast = null;
        initialRoute();
      } catch (error) {
        renderLogin();
        showToast(error.message, 'error');
      } finally {
        button.disabled = false;
      }
    });
  }

  async function logout() {
    try {
      await api('/auth/logout', { method: 'POST' });
    } finally {
      state.me = null;
      state.csrf = '';
      state.cart = [];
      sessionStorage.removeItem('pdv_csrf');
      renderLogin();
    }
  }

  async function renderTables() {
    try {
      const tables = await api('/tables');
      shell('tables', page('Mesas', 'Abra uma sessão ou continue o atendimento.', `<div class="grid table-grid">${tables.map(table => `<button class="card table-card ${table.open_session ? 'open' : ''}" data-table="${table.id}" ${!table.active ? 'disabled' : ''}><div class="table-card-heading"><strong>Mesa ${esc(table.label)}</strong>${table.open_session ? `<span class="table-consumption">${money(table.open_session.consumption_total_cents)}</span>` : ''}</div>${table.open_session ? `<span class="badge received">Em atendimento</span><span class="muted">${esc(table.open_session.assigned_to?.display_name || 'Sem responsável')}</span>` : '<span class="muted">Disponível</span>'}</button>`).join('') || '<p class="empty">Nenhuma mesa cadastrada.</p>'}</div>`));
      root.querySelectorAll('[data-table]').forEach(button => button.addEventListener('click', () => chooseTable(button.dataset.table, tables)));
    } catch (error) {
      shell('tables', page('Mesas', 'Abra uma sessão ou continue o atendimento.', '<p class="empty">Não foi possível carregar as mesas.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function chooseTable(tableId, tables) {
    const table = tables.find(item => item.id === tableId);
    try {
      if (!table.open_session) {
        const session = await api(`/tables/${tableId}/sessions`, { method: 'POST', body: '{}' });
        state.selectedSession = session.session_id;
      } else {
        state.selectedSession = table.open_session.id;
      }
      state.cart = [];
      state.selectedGroupId = '';
      await renderOrder();
    } catch (error) {
      await renderTables();
      showToast(error.message, 'error');
    }
  }

  function cartTotal() {
    return state.cart.reduce((sum, item) => sum + item.price_cents * item.quantity, 0);
  }

  async function renderOrder() {
    try {
      const filter = state.selectedGroupId ? `&group_id=${encodeURIComponent(state.selectedGroupId)}` : '';
      const [session, products, groups] = await Promise.all([
        api(`/table-sessions/${state.selectedSession}`),
        api(`/products?available_only=true${filter}`),
        api('/product-groups'),
      ]);
      state.products = products;
      const activeGroups = groups.filter(group => group.active);
      if (state.selectedGroupId && !activeGroups.some(group => group.id === state.selectedGroupId)) state.selectedGroupId = '';
      const menu = products.map(product => `<button class="card product-card" data-product="${product.id}">${productImage(product, 'product-card-image')}<span class="product-card-copy"><strong>${esc(product.name)}</strong><span class="muted">${esc(product.group_name)}</span><span class="price">${money(product.price_cents)}</span></span></button>`).join('') || '<p class="empty">Não há produtos disponíveis neste grupo.</p>';
      const cart = state.cart.map((item, index) => `<div class="cart-item"><span>${esc(item.name)} <span class="quantity">× ${item.quantity}</span></span><span>${money(item.price_cents * item.quantity)}</span><button class="danger" aria-label="Remover ${esc(item.name)}" data-remove="${index}">Remover</button></div>`).join('') || '<p class="muted">Selecione produtos para o pedido.</p>';
      const orders = session.orders.map(order => `<article class="card order"><div class="order-heading"><h3>Pedido ${esc(order.id.slice(-6))}</h3><span class="badge ${esc(order.status.toLowerCase())}">${esc(order.status)}</span></div><div class="order-items">${order.items.map(item => `<div class="order-item"><div><strong>${esc(item.product_name)}</strong><span class="muted">Quantidade: ${item.quantity} · ${money(item.line_total_cents)}</span></div><div class="item-status"><span class="badge ${esc(item.status.toLowerCase())}">${esc(item.status)}</span>${item.status === 'READY' && can('orders:deliver') ? `<button class="secondary" data-deliver="${order.id}|${item.id}|${item.version}">Entregar</button>` : ''}</div></div>`).join('')}</div><strong class="order-total">Total ${money(order.total_cents)}</strong></article>`).join('');
      const confirmedTotal = session.orders.reduce(
        (total, order) => total + (order.status === 'CANCELLED' ? 0 : order.total_cents),
        0,
      );
      const filterControl = `<label class="menu-filter">Grupo do cardápio<select id="group-filter"><option value="">Todos os grupos</option>${activeGroups.map(group => `<option value="${group.id}" ${group.id === state.selectedGroupId ? 'selected' : ''}>${esc(group.name)}</option>`).join('')}</select></label>`;
      const closeButton = can('tables:close') ? `<button class="danger" id="close-table" ${state.cart.length ? 'disabled aria-describedby="close-table-help"' : ''}>Finalizar mesa e liberar</button><span class="form-help" id="close-table-help">A mesa só é liberada quando todos os itens estão entregues ou cancelados.</span>` : '';
      shell('tables', page('Pedido da mesa', 'O pedido só é confirmado após resposta do servidor.', `<div class="two-col"><div><div class="menu-title"><h2>Cardápio</h2>${filterControl}</div><div class="grid product-grid">${menu}</div><hr class="divider"><h2>Pedidos confirmados</h2><div class="list">${orders || '<p class="empty">Nenhum pedido confirmado.</p>'}</div></div><div class="order-sidebar"><section class="card session-total" aria-live="polite"><span>Total acumulado da mesa</span><strong>${money(confirmedTotal)}</strong><span class="muted">Pedidos confirmados até agora</span></section><aside class="card cart"><h2>Novo pedido</h2><div class="cart-list">${cart}</div><div class="cart-total"><span>Total deste pedido</span><span>${money(cartTotal())}</span></div><button class="primary" id="submit-order" ${state.cart.length ? '' : 'disabled'}>Confirmar pedido</button>${closeButton}<button class="secondary" id="back-tables">Voltar às mesas</button></aside></div></div>`));
      root.querySelector('#group-filter')?.addEventListener('change', event => {
        state.selectedGroupId = event.currentTarget.value;
        renderOrder();
      });
      root.querySelectorAll('[data-product]').forEach(button => button.addEventListener('click', () => addProduct(button.dataset.product)));
      root.querySelectorAll('[data-remove]').forEach(button => button.addEventListener('click', () => {
        state.cart.splice(Number(button.dataset.remove), 1);
        renderOrder();
      }));
      root.querySelectorAll('[data-deliver]').forEach(button => button.addEventListener('click', () => deliver(button.dataset.deliver)));
      root.querySelector('#submit-order')?.addEventListener('click', submitOrder);
      root.querySelector('#close-table')?.addEventListener('click', () => closeTable(session.version));
      root.querySelector('#back-tables').addEventListener('click', renderTables);
    } catch (error) {
      renderTables();
      showToast(error.message, 'error');
    }
  }

  function addProduct(productId) {
    const product = state.products.find(item => item.id === productId);
    const existing = state.cart.find(item => item.id === productId);
    if (existing) existing.quantity += 1;
    else state.cart.push({ id: product.id, name: product.name, price_cents: product.price_cents, quantity: 1, options: [] });
    renderOrder();
  }

  async function submitOrder() {
    const button = root.querySelector('#submit-order');
    button.disabled = true;
    try {
      await api('/orders', { method: 'POST', headers: { 'Idempotency-Key': id() }, body: JSON.stringify({ session_id: state.selectedSession, items: state.cart.map(item => ({ product_id: item.id, quantity: item.quantity, options: item.options })) }) });
      state.cart = [];
      setNotice('Pedido confirmado.');
      await renderOrder();
    } catch (error) {
      showToast(error.message, 'error');
      button.disabled = false;
    }
  }

  async function closeTable(version) {
    if (state.cart.length) {
      showToast('Remova ou confirme o rascunho antes de finalizar a mesa.', 'error');
      return;
    }
    const confirmed = await confirmAction({
      title: 'Finalizar mesa',
      message: 'Itens pendentes impedem a liberação. Confirme somente quando todos estiverem entregues ou cancelados.',
      confirmLabel: 'Finalizar mesa',
      destructive: true,
    });
    if (!confirmed) return;
    try {
      await api(`/table-sessions/${state.selectedSession}/close`, { method: 'POST', body: JSON.stringify({ expected_version: Number(version) }) });
      state.selectedSession = null;
      state.selectedGroupId = '';
      setNotice('Mesa finalizada e liberada.');
      await renderTables();
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  async function deliver(value) {
    const [orderId, itemId, version] = value.split('|');
    const confirmed = await confirmAction({
      title: 'Confirmar entrega',
      message: 'Marque este item como entregue à mesa.',
      confirmLabel: 'Confirmar entrega',
    });
    if (!confirmed) return;
    try {
      await api(`/orders/${orderId}/items/${itemId}/deliver`, { method: 'POST', body: JSON.stringify({ expected_version: Number(version) }) });
      setNotice('Item entregue.');
      await renderOrder();
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  function kitchenScrollPosition() {
    return {
      boardLeft: root.querySelector('.kitchen-board')?.scrollLeft || 0,
      windowY: window.scrollY,
    };
  }

  function restoreKitchenScroll(position) {
    if (!position) return;
    window.requestAnimationFrame(() => {
      root.querySelector('.kitchen-board')?.scrollTo({ left: position.boardLeft, behavior: 'auto' });
      window.scrollTo({ top: position.windowY, behavior: 'auto' });
    });
  }

  function stopKitchenTimers() {
    if (state.kitchenTimerId === null) return;
    window.clearInterval(state.kitchenTimerId);
    state.kitchenTimerId = null;
  }

  function formatKitchenElapsed(startedAt) {
    const startedMilliseconds = Date.parse(startedAt);
    if (Number.isNaN(startedMilliseconds)) return '00:00';
    const elapsedSeconds = Math.max(0, Math.floor((Date.now() - startedMilliseconds) / 1000));
    const minutes = Math.floor(elapsedSeconds / 60);
    const seconds = elapsedSeconds % 60;
    return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
  }

  function updateKitchenTimers() {
    root.querySelectorAll('[data-kitchen-started-at]').forEach(timer => {
      timer.textContent = formatKitchenElapsed(timer.dataset.kitchenStartedAt);
    });
  }

  function startKitchenTimers() {
    stopKitchenTimers();
    updateKitchenTimers();
    if (root.querySelector('[data-kitchen-started-at]')) {
      state.kitchenTimerId = window.setInterval(updateKitchenTimers, 1000);
    }
  }

  async function renderKitchen(scrollPosition = null) {
    try {
      const tickets = await api('/kitchen/tickets');
      const activeTickets = tickets.filter(ticket => ticket.state !== 'READY' && ticket.state !== 'CANCELLED');
      const board = activeTickets.map(ticket => `<article class="card ticket kitchen-ticket"><div class="ticket-header"><div><h3>Mesa ${esc(ticket.table_label)}</h3><p class="muted">Comanda ${esc(ticket.id.slice(-6))}</p></div><div class="ticket-meta"><time class="kitchen-timer" data-kitchen-started-at="${esc(ticket.started_at || ticket.created_at)}" role="timer" aria-label="Tempo de preparo">00:00</time><span class="badge ${esc(ticket.state.toLowerCase())}">${esc(ticket.state)}</span></div></div>${ticket.items.map(item => `<div class="ticket-item"><strong>${esc(item.product_name)} × ${item.quantity}</strong>${item.note ? `<span class="muted">${esc(item.note)}</span>` : ''}<span class="badge ${esc(item.status.toLowerCase())}">${esc(item.status)}</span>${['RECEIVED', 'PREPARING'].includes(item.status) ? `<button class="primary" data-ready="${ticket.id}|${item.id}|${item.version}">Concluir item</button>` : ''}</div>`).join('')}</article>`).join('') || '<p class="empty">Sem comandas ativas.</p>';
      shell('kitchen', `<section class="kitchen-screen"><div class="view-heading"><div><h1>Cozinha</h1><p>Acompanhe e conclua itens por setor.</p></div></div><div class="kitchen-board" aria-label="Comandas ativas">${board}</div></section>`);
      root.querySelectorAll('[data-ready]').forEach(button => button.addEventListener('click', () => kitchenReady(button.dataset.ready)));
      startKitchenTimers();
      restoreKitchenScroll(scrollPosition);
    } catch (error) {
      stopKitchenTimers();
      shell('kitchen', page('Cozinha', 'Acompanhe e conclua itens por setor.', '<p class="empty">Não foi possível carregar as comandas.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function kitchenReady(value) {
    const confirmed = await confirmAction({
      title: 'Concluir item',
      message: 'Marque este item como pronto para retirada.',
      confirmLabel: 'Concluir item',
    });
    if (!confirmed) return;
    const [ticket, item, version] = value.split('|');
    const scrollPosition = kitchenScrollPosition();
    try {
      await api(`/kitchen/tickets/${ticket}/items/${item}/ready`, { method: 'POST', body: JSON.stringify({ expected_version: Number(version), command_id: id(), confirmed: true }) });
      renderKitchen(scrollPosition);
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  async function renderNotifications() {
    try {
      const notifications = await api('/notifications?unread_only=true');
      shell('notifications', page('Avisos', 'Itens prontos aguardando retirada.', `<div class="list">${notifications.map(note => `<article class="card notification"><div class="notification-copy"><strong>${esc(note.payload.item_name || note.type)}</strong><span class="muted">Pedido Mesa ${esc(note.table_label || 'não identificada')}</span></div><button class="secondary" data-read="${note.id}">Marcar como lido</button></article>`).join('') || '<p class="empty">Nenhum aviso pendente.</p>'}</div>`));
      root.querySelectorAll('[data-read]').forEach(button => button.addEventListener('click', async () => {
        try {
          await api(`/notifications/${button.dataset.read}/read`, { method: 'POST', body: '{}' });
          setNotice('Aviso marcado como lido.');
          renderNotifications();
        } catch (error) {
          showToast(error.message, 'error');
        }
      }));
    } catch (error) {
      shell('notifications', page('Avisos', 'Itens prontos aguardando retirada.', '<p class="empty">Não foi possível carregar os avisos.</p>'));
      showToast(error.message, 'error');
    }
  }

  function parseCents(value) {
    const normalized = String(value || '').trim().replace(',', '.');
    if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
    const [whole, fraction = ''] = normalized.split('.');
    return Number(whole) * 100 + Number(`${fraction}00`.slice(0, 2));
  }

  async function renderCatalog() {
    try {
      const [products, groups, stations] = await Promise.all([api('/products'), api('/product-groups'), api('/stations')]);
      const groupForm = can('products:create') ? `<form id="group-form" class="card form-card"><h2>Novo grupo</h2><div class="form-grid"><label>Nome do grupo<input name="name" required></label></div><button class="secondary">Cadastrar grupo</button></form>` : '';
      const productForm = can('products:create') ? `<form id="product-form" class="card form-card"><h2>Novo produto</h2><div class="form-grid"><label>Nome<input name="name" required></label><label>Preço (R$)<input name="price" inputmode="decimal" placeholder="Ex.: 32,50" aria-describedby="price-help" required><span class="form-help" id="price-help">Informe reais e centavos.</span></label><label>Grupo<select name="group">${groups.filter(group => group.active).map(group => `<option value="${group.id}">${esc(group.name)}</option>`).join('')}</select></label><label>Setor<select name="station">${stations.filter(station => station.active).map(station => `<option value="${station.id}">${esc(station.name)}</option>`).join('')}</select></label></div><button class="primary" ${groups.length && stations.length ? '' : 'disabled'}>Cadastrar produto</button></form>` : '';
      shell('catalog', page('Catálogo', 'Gerencie produtos e disponibilidade.', `${groupForm}${productForm}<div class="grid product-summary-grid">${products.map(product => `<article class="card product-summary"><strong>${esc(product.name)}</strong><span class="muted">${esc(product.group_name)}</span><span class="price">${money(product.price_cents)}</span><span class="badge ${esc(product.availability.toLowerCase())}">${esc(product.availability)}</span></article>`).join('') || '<p class="empty">Cadastre o primeiro grupo e produto.</p>'}</div>`));
      root.querySelector('#group-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/product-groups', { method: 'POST', body: JSON.stringify({ name: form.get('name') }) });
          setNotice('Grupo cadastrado.');
          renderCatalog();
        } catch (error) {
          showToast(error.message, 'error');
        }
      });
      root.querySelector('#product-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const priceCents = parseCents(form.get('price'));
        if (priceCents === null) {
          showToast('Informe o preço no formato 32,50.', 'error');
          return;
        }
        try {
          await api('/products', { method: 'POST', body: JSON.stringify({ name: form.get('name'), price_cents: priceCents, group_id: form.get('group'), station_id: form.get('station'), option_groups: [] }) });
          setNotice('Produto cadastrado.');
          renderCatalog();
        } catch (error) {
          showToast(error.message, 'error');
        }
      });
    } catch (error) {
      shell('catalog', page('Catálogo', 'Gerencie produtos e disponibilidade.', '<p class="empty">Não foi possível carregar o catálogo.</p>'));
      showToast(error.message, 'error');
    }
  }

  function catalogProductForm(product, groups, stations) {
    const editing = Boolean(product);
    const allowed = editing ? can('products:update') : can('products:create');
    if (!allowed) return '';
    const activeGroups = groups.filter(group => group.active);
    const activeStations = stations.filter(station => station.active);
    const imagePreview = product?.image_url
      ? `<img id="product-image-preview" class="product-form-image" src="${esc(product.image_url)}" alt="Imagem atual de ${esc(product.name)}">`
      : '<span id="product-image-preview" class="product-form-image product-image-empty" aria-hidden="true">Sem imagem</span>';
    return `<form id="product-form" class="card form-card"><div class="form-heading"><div><h2>${editing ? 'Editar item' : 'Novo item'}</h2><p class="muted">${editing ? 'Altere os dados e salve a versão atual.' : 'Cadastre o item e, se desejar, associe uma imagem.'}</p></div>${editing ? '<button class="secondary" type="button" data-cancel-product-edit>Cancelar edição</button>' : ''}</div><div class="form-grid"><label>Nome<input name="name" value="${esc(product?.name || '')}" required></label><label>Preço (R$)<input name="price" value="${editing ? esc((product.price_cents / 100).toFixed(2).replace('.', ',')) : ''}" inputmode="decimal" placeholder="Ex.: 32,50" required></label><label>Grupo<select name="group">${activeGroups.map(group => `<option value="${group.id}" ${group.id === product?.group_id ? 'selected' : ''}>${esc(group.name)}</option>`).join('')}</select></label><label>Setor<select name="station">${activeStations.map(station => `<option value="${station.id}" ${station.id === product?.station_id ? 'selected' : ''}>${esc(station.name)}</option>`).join('')}</select></label><label>Disponibilidade<select name="availability"><option value="ACTIVE" ${product?.availability === 'ACTIVE' || !editing ? 'selected' : ''}>Disponível</option><option value="SOLD_OUT" ${product?.availability === 'SOLD_OUT' ? 'selected' : ''}>Esgotado</option><option value="HIDDEN" ${product?.availability === 'HIDDEN' ? 'selected' : ''}>Oculto</option></select></label><label class="product-image-input">Imagem<input id="product-image-input" name="image" type="file" accept="image/png,image/jpeg,image/webp"><span class="form-help">PNG, JPEG ou WebP, até 5 MB.</span></label><div class="product-image-preview">${imagePreview}</div></div><button class="primary" type="submit" ${activeGroups.length && activeStations.length ? '' : 'disabled'}>${editing ? 'Salvar alterações' : 'Cadastrar item'}</button></form>`;
  }

  async function uploadProductImage(productId, expectedVersion, image) {
    const form = new FormData();
    form.set('image', image);
    form.set('expected_version', String(expectedVersion));
    return api(`/products/${productId}/image`, { method: 'PUT', body: form });
  }

  async function renderCatalogV2() {
    try {
      const [products, groups, stations] = await Promise.all([api('/products'), api('/product-groups'), api('/stations')]);
      const editingProduct = products.find(product => product.id === state.catalogEditingProductId && product.active) || null;
      if (state.catalogEditingProductId && !editingProduct) state.catalogEditingProductId = null;
      const groupForm = can('products:create') ? `<form id="group-form" class="card form-card"><h2>Novo grupo</h2><div class="form-grid"><label>Nome do grupo<input name="name" required></label></div><button class="secondary">Cadastrar grupo</button></form>` : '';
      const catalogFilter = `<label class="catalog-filter">Categoria do produto<select id="catalog-group-filter"><option value="">Todas as categorias</option>${groups.filter(group => group.active).map(group => `<option value="${group.id}" ${group.id === state.catalogFilterGroupId ? 'selected' : ''}>${esc(group.name)}</option>`).join('')}</select></label>`;
      const visibleProducts = products.filter(product => product.active && (!state.catalogFilterGroupId || product.group_id === state.catalogFilterGroupId));
      const productCards = visibleProducts.map(product => `<article class="card product-summary"><div class="product-summary-main">${productImage(product, 'product-summary-image')}<div class="product-summary-copy"><strong>${esc(product.name)}</strong><span class="muted">${esc(product.group_name)}</span><span class="price">${money(product.price_cents)}</span><span class="badge ${esc(product.availability.toLowerCase())}">${esc(product.availability)}</span></div></div>${can('products:update') ? `<div class="product-summary-actions"><button class="secondary" data-edit-product="${product.id}">Editar</button><button class="danger" data-delete-product="${product.id}">Excluir</button></div>` : ''}</article>`).join('') || '<p class="empty">Nenhum item nesta categoria.</p>';
      shell('catalog', page('Catálogo', 'Gerencie produtos, imagens e disponibilidade.', `${catalogFilter}${groupForm}${catalogProductForm(editingProduct, groups, stations)}<div class="grid product-summary-grid">${productCards}</div>`));

      root.querySelector('#catalog-group-filter')?.addEventListener('change', event => {
        state.catalogFilterGroupId = event.currentTarget.value;
        renderCatalogV2();
      });

      root.querySelector('#group-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/product-groups', { method: 'POST', body: JSON.stringify({ name: form.get('name') }) });
          setNotice('Grupo cadastrado.');
          renderCatalogV2();
        } catch (error) {
          showToast(error.message, 'error');
        }
      });

      root.querySelector('[data-cancel-product-edit]')?.addEventListener('click', () => {
        state.catalogEditingProductId = null;
        renderCatalogV2();
      });
      root.querySelectorAll('[data-edit-product]').forEach(button => button.addEventListener('click', () => {
        state.catalogEditingProductId = button.dataset.editProduct;
        renderCatalogV2();
      }));
      root.querySelectorAll('[data-delete-product]').forEach(button => button.addEventListener('click', async () => {
        const product = products.find(item => item.id === button.dataset.deleteProduct);
        if (!product || !await confirmAction({
          title: 'Excluir item',
          message: `Excluir ${product.name}? O histórico de pedidos será preservado.`,
          confirmLabel: 'Excluir item',
          destructive: true,
        })) return;
        try {
          await api(`/products/${product.id}`, { method: 'DELETE', body: JSON.stringify({ expected_version: product.version }) });
          if (state.catalogEditingProductId === product.id) state.catalogEditingProductId = null;
          setNotice('Item excluído do catálogo.');
          renderCatalogV2();
        } catch (error) {
          showToast(error.message, 'error');
        }
      }));

      root.querySelector('#product-image-input')?.addEventListener('change', event => {
        const input = event.currentTarget;
        const [image] = input.files;
        if (!image) return;
        if (image.size > 5_000_000) {
          input.value = '';
          showToast('A imagem deve ter no máximo 5 MB.', 'error');
          return;
        }
        const preview = root.querySelector('#product-image-preview');
        const objectUrl = URL.createObjectURL(image);
        preview.outerHTML = `<img id="product-image-preview" class="product-form-image" src="${objectUrl}" alt="Pré-visualização da imagem selecionada">`;
        root.querySelector('#product-image-preview')?.addEventListener('load', () => URL.revokeObjectURL(objectUrl), { once: true });
      });
      root.querySelector('#product-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const formElement = event.currentTarget;
        const form = new FormData(formElement);
        const priceCents = parseCents(form.get('price'));
        if (priceCents === null) {
          showToast('Informe o preço no formato 32,50.', 'error');
          return;
        }
        const image = form.get('image');
        if (image instanceof File && image.size > 5_000_000) {
          showToast('A imagem deve ter no máximo 5 MB.', 'error');
          return;
        }
        const submitButton = formElement.querySelector('button[type="submit"]');
        submitButton.disabled = true;
        try {
          const payload = { name: form.get('name'), price_cents: priceCents, group_id: form.get('group'), station_id: form.get('station'), availability: form.get('availability') };
          let product;
          if (editingProduct) {
            product = await api(`/products/${editingProduct.id}`, { method: 'PATCH', body: JSON.stringify({ ...payload, expected_version: editingProduct.version }) });
          } else {
            product = await api('/products', { method: 'POST', body: JSON.stringify({ ...payload, option_groups: [] }) });
          }
          if (image instanceof File && image.size) product = await uploadProductImage(product.id, product.version, image);
          state.catalogEditingProductId = null;
          setNotice(editingProduct ? 'Item atualizado.' : 'Item cadastrado.');
          renderCatalogV2();
        } catch (error) {
          submitButton.disabled = false;
          showToast(error.message, 'error');
        }
      });
    } catch (error) {
      shell('catalog', page('Catálogo', 'Gerencie produtos, imagens e disponibilidade.', '<p class="empty">Não foi possível carregar o catálogo.</p>'));
      showToast(error.message, 'error');
    }
  }

  function adminSelector() {
    return '<div class="admin-selector" aria-label="Escolha a área de administração"><button class="admin-choice" data-admin-panel="users"><strong>Usuários</strong><span>Crie contas, redefina senhas e controle acesso.</span></button><button class="admin-choice" data-admin-panel="tables"><strong>Mesas</strong><span>Cadastre e consulte as mesas de operação.</span></button></div>';
  }

  async function renderAdmin() {
    if (!state.adminPanel) {
      shell('admin', page('Administração', 'Escolha uma área para continuar.', adminSelector()));
      root.querySelectorAll('[data-admin-panel]').forEach(button => button.addEventListener('click', () => {
        state.adminPanel = button.dataset.adminPanel;
        state.toast = null;
        renderAdmin();
      }));
      return;
    }
    if (state.adminPanel === 'users') await renderAdminUsers();
    else await renderAdminTables();
  }

  async function renderAdminUsers() {
    try {
      const [users, roles] = await Promise.all([api('/users'), api('/roles')]);
      const userRows = users.map(user => `<article class="card user-row"><div><strong>${esc(user.display_name)}</strong><span class="muted">${esc(user.username)}</span><span class="muted">${esc(user.role?.name || '')}</span></div><div class="user-controls"><span class="badge ${user.active ? 'active' : 'cancelled'}">${user.active ? 'Ativo' : 'Inativo'}</span><button class="secondary" data-reset-user="${user.id}">Redefinir senha</button><button class="secondary" data-toggle-user="${user.id}" data-user-active="${user.active}">${user.active ? 'Desativar' : 'Reativar'}</button><button class="danger" data-delete-user="${user.id}" ${user.id === state.me.user.id ? 'disabled' : ''}>Excluir</button></div>${state.resetUserId === user.id ? `<form class="password-reset" data-password-reset="${user.id}"><label>Nova senha<input type="password" name="password" autocomplete="new-password" minlength="8" required></label><button class="primary">Salvar nova senha</button><button class="secondary" type="button" data-cancel-reset>Cancelar</button></form>` : ''}</article>`).join('') || '<p class="empty">Nenhum usuário cadastrado.</p>';
      shell('admin', page('Usuários', 'Gerencie acesso, credenciais e perfis.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><form id="user-form" class="card form-card"><h2>Novo usuário</h2><div class="form-grid"><label>Nome de usuário<input name="username" autocomplete="username" required minlength="3"></label><label>Nome de exibição<input name="display" required></label><label>Senha inicial<input name="password" type="password" autocomplete="new-password" required minlength="8"></label><label>Perfil<select name="role">${roles.filter(role => role.active).map(role => `<option value="${role.id}">${esc(role.name)}</option>`).join('')}</select></label></div><button class="primary">Criar usuário</button></form><div class="list">${userRows}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => {
        state.adminPanel = null;
        state.resetUserId = null;
        renderAdmin();
      });
      root.querySelector('#user-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/users', { method: 'POST', body: JSON.stringify({ username: form.get('username'), display_name: form.get('display'), password: form.get('password'), role_id: form.get('role') }) });
          setNotice('Usuário criado.');
          renderAdminUsers();
        } catch (error) {
          showToast(error.message, 'error');
        }
      });
      root.querySelectorAll('[data-reset-user]').forEach(button => button.addEventListener('click', () => {
        state.resetUserId = button.dataset.resetUser;
        renderAdminUsers();
      }));
      root.querySelectorAll('[data-cancel-reset]').forEach(button => button.addEventListener('click', () => {
        state.resetUserId = null;
        renderAdminUsers();
      }));
      root.querySelectorAll('[data-password-reset]').forEach(form => form.addEventListener('submit', async event => {
        event.preventDefault();
        const password = new FormData(event.currentTarget).get('password');
        try {
          await api(`/users/${event.currentTarget.dataset.passwordReset}/password-reset`, { method: 'POST', body: JSON.stringify({ password }) });
          state.resetUserId = null;
          setNotice('Senha redefinida e sessões anteriores revogadas.');
          renderAdminUsers();
        } catch (error) {
          showToast(error.message, 'error');
        }
      }));
      root.querySelectorAll('[data-toggle-user]').forEach(button => button.addEventListener('click', async () => {
        const active = button.dataset.userActive === 'true';
        if (active && !await confirmAction({
          title: 'Desativar usuário',
          message: 'As sessões deste usuário serão encerradas.',
          confirmLabel: 'Desativar usuário',
          destructive: true,
        })) return;
        try {
          await api(`/users/${button.dataset.toggleUser}`, { method: 'PATCH', body: JSON.stringify({ active: !active }) });
          setNotice(active ? 'Usuário desativado e sessões revogadas.' : 'Usuário reativado.');
          renderAdminUsers();
        } catch (error) {
          showToast(error.message, 'error');
        }
      }));
      root.querySelectorAll('[data-delete-user]').forEach(button => button.addEventListener('click', async () => {
        const user = users.find(item => item.id === button.dataset.deleteUser);
        if (!user || !await confirmAction({
          title: 'Excluir usuário',
          message: `Excluir ${user.display_name}? O histórico será preservado e o acesso será removido.`,
          confirmLabel: 'Excluir usuário',
          destructive: true,
        })) return;
        try {
          await api(`/users/${user.id}`, { method: 'DELETE' });
          setNotice('Usuário excluído e acesso revogado.');
          renderAdminUsers();
        } catch (error) {
          showToast(error.message, 'error');
        }
      }));
    } catch (error) {
      shell('admin', page('Usuários', 'Gerencie acesso, credenciais e perfis.', '<p class="empty">Não foi possível carregar os usuários.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderAdminTables() {
    try {
      const tables = await api('/tables');
      shell('admin', page('Mesas', 'Cadastre e acompanhe as mesas de operação.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><form id="table-form" class="card form-card"><h2>Nova mesa</h2><div class="form-grid"><label>Identificação<input name="label" required maxlength="30"></label></div><button class="primary">Cadastrar mesa</button></form><div class="list">${tables.map(table => `<article class="card line"><strong>Mesa ${esc(table.label)}</strong><span class="badge ${table.open_session ? 'received' : 'active'}">${table.open_session ? 'Ocupada' : 'Livre'}</span></article>`).join('') || '<p class="empty">Nenhuma mesa cadastrada.</p>'}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => {
        state.adminPanel = null;
        renderAdmin();
      });
      root.querySelector('#table-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/tables', { method: 'POST', body: JSON.stringify({ label: form.get('label') }) });
          setNotice('Mesa cadastrada.');
          renderAdminTables();
        } catch (error) {
          showToast(error.message, 'error');
        }
      });
    } catch (error) {
      shell('admin', page('Mesas', 'Cadastre e acompanhe as mesas de operação.', '<p class="empty">Não foi possível carregar as mesas.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderReports() {
    try {
      const filter = state.reportDate ? `?report_date=${encodeURIComponent(state.reportDate)}` : '';
      const report = await api(`/analytics/overview${filter}`);
      const reportFilter = `<form class="report-filter" id="report-date-form"><label>Data do relatório<input type="date" name="report_date" value="${esc(report.report_date)}"></label><button class="secondary">Aplicar data</button></form>`;
      shell('reports', page('Relatórios operacionais', 'Valores representam pedidos registrados, não pagamentos.', `${reportFilter}<div class="stats"><article class="stat">Pedidos registrados<b>${report.orders_registered}</b></article><article class="stat">Valor registrado<b>${money(report.registered_value_cents)}</b></article><article class="stat">Ciclo cozinha p50<b>${report.kitchen_cycle_seconds.p50 === null ? '—' : `${Math.round(report.kitchen_cycle_seconds.p50)} s`}</b></article><article class="stat">Cancelamentos<b>${(report.cancellation_rate * 100).toFixed(1)}%</b></article></div><p class="muted">Amostra: ${report.sample_size}; excluídos: ${report.excluded_count}; definição ${esc(report.definition_version)}.</p>`));
      root.querySelector('#report-date-form')?.addEventListener('submit', event => {
        event.preventDefault();
        state.reportDate = new FormData(event.currentTarget).get('report_date');
        renderReports();
      });
    } catch (error) {
      shell('reports', page('Relatórios operacionais', 'Valores representam pedidos registrados, não pagamentos.', '<p class="empty">Não foi possível carregar o relatório.</p>'));
      showToast(error.message, 'error');
    }
  }

  const routes = { tables: renderTables, kitchen: renderKitchen, notifications: renderNotifications, catalog: renderCatalogV2, admin: renderAdmin, reports: renderReports };

  function initialRoute() {
    if (state.me?.user?.role?.code === 'kitchen') {
      renderKitchen();
      return;
    }
    renderTables();
  }

  async function bootstrap() {
    try {
      const data = await api('/auth/me');
      state.me = { user: data.user, permissions: data.permissions };
      initialRoute();
    } catch {
      renderLogin();
    }
  }

  window.addEventListener('online', () => state.me && initialRoute());
  bootstrap();
})();
