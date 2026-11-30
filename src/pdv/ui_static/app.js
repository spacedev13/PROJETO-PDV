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
    reportPanel: null,
    historyCheckId: null,
    toast: null,
    dialog: null,
    toastTimeout: null,
    kitchenTimerId: null,
    activeRoute: 'tables',
    currentView: 'tables',
    serverOnline: true,
    internetOnline: navigator.onLine,
    socket: null,
    socketRetryId: null,
    socketAttempts: 0,
    sessionSnapshot: null,
    sidebarCollapsed: localStorage.getItem('pdv-sidebar-collapsed') === 'true',
  };

  const money = cents => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format((cents || 0) / 100);
  const esc = value => String(value ?? '').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
  const id = () => crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
  const can = permission => state.me?.permissions?.includes(permission);
  const canCancelItems = () => state.me?.user?.role?.code === 'waiter_leader';
  const statusLabels = {
    OPEN: 'Em atendimento', CLOSED: 'Encerrado', RECEIVED: 'Recebido', PREPARING: 'Em preparo',
    READY: 'Pronto', DELIVERED: 'Entregue', CANCELLED: 'Cancelado', PENDING: 'Pendente',
    SENT: 'Enviado', FAILED: 'Falhou', UNCERTAIN: 'Incerto', ACTIVE: 'Disponível',
    SOLD_OUT: 'Esgotado', HIDDEN: 'Oculto',
  };
  const statusLabel = (status, supplied) => supplied || statusLabels[status] || status;
  function unwrapData(payload) {
    let value = payload;
    for (let depth = 0; depth < 4; depth += 1) {
      if (!value || Array.isArray(value) || typeof value !== 'object' || !('data' in value)) break;
      const nested = value.data;
      if (nested === undefined || nested === value) break;
      value = nested;
    }
    return value;
  }

  const asList = payload => {
    const value = unwrapData(payload);
    return Array.isArray(value) ? value : [];
  };
  const asObject = payload => {
    const value = unwrapData(payload);
    return value && !Array.isArray(value) && typeof value === 'object' ? value : null;
  };
  const setNotice = (text, kind = 'success') => showToast(text, kind);
  const productImage = (product, className = 'product-image') => product.image_url
    ? `<img class="${className}" src="${esc(product.image_url)}" alt="" loading="lazy">`
    : `<span class="${className} product-image-empty" aria-hidden="true">Sem imagem</span>`;
  const pendingOrdersKey = () => `pdv-pending-orders:${state.me?.user?.id || 'anonymous'}`;
  const pendingOrders = () => {
    try { return JSON.parse(localStorage.getItem(pendingOrdersKey()) || '[]'); } catch { return []; }
  };
  const savePendingOrders = orders => localStorage.setItem(pendingOrdersKey(), JSON.stringify(orders));

  function updateConnectionStatus() {
    const next = state.serverOnline && state.internetOnline ? 'online' : 'offline';
    const badge = root.querySelector('#connection-status');
    if (badge) {
      const label = next === 'online' ? 'ON' : 'OFF';
      badge.textContent = label;
      badge.className = `connection-status ${next}`;
      badge.setAttribute('aria-label', `Status da conexão: ${next === 'online' ? 'online' : 'offline'}`);
      badge.setAttribute('title', `Status: ${next === 'online' ? 'Online' : 'Offline'}`);
    }
  }

  function setServerOnline(online) {
    state.serverOnline = online;
    updateConnectionStatus();
  }

  function setInternetOnline(online) {
    state.internetOnline = online;
    updateConnectionStatus();
  }

  async function probeConnection() {
    if (!navigator.onLine) {
      setInternetOnline(false);
      return false;
    }
    try {
      const response = await fetch('/api/v1/health/live', { credentials: 'same-origin', cache: 'no-store' });
      setServerOnline(response.ok);
      if (!response.ok || !state.me) return response.ok;
      const connectivity = await fetch('/api/v1/system/connectivity', { credentials: 'same-origin', cache: 'no-store' });
      if (!connectivity.ok) {
        setInternetOnline(false);
        return false;
      }
      const payload = await connectivity.json();
      setInternetOnline(Boolean(unwrapData(payload)?.internet_online));
      return true;
    } catch {
      setServerOnline(false);
      setInternetOnline(false);
      return false;
    }
  }

  async function syncPendingOrders() {
    if (!state.serverOnline || !state.me) return;
    const queue = pendingOrders();
    if (!queue.length) return;
    const remaining = [];
    for (const order of queue) {
      try {
        await api('/orders', {
          method: 'POST',
          headers: { 'Idempotency-Key': order.idempotencyKey },
          body: JSON.stringify({ session_id: order.sessionId, items: order.items }),
        });
      } catch (error) {
        remaining.push(order);
        if (!state.serverOnline) break;
        showToast(`Não foi possível sincronizar um pedido: ${error.message}`, 'error');
      }
    }
    savePendingOrders(remaining);
    if (queue.length && !remaining.length) showToast('Pedidos salvos localmente foram sincronizados.');
  }

  function refreshCurrentRoute() {
    if (!state.me || !state.serverOnline) return;
    if (state.currentView === 'order' && state.selectedSession) {
      renderOrder();
      return;
    }
    const route = routes[state.activeRoute] || initialRoute;
    route();
  }

  function connectRealtime() {
    if (!state.me || !state.serverOnline) return;
    state.socket?.close();
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const socket = new WebSocket(`${scheme}://${location.host}/api/v1/stream`);
    state.socket = socket;
    socket.addEventListener('open', () => {
      state.socketAttempts = 0;
      socket.send(JSON.stringify({ type: 'subscribe', channels: ['user', 'station', 'management'] }));
      setServerOnline(true);
      syncPendingOrders().then(refreshCurrentRoute);
    });
    socket.addEventListener('message', event => {
      try {
        const message = JSON.parse(event.data);
        if (message.type === 'refresh') refreshCurrentRoute();
      } catch { /* Mensagem inválida não altera o estado local. */ }
    });
    socket.addEventListener('close', () => {
      if (!state.me) return;
      state.socketRetryId = window.setTimeout(connectRealtime, Math.min(15_000, 1_000 * (2 ** state.socketAttempts++)));
    });
  }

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
      `<div class="dialog-backdrop" id="app-dialog"><section class="app-dialog" role="alertdialog" aria-modal="true" aria-labelledby="dialog-title" aria-describedby="dialog-message" tabindex="-1"><h2 id="dialog-title">${esc(state.dialog.title)}</h2><p id="dialog-message">${esc(state.dialog.message)}</p>${state.dialog.input ? `<label class="dialog-input-label">${esc(state.dialog.input.label)}<input id="dialog-input" maxlength="${state.dialog.input.maxLength}" minlength="${state.dialog.input.minLength}" autocomplete="off" placeholder="${esc(state.dialog.input.placeholder)}"></label><p class="dialog-input-error" id="dialog-input-error" role="alert"></p>` : ''}<div class="dialog-actions"><button class="secondary" data-dialog-cancel>${esc(state.dialog.cancelLabel)}</button><button class="${confirmClass}" data-dialog-confirm>${esc(state.dialog.confirmLabel)}</button></div></section></div>`,
    );
    const dialog = root.querySelector('#app-dialog');
    dialog.querySelector('[data-dialog-cancel]').addEventListener('click', () => dismissDialog(null));
    dialog.querySelector('[data-dialog-confirm]').addEventListener('click', () => {
      const input = dialog.querySelector('#dialog-input');
      if (!input) return dismissDialog(true);
      const value = input.value.trim();
      if (value.length < state.dialog.input.minLength) {
        input.setAttribute('aria-invalid', 'true');
        dialog.querySelector('#dialog-input-error').textContent = `Informe ao menos ${state.dialog.input.minLength} caracteres.`;
        input.focus();
        return;
      }
      dismissDialog(value);
    });
    dialog.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        dismissDialog(null);
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = [...dialog.querySelectorAll('input:not([disabled]), button:not([disabled])')];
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
    window.requestAnimationFrame(() => (dialog.querySelector('#dialog-input') || dialog.querySelector('[data-dialog-confirm]')).focus());
  }

  function confirmAction({ title, message, confirmLabel, destructive = false }) {
    return new Promise(resolve => {
      state.dialog = { title, message, confirmLabel, cancelLabel: 'Cancelar', destructive, resolve, opener: document.activeElement };
      renderDialog();
    });
  }

  function requestTextAction({ title, message, confirmLabel, label, placeholder, minLength = 1, maxLength = 500, destructive = false }) {
    return new Promise(resolve => {
      state.dialog = { title, message, confirmLabel, cancelLabel: 'Cancelar', destructive, input: { label, placeholder, minLength, maxLength }, resolve, opener: document.activeElement };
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
    let response;
    try {
      response = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'same-origin' });
      setServerOnline(true);
    } catch {
      setServerOnline(false);
      throw new Error('Sem conexão com o servidor local. O pedido pode ser salvo para sincronização.');
    }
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

  function themeIcon(theme) {
    if (theme === 'dark') {
      return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M20.3 15.6A8.3 8.3 0 0 1 8.4 3.7 8.3 8.3 0 1 0 20.3 15.6Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    }
    return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  }

  function nav(active) {
    const items = [
      ['tables', 'Mesas', 'tables:view', 'mesas'],
      ['kitchen', 'Cozinha', 'kitchen:view', 'cozinha'],
      ['notifications', 'Avisos', null, 'avisos'],
      ['catalog', 'Catálogo', 'products:read', 'catalogo'],
      ['admin', 'Administração', 'users:manage', 'administracao'],
      ['reports', 'Relatórios', 'reports:view', 'relatorios'],
    ].filter(([, , permission]) => !permission || can(permission));
    const collapsed = state.sidebarCollapsed;
    const themeLabel = state.theme === 'dark' ? 'Ativar modo claro' : 'Ativar modo escuro';
    const connection = state.serverOnline && state.internetOnline ? 'online' : 'offline';
    const connectionLabel = connection === 'online' ? 'ON' : 'OFF';
    const connectionTitle = `Status: ${connection === 'online' ? 'Online' : 'Offline'}`;
    return `<nav class="nav ${collapsed ? 'is-collapsed' : ''}" aria-label="Navegação principal"><div class="nav-header"><button class="sidebar-toggle" data-sidebar-toggle aria-expanded="${!collapsed}" aria-label="${collapsed ? 'Expandir menu' : 'Recolher menu'}" title="${collapsed ? 'Expandir menu' : 'Recolher menu'}"><span class="sidebar-toggle-bars" aria-hidden="true"></span></button></div><div class="nav-links">${items.map(([key, label, , icon]) => { const selected = key === active; const iconFile = `${icon}-${selected ? 'ativo' : state.theme === 'light' ? 'preto' : 'claro'}.svg`; return `<button data-nav="${key}" ${selected ? 'aria-current="page"' : ''} aria-label="${esc(label)}" title="${esc(label)}"><img class="nav-icon" src="/icons/${iconFile}" alt="" aria-hidden="true"><span class="nav-label">${esc(label)}</span></button>`; }).join('')}</div><div class="nav-utility"><button class="theme-control" data-theme-toggle aria-pressed="${state.theme === 'dark'}" aria-label="${themeLabel}" title="${themeLabel}">${themeIcon(state.theme)}</button><span id="connection-status" class="connection-status ${connection}" role="status" aria-live="polite" aria-label="Status da conexão: ${connection === 'online' ? 'online' : 'offline'}" title="${connectionTitle}">${connectionLabel}</span></div></nav>`;
  }

  function shell(active, content, currentView = active) {
    state.activeRoute = active;
    state.currentView = currentView;
    if (active !== 'kitchen') stopKitchenTimers();
    root.innerHTML = `<header class="app-header"><span class="brand"><img class="brand-mark" src="/branding/SINO%20ANIMADO.png" alt=""><span>PDV Restaurante</span></span><div class="user-actions"><span>${esc(state.me.user.display_name)}</span><button data-action="logout">Sair</button></div></header><div class="layout ${state.sidebarCollapsed ? 'sidebar-collapsed' : ''}">${nav(active)}<main class="content ${active === 'kitchen' ? 'kitchen-content' : ''}" id="main-content" tabindex="-1">${content}</main></div>`;
    root.querySelector('[data-sidebar-toggle]')?.addEventListener('click', () => {
      state.sidebarCollapsed = !state.sidebarCollapsed;
      localStorage.setItem('pdv-sidebar-collapsed', String(state.sidebarCollapsed));
      shell(active, content, currentView);
    });
    root.querySelectorAll('[data-nav]').forEach(button => button.addEventListener('click', () => {
      state.toast = null;
      if (button.dataset.nav === 'admin') state.adminPanel = null;
      if (button.dataset.nav === 'reports') {
        state.reportPanel = null;
        state.historyCheckId = null;
      }
      routes[button.dataset.nav]();
    }));
    root.querySelector('[data-action="logout"]')?.addEventListener('click', logout);
    root.querySelector('[data-theme-toggle]')?.addEventListener('click', event => {
      const nextTheme = state.theme === 'dark' ? 'light' : 'dark';
      setTheme(nextTheme);
      const nextLabel = nextTheme === 'dark' ? 'Ativar modo claro' : 'Ativar modo escuro';
      event.currentTarget.setAttribute('aria-pressed', String(nextTheme === 'dark'));
      event.currentTarget.setAttribute('aria-label', nextLabel);
      event.currentTarget.setAttribute('title', nextLabel);
      event.currentTarget.innerHTML = themeIcon(nextTheme);
      shell(active, content, currentView);
    });
    renderToast();
    renderDialog();
    translateStatusBadges();
  }

  function translateStatusBadges() {
    root.querySelectorAll('.badge').forEach(badge => {
      badge.textContent = statusLabel(badge.textContent.trim());
    });
  }

  function renderLogin() {
    stopKitchenTimers();
    root.innerHTML = `<main class="login"><div class="login-brand"><img src="/branding/Sino%20Dourado%20ClickPDV.png" alt="ClickPDV"></div><form class="login-card" id="login-form"><h1>Entrar no PDV</h1><p>Use sua credencial individual.</p><label>Usuário<input name="username" autocomplete="username" required></label><label>Senha<input type="password" name="password" autocomplete="current-password" required minlength="8"></label><button class="primary">Entrar</button></form></main>`;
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
        await probeConnection();
        initialRoute();
        connectRealtime();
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
      window.clearTimeout(state.socketRetryId);
      state.socket?.close();
      state.socket = null;
      sessionStorage.removeItem('pdv_csrf');
      renderLogin();
    }
  }

  async function renderTables() {
    try {
      const tablesPayload = await api('/checks/active');
      const tables = asList(tablesPayload);
      shell('tables', page('Mesas', 'Abra uma sessão ou continue o atendimento.', `<div class="grid table-grid">${tables.map(table => `<button class="card table-card ${table.open_session ? 'open' : ''}" data-table="${table.id}" ${!table.active ? 'disabled' : ''}><div class="table-card-heading"><strong>Mesa ${esc(table.label)}</strong>${table.open_session ? `<span class="table-consumption">${money(table.open_session.consumption_total_cents)}</span>` : ''}</div>${table.open_session ? `<span class="badge received">Em atendimento</span><span class="muted">${esc(table.open_session.assigned_to?.display_name || 'Sem responsável')}</span>` : '<span class="muted">Disponível</span>'}</button>`).join('') || '<p class="empty">Nenhuma mesa cadastrada.</p>'}</div>`));
      root.querySelector('#main-content').insertAdjacentHTML('afterbegin', '<div class="section-actions"><button class="primary" id="new-check">Nova mesa</button></div>');
      root.querySelector('#new-check')?.addEventListener('click', openNewCheckDialog);
      root.querySelectorAll('[data-table]').forEach(button => button.addEventListener('click', () => chooseTable(button.dataset.table, tables)));
    } catch (error) {
      shell('tables', page('Mesas', 'Abra uma sessão ou continue o atendimento.', '<p class="empty">Não foi possível carregar as mesas.</p>'));
      showToast(error.message, 'error');
    }
  }

  function openNewCheckDialog() {
    const dialog = document.createElement('dialog');
    dialog.className = 'app-dialog check-dialog';
    dialog.innerHTML = `<form method="dialog" id="new-check-form"><h2>Nova mesa</h2><p>Informe o número ou nome informado pelo garçom.</p><label>Identificação da mesa<input name="table_label" maxlength="30" required autocomplete="off" autofocus></label><div class="dialog-actions"><button class="secondary" value="cancel">Cancelar</button><button class="primary" value="submit">Abrir atendimento</button></div></form>`;
    root.append(dialog);
    dialog.addEventListener('close', () => dialog.remove());
    dialog.querySelector('form').addEventListener('submit', async event => {
      event.preventDefault();
      if (event.submitter?.value === 'cancel') {
        dialog.close();
        return;
      }
      const form = event.currentTarget;
      const button = form.querySelector('button.primary');
      button.disabled = true;
      try {
        const check = asObject(await api('/checks', { method: 'POST', body: JSON.stringify({ table_label: new FormData(form).get('table_label') }) }));
        if (!check?.session_id) throw new Error('A API não retornou o identificador do novo check.');
        dialog.close();
        state.selectedSession = check.session_id;
        state.cart = [];
        state.selectedGroupId = '';
        await renderOrder();
      } catch (error) {
        button.disabled = false;
        showToast(error.message, 'error');
      }
    });
    dialog.showModal();
    dialog.querySelector('input').focus();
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
      const [sessionPayload, productsPayload, groupsPayload] = await Promise.all([
        api(`/table-sessions/${state.selectedSession}`),
        api(`/products?available_only=true${filter}`),
        api('/product-groups'),
      ]);
      const session = asObject(sessionPayload);
      const products = asList(productsPayload);
      const groups = asList(groupsPayload);
      if (!session?.id || !Array.isArray(session.orders)) {
        throw new Error('A API não retornou os dados do check selecionado.');
      }
      state.products = products;
      state.sessionSnapshot = session;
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
      const queuedCount = pendingOrders().filter(order => order.sessionId === state.selectedSession).length;
      const closeButton = `${can('tables:transfer') ? '<button class="secondary" id="transfer-table">Transferir atendimento</button>' : ''}${can('tables:close') ? `<button class="danger" id="close-table" ${(state.cart.length || !state.internetOnline || queuedCount) ? 'disabled aria-describedby="close-table-help"' : ''}>Finalizar mesa e liberar</button><button class="secondary" id="print-check">Imprimir check</button><span class="form-help" id="close-table-help">${!state.internetOnline ? 'Fechamento bloqueado sem conexão com a internet para comunicação fiscal. Os lançamentos locais permanecem disponíveis.' : queuedCount ? 'Sincronize os pedidos salvos localmente antes de finalizar a mesa.' : 'A mesa só é liberada quando todos os itens estão entregues ou cancelados.'}</span>` : ''}`;
      shell('tables', page('Pedido da mesa', 'O pedido só é confirmado após resposta do servidor.', `<div class="two-col"><div><div class="menu-title"><h2>Cardápio</h2>${filterControl}</div><div class="grid product-grid">${menu}</div><hr class="divider"><h2>Pedidos confirmados</h2><div class="list">${orders || '<p class="empty">Nenhum pedido confirmado.</p>'}</div></div><div class="order-sidebar"><section class="card session-total" aria-live="polite"><span>Total acumulado da mesa</span><strong>${money(confirmedTotal)}</strong><span class="muted">Pedidos confirmados até agora</span></section><aside class="card cart"><h2>Novo pedido</h2><div class="cart-list">${cart}</div><div class="cart-total"><span>Total deste pedido</span><span>${money(cartTotal())}</span></div><button class="primary" id="submit-order" ${state.cart.length ? '' : 'disabled'}>Confirmar pedido</button>${closeButton}<button class="secondary" id="back-tables">Voltar às mesas</button></aside></div></div>`), 'order');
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
      const orderedItems = session.orders.flatMap(order => order.items.map(item => ({ order, item })));
      root.querySelectorAll('.order-item').forEach((element, index) => {
        const entry = orderedItems[index];
        if (!entry || !canCancelItems() || ['CANCELLED', 'DELIVERED'].includes(entry.item.status)) return;
        element.querySelector('.item-status')?.insertAdjacentHTML(
          'beforeend',
          `<button class="danger" data-cancel="${entry.order.id}|${entry.item.id}|${entry.item.version}">Cancelar item</button>`,
        );
      });
      root.querySelectorAll('[data-cancel]').forEach(button => button.addEventListener('click', () => cancelItem(button.dataset.cancel)));
      root.querySelector('#submit-order')?.addEventListener('click', submitOrder);
      root.querySelector('#close-table')?.addEventListener('click', () => closeTable(session));
      root.querySelector('#transfer-table')?.addEventListener('click', () => showTransferDialog(session));
      root.querySelector('#print-check')?.addEventListener('click', () => showPrintPreview(session));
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
    const payload = { session_id: state.selectedSession, items: state.cart.map(item => ({ product_id: item.id, quantity: item.quantity, options: item.options })) };
    const idempotencyKey = id();
    if (!state.serverOnline) {
      const queued = pendingOrders();
      queued.push({ sessionId: payload.session_id, items: payload.items, idempotencyKey, queuedAt: new Date().toISOString() });
      savePendingOrders(queued);
      state.cart = [];
      setNotice('Pedido salvo neste dispositivo e pendente de sincronização.');
      renderOrder();
      return;
    }
    try {
      await api('/orders', { method: 'POST', headers: { 'Idempotency-Key': idempotencyKey }, body: JSON.stringify(payload) });
      state.cart = [];
      setNotice('Pedido confirmado.');
      await renderOrder();
    } catch (error) {
      if (!state.serverOnline) {
        const queued = pendingOrders();
        queued.push({ sessionId: payload.session_id, items: payload.items, idempotencyKey, queuedAt: new Date().toISOString() });
        savePendingOrders(queued);
        state.cart = [];
        setNotice('Conexão perdida: pedido salvo localmente para sincronização.');
        renderOrder();
      } else {
        showToast(error.message, 'error');
        button.disabled = false;
      }
    }
  }

  async function closeTable(session) {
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
      await api(`/table-sessions/${state.selectedSession}/close`, { method: 'POST', body: JSON.stringify({ expected_version: Number(session.version) }) });
      state.selectedSession = null;
      state.selectedGroupId = '';
      setNotice('Mesa finalizada e liberada. Prévia de impressão disponível.');
      await renderTables();
      showPrintPreview(session);
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  async function showTransferDialog(session) {
    try {
      const users = asList(await api(`/table-sessions/${session.id}/assignees`)).filter(user => user.id !== state.me.user.id);
      if (!users.length) throw new Error('Não há outro usuário elegível para receber este atendimento.');
      const dialog = document.createElement('dialog');
      dialog.className = 'app-dialog';
      dialog.innerHTML = `<form method="dialog" class="transfer-form"><h2>Transferir atendimento</h2><p>O histórico permanece no mesmo check e os avisos futuros irão para o novo responsável.</p><label>Novo responsável<select name="user">${users.map(user => `<option value="${esc(user.id)}">${esc(user.display_name)}</option>`).join('')}</select></label><label>Motivo<input name="reason" minlength="3" maxlength="300" required placeholder="Ex.: troca de turno"></label><div class="dialog-actions"><button class="secondary" value="cancel">Cancelar</button><button class="primary" value="confirm">Transferir</button></div></form>`;
      root.append(dialog);
      dialog.addEventListener('close', async () => {
        if (dialog.returnValue !== 'confirm') { dialog.remove(); return; }
        const form = new FormData(dialog.querySelector('form'));
        try {
          await api(`/table-sessions/${session.id}/transfer`, { method: 'POST', body: JSON.stringify({ to_user_id: form.get('user'), reason: form.get('reason'), expected_version: Number(session.version) }) });
          setNotice('Atendimento transferido.');
          renderOrder();
        } catch (error) { showToast(error.message, 'error'); }
        dialog.remove();
      });
      dialog.showModal();
      dialog.querySelector('select')?.focus();
    } catch (error) { showToast(error.message, 'error'); }
  }

  function showPrintPreview(session) {
    const queuedItems = pendingOrders().filter(order => order.sessionId === session.id).flatMap(order => order.items.map(item => ({ product_name: state.products.find(product => product.id === item.product_id)?.name || 'Item pendente', quantity: item.quantity, line_total_cents: (state.products.find(product => product.id === item.product_id)?.price_cents || 0) * item.quantity })));
    const printableItems = session.orders.flatMap(order => order.items)
      .concat(queuedItems)
      .filter(item => item.status !== 'CANCELLED');
    const total = printableItems.reduce((sum, item) => sum + item.line_total_cents, 0);
    const dialog = document.createElement('dialog');
    dialog.className = 'app-dialog receipt-dialog';
    dialog.innerHTML = `<section class="thermal-receipt" aria-label="Prévia do comprovante térmico"><header><strong>PDV RESTAURANTE</strong><span>Prévia de impressão</span></header><p>Mesa: ${esc(session.table_label || '?')}<br>Check: ${esc((session.check_id || session.id).slice(-8))}<br>${new Date().toLocaleString('pt-BR')}</p><hr>${printableItems.map(item => `<div class="receipt-line"><span>${esc(item.product_name)} × ${item.quantity}</span><strong>${money(item.line_total_cents)}</strong></div>`).join('') || '<p>Nenhum item consumido.</p>'}<hr><div class="receipt-total"><strong>TOTAL</strong><strong>${money(total)}</strong></div><footer>Documento de conferência — sem valor fiscal.</footer></section><div class="dialog-actions"><button class="secondary" value="close">Fechar</button><button class="primary" data-print-preview>Simular impressão</button></div>`;
    root.append(dialog);
    dialog.addEventListener('close', () => dialog.remove());
    dialog.querySelector('button[value="close"]')?.addEventListener('click', () => dialog.close());
    dialog.querySelector('[data-print-preview]')?.addEventListener('click', () => window.print());
    dialog.showModal();
    dialog.querySelector('button[value="close"]')?.focus();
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

  async function cancelItem(value) {
    const [orderId, itemId, version] = value.split('|');
    const reason = await requestTextAction({
      title: 'Cancelar item',
      message: 'O item será removido da tela da cozinha e o evento será registrado no check.',
      confirmLabel: 'Cancelar item',
      label: 'Motivo do cancelamento',
      placeholder: 'Informe o motivo',
      minLength: 3,
      destructive: true,
    });
    if (reason === null) return;
    try {
      await api(`/orders/${orderId}/items/${itemId}/cancel`, { method: 'POST', body: JSON.stringify({ expected_version: Number(version), reason: reason.trim() }) });
      setNotice('Item cancelado e registrado no check.');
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
      const tickets = asList(await api('/kitchen/tickets'));
      const activeTickets = tickets
        .map(ticket => ({ ...ticket, items: ticket.items.filter(item => item.status !== 'CANCELLED') }))
        .filter(ticket => ticket.state !== 'READY' && ticket.state !== 'CANCELLED' && ticket.items.length);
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

  function catalogProductForm(product, groups, stations, printers) {
    const editing = Boolean(product);
    const allowed = editing ? can('products:update') : can('products:create');
    if (!allowed) return '';
    const activeGroups = groups.filter(group => group.active);
    const activeStations = stations.filter(station => station.active);
    const imagePreview = product?.image_url
      ? `<img id="product-image-preview" class="product-form-image" src="${esc(product.image_url)}" alt="Imagem atual de ${esc(product.name)}">`
      : '<span id="product-image-preview" class="product-form-image product-image-empty" aria-hidden="true">Sem imagem</span>';
    return `<form id="product-form" class="card form-card"><div class="form-heading"><div><h2>${editing ? 'Editar item' : 'Novo item'}</h2><p class="muted">${editing ? 'Altere os dados e salve a versão atual.' : 'Cadastre o item, a imagem e a rota de impressão.'}</p></div>${editing ? '<button class="secondary" type="button" data-cancel-product-edit>Cancelar edição</button>' : ''}</div><div class="form-grid"><label>Nome<input name="name" value="${esc(product?.name || '')}" required></label><label>Preço (R$)<input name="price" value="${editing ? esc((product.price_cents / 100).toFixed(2).replace('.', ',')) : ''}" inputmode="decimal" placeholder="Ex.: 32,50" required></label><label>Grupo<select name="group">${activeGroups.map(group => `<option value="${group.id}" ${group.id === product?.group_id ? 'selected' : ''}>${esc(group.name)}</option>`).join('')}</select></label><label>Setor<select name="station">${activeStations.map(station => `<option value="${station.id}" ${station.id === product?.station_id ? 'selected' : ''}>${esc(station.name)}</option>`).join('')}</select></label><label>Impressora<select name="printer"><option value="">Usar rota do setor</option>${printers.map(printer => `<option value="${printer.id}" ${printer.id === product?.printer_id ? 'selected' : ''}>${esc(printer.name)}</option>`).join('')}</select></label><label>Disponibilidade<select name="availability"><option value="ACTIVE" ${product?.availability === 'ACTIVE' || !editing ? 'selected' : ''}>Disponível</option><option value="SOLD_OUT" ${product?.availability === 'SOLD_OUT' ? 'selected' : ''}>Esgotado</option><option value="HIDDEN" ${product?.availability === 'HIDDEN' ? 'selected' : ''}>Oculto</option></select></label><label>NCM fiscal<input name="ncm" value="${esc(product?.ncm || '')}" inputmode="numeric" pattern="[0-9]{8}" maxlength="8" placeholder="8 dígitos"></label><label>CFOP<input name="cfop" value="${esc(product?.cfop || '')}" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" placeholder="4 dígitos"></label><label>CST/CSOSN<input name="cst_csosn" value="${esc(product?.cst_csosn || '')}" inputmode="numeric" pattern="[0-9]{3}" maxlength="3" placeholder="3 dígitos"></label><label>Unidade fiscal<input name="fiscal_unit" value="${esc(product?.fiscal_unit || 'UN')}" maxlength="6"></label><div class="product-image-input"><span class="field-label">Imagem</span><label class="file-button" for="product-image-input">Selecionar imagem</label><input id="product-image-input" name="image" type="file" accept="image/png,image/jpeg,image/webp"></div><div class="product-image-preview">${imagePreview}</div></div><button class="primary" type="submit" ${activeGroups.length && activeStations.length ? '' : 'disabled'}>${editing ? 'Salvar alterações' : 'Cadastrar item'}</button></form>`;
  }

  async function uploadProductImage(productId, expectedVersion, image) {
    const form = new FormData();
    form.set('image', image);
    form.set('expected_version', String(expectedVersion));
    return api(`/products/${productId}/image`, { method: 'PUT', body: form });
  }

  async function renderCatalogV2() {
    try {
      const canConfigureProducts = can('products:create') || can('products:update');
      const [products, groups, stations, printers] = await Promise.all([api('/products'), api('/product-groups'), api('/stations'), canConfigureProducts ? api('/printers/selectable') : Promise.resolve([])]);
      const editingProduct = products.find(product => product.id === state.catalogEditingProductId && product.active) || null;
      if (state.catalogEditingProductId && !editingProduct) state.catalogEditingProductId = null;
      const groupForm = can('products:create') ? `<form id="group-form" class="card form-card"><h2>Novo grupo</h2><div class="form-grid"><label>Nome do grupo<input name="name" required></label></div><button class="secondary">Cadastrar grupo</button></form>` : '';
      const catalogFilter = `<label class="catalog-filter">Categoria do produto<select id="catalog-group-filter"><option value="">Todas as categorias</option>${groups.filter(group => group.active).map(group => `<option value="${group.id}" ${group.id === state.catalogFilterGroupId ? 'selected' : ''}>${esc(group.name)}</option>`).join('')}</select></label>`;
      const visibleProducts = products.filter(product => product.active && (!state.catalogFilterGroupId || product.group_id === state.catalogFilterGroupId));
      const productCards = visibleProducts.map(product => `<article class="card product-summary"><div class="product-summary-main">${productImage(product, 'product-summary-image')}<div class="product-summary-copy"><strong>${esc(product.name)}</strong><span class="muted">${esc(product.group_name)}</span><span class="price">${money(product.price_cents)}</span><span class="badge ${esc(product.availability.toLowerCase())}">${esc(product.availability)}</span></div></div>${can('products:update') ? `<div class="product-summary-actions"><button class="secondary" data-edit-product="${product.id}">Editar</button><button class="danger" data-delete-product="${product.id}">Excluir</button></div>` : ''}</article>`).join('') || '<p class="empty">Nenhum item nesta categoria.</p>';
      shell('catalog', page('Catálogo', 'Gerencie produtos, imagens, disponibilidade e rota de impressão.', `${catalogFilter}${groupForm}${catalogProductForm(editingProduct, groups, stations, printers)}<div class="grid product-summary-grid">${productCards}</div>`));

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
          const optional = value => String(value || '').trim() || null;
          const payload = { name: form.get('name'), price_cents: priceCents, group_id: form.get('group'), station_id: form.get('station'), printer_id: form.get('printer') || null, availability: form.get('availability'), ncm: optional(form.get('ncm')), cfop: optional(form.get('cfop')), cst_csosn: optional(form.get('cst_csosn')), fiscal_unit: String(form.get('fiscal_unit') || 'UN').trim().toUpperCase() };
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
    return '<div class="admin-selector" aria-label="Escolha a área de administração"><button class="admin-choice" data-admin-panel="users"><strong>Usuários</strong><span>Crie contas, redefina senhas e controle acesso.</span></button><button class="admin-choice" data-admin-panel="printers"><strong>Impressão</strong><span>Impressoras, rotas por setor e fila de jobs.</span></button><button class="admin-choice" data-admin-panel="devices"><strong>Dispositivos</strong><span>Autorize os IPs que podem acessar o PDV.</span></button><button class="admin-choice" data-admin-panel="backups"><strong>Backup</strong><span>Crie, verifique e consulte cópias de segurança.</span></button><button class="admin-choice" data-admin-panel="fiscal"><strong>Fiscal NFC-e</strong><span>Prepare o emissor modelo 65 sem ativar a transmissão.</span></button></div>';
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
    else if (state.adminPanel === 'printers') await renderAdminPrinters();
    else if (state.adminPanel === 'devices') await renderAdminDevices();
    else if (state.adminPanel === 'backups') await renderAdminBackups();
    else if (state.adminPanel === 'fiscal') await renderAdminFiscal();
  }

  async function renderAdminUsers() {
    try {
      const [users, roles] = await Promise.all([api('/users'), api('/roles')]);
      const userRows = users.map(user => `<article class="card user-row"><div><strong>${esc(user.display_name)}</strong><span class="muted">${esc(user.username)}</span><span class="muted">${esc(user.role?.name || '')}</span></div><div class="user-controls"><button class="secondary" data-reset-user="${user.id}">Redefinir senha</button><button class="secondary" data-change-permissions="${user.id}">Alterar permissões</button><button class="secondary" data-toggle-user="${user.id}" data-user-active="${user.active}">${user.active ? 'Desativar' : 'Reativar'}</button><button class="danger" data-delete-user="${user.id}" ${user.id === state.me.user.id ? 'disabled' : ''}>Excluir</button><span class="badge ${user.active ? 'active' : 'cancelled'}">${user.active ? 'Ativo' : 'Inativo'}</span></div>${state.resetUserId === user.id ? `<form class="password-reset" data-password-reset="${user.id}"><label>Nova senha<input type="password" name="password" autocomplete="new-password" minlength="8" required></label><button class="primary">Salvar nova senha</button><button class="secondary" type="button" data-cancel-reset>Cancelar</button></form>` : ''}</article>`).join('') || '<p class="empty">Nenhum usuário cadastrado.</p>';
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
      root.querySelectorAll('[data-change-permissions]').forEach(button => button.addEventListener('click', () => {
        const user = users.find(item => item.id === button.dataset.changePermissions);
        if (user) openPermissionsDialog(user, roles);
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

  function openPermissionsDialog(user, roles) {
    const dialog = document.createElement('dialog');
    dialog.className = 'app-dialog check-dialog';
    dialog.innerHTML = `<form method="dialog" id="permissions-form"><h2>Alterar permissões</h2><p>Defina o perfil de ${esc(user.display_name)}.</p><label>Perfil<select name="role_id">${roles.filter(role => role.active).map(role => `<option value="${role.id}" ${role.id === user.role?.id ? 'selected' : ''}>${esc(role.name)}</option>`).join('')}</select></label><div class="dialog-actions"><button class="secondary" value="cancel">Cancelar</button><button class="primary" value="submit">Salvar permissões</button></div></form>`;
    root.append(dialog);
    dialog.addEventListener('close', () => dialog.remove());
    dialog.querySelector('#permissions-form').addEventListener('submit', async event => {
      event.preventDefault();
      if (event.submitter?.value === 'cancel') {
        dialog.close();
        return;
      }
      const submit = event.currentTarget.querySelector('button.primary');
      submit.disabled = true;
      try {
        await api(`/users/${user.id}`, { method: 'PATCH', body: JSON.stringify({ role_id: new FormData(event.currentTarget).get('role_id') }) });
        dialog.close();
        setNotice('Permissões atualizadas.');
        renderAdminUsers();
      } catch (error) {
        submit.disabled = false;
        showToast(error.message, 'error');
      }
    });
    dialog.showModal();
    dialog.querySelector('select').focus();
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

  async function renderAdminPrinters() {
    try {
      const [printers, stations, jobs] = await Promise.all([api('/printers'), api('/stations'), api('/print-jobs')]);
      const rows = printers.map(printer => `<article class="card line"><div><strong>${esc(printer.name)}</strong><span class="muted">${esc(printer.host)}:${printer.port} · tempo limite ${printer.timeout_ms} ms</span></div><button class="secondary" data-test-printer="${printer.id}">Imprimir teste</button></article>`).join('') || '<p class="empty">Nenhuma impressora térmica cadastrada.</p>';
      const routeForm = `<form id="printer-route-form" class="card form-card"><h2>Rota por setor</h2><div class="form-grid"><label>Setor<select name="station">${stations.filter(station => station.active).map(station => `<option value="${station.id}">${esc(station.name)}</option>`).join('')}</select></label><label>Impressora<select name="printer">${printers.filter(printer => printer.active).map(printer => `<option value="${printer.id}">${esc(printer.name)}</option>`).join('')}</select></label></div><p class="form-help">Produtos sem impressora própria usam a rota cadastrada para o setor.</p><button class="secondary" ${printers.length && stations.length ? '' : 'disabled'}>Salvar rota</button></form>`;
      const jobRows = asList(jobs).map(job => `<article class="card line"><div><strong>Job ${esc(job.id.slice(-8))}</strong><span class="muted">${esc(statusLabel(job.status))}${job.last_error ? ` · ${esc(job.last_error)}` : ''}</span></div>${['FAILED', 'PENDING'].includes(job.status) ? `<button class="secondary" data-retry-job="${job.id}">Tentar novamente</button>` : ''}</article>`).join('') || '<p class="empty">Nenhum job de impressão.</p>';
      shell('admin', page('Impressão', 'Cadastre impressoras, defina rotas e acompanhe a fila.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><form id="printer-form" class="card form-card"><h2>Nova impressora</h2><div class="form-grid"><label>Nome<input name="name" required maxlength="80" placeholder="Ex.: Cozinha"></label><label>Endereço IP<input name="host" required inputmode="decimal" placeholder="Ex.: 192.168.1.50" pattern="[0-9.]+"></label><label>Porta<input name="port" type="number" min="1" max="65535" value="9100" required></label><label>Tempo limite (ms)<input name="timeout_ms" type="number" min="100" max="30000" value="3000" required></label></div><p class="form-help">A impressora deve estar acessível pela rede local. A porta padrão RAW/JetDirect é 9100.</p><button class="primary">Cadastrar impressora</button></form>${routeForm}<h2>Impressoras cadastradas</h2><div class="list">${rows}</div><h2>Fila de impressão</h2><div class="list">${jobRows}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => { state.adminPanel = null; renderAdmin(); });
      root.querySelector('#printer-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/printers', { method: 'POST', body: JSON.stringify({ name: form.get('name'), host: form.get('host'), port: Number(form.get('port')), timeout_ms: Number(form.get('timeout_ms')) }) });
          setNotice('Impressora cadastrada.');
          renderAdminPrinters();
        } catch (error) { showToast(error.message, 'error'); }
      });
      root.querySelectorAll('[data-test-printer]').forEach(button => button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          await api(`/printers/${button.dataset.testPrinter}/test`, { method: 'POST', body: '{}' });
          setNotice('Página de teste adicionada à fila de impressão.');
        } catch (error) { showToast(error.message, 'error'); }
        finally { button.disabled = false; }
      }));
      root.querySelector('#printer-route-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api(`/stations/${form.get('station')}/printer-routes`, { method: 'POST', body: JSON.stringify({ printer_id: form.get('printer') }) });
          setNotice('Rota de impressão configurada.');
          renderAdminPrinters();
        } catch (error) { showToast(error.message, 'error'); }
      });
      root.querySelectorAll('[data-retry-job]').forEach(button => button.addEventListener('click', async () => {
        try {
          await api(`/print-jobs/${button.dataset.retryJob}/retry`, { method: 'POST', body: JSON.stringify({ reason: 'Reprocessamento solicitado pelo administrador' }) });
          setNotice('Job retornou para a fila.');
          renderAdminPrinters();
        } catch (error) { showToast(error.message, 'error'); }
      }));
    } catch (error) {
      shell('admin', page('Impressoras térmicas', 'Cadastre somente endereços IP da rede local.', '<p class="empty">Não foi possível carregar as impressoras.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderAdminDevices() {
    try {
      const devices = asList(await api('/devices'));
      const rows = devices.map(device => `<article class="card line"><div><strong>${esc(device.label)}</strong><span class="muted">${esc(device.ip_address)} · ${device.active ? 'Autorizado' : 'Bloqueado'}</span></div><button class="${device.active ? 'danger' : 'secondary'}" data-toggle-device="${device.id}">${device.active ? 'Bloquear' : 'Autorizar'}</button></article>`).join('') || '<p class="empty">Nenhum dispositivo remoto autorizado.</p>';
      shell('admin', page('Dispositivos', 'Somente IPs cadastrados acessam o PDV pela rede local.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><div class="flash"><strong>Primeiro acesso:</strong> cadastre os dispositivos a partir do servidor (localhost). O próprio servidor permanece permitido para recuperação.</div><form id="device-form" class="card form-card"><h2>Autorizar dispositivo</h2><div class="form-grid"><label>Nome<input name="label" required maxlength="80" placeholder="Ex.: Tablet salão 01"></label><label>Endereço IP<input name="ip_address" required inputmode="decimal" placeholder="Ex.: 192.168.1.24"></label></div><button class="primary">Autorizar IP</button></form><div class="list">${rows}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => { state.adminPanel = null; renderAdmin(); });
      root.querySelector('#device-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        try {
          await api('/devices', { method: 'POST', body: JSON.stringify({ label: form.get('label'), ip_address: form.get('ip_address') }) });
          setNotice('Dispositivo autorizado.');
          renderAdminDevices();
        } catch (error) { showToast(error.message, 'error'); }
      });
      root.querySelectorAll('[data-toggle-device]').forEach(button => button.addEventListener('click', async () => {
        try {
          await api(`/devices/${button.dataset.toggleDevice}`, { method: 'PATCH', body: '{}' });
          setNotice('Acesso do dispositivo atualizado.');
          renderAdminDevices();
        } catch (error) { showToast(error.message, 'error'); }
      }));
    } catch (error) {
      shell('admin', page('Dispositivos', 'Controle o acesso de IPs na rede local.', '<p class="empty">Não foi possível carregar os dispositivos.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderAdminBackups() {
    try {
      const backups = asList(await api('/backups'));
      const rows = backups.map(backup => `<article class="card line"><div><strong>${esc(backup.database_file)}</strong><span class="muted">Verificado em ${new Date(backup.verified_at).toLocaleString('pt-BR')}</span></div><button class="secondary" data-verify-backup="${backup.id}">Verificar integridade</button></article>`).join('') || '<p class="empty">Nenhum backup executado.</p>';
      shell('admin', page('Backup e restauração', 'Crie cópias verificadas. A restauração exige parar o serviço e usar o comando controlado.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><section class="card form-card"><h2>Novo backup</h2><p class="muted">Inclui dump PostgreSQL, imagens do catálogo, configuração não sigilosa e manifesto SHA-256.</p><button class="primary" id="run-backup">Criar backup verificado</button></section><section class="card form-card"><h2>Restauração controlada</h2><p class="muted">Restaure primeiro em banco PostgreSQL isolado com o comando <code>pdv-restore</code>, usando manifesto validado e <code>PDV_RESTORE_DATABASE_URL</code>. Nunca restaure diretamente na operação.</p></section><div class="list">${rows}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => { state.adminPanel = null; renderAdmin(); });
      root.querySelector('#run-backup')?.addEventListener('click', async event => {
        event.currentTarget.disabled = true;
        try { await api('/backups', { method: 'POST', body: '{}' }); setNotice('Backup criado e verificado.'); renderAdminBackups(); }
        catch (error) { event.currentTarget.disabled = false; showToast(error.message, 'error'); }
      });
      root.querySelectorAll('[data-verify-backup]').forEach(button => button.addEventListener('click', async () => {
        try { await api(`/backups/${button.dataset.verifyBackup}/verify`, { method: 'POST', body: '{}' }); setNotice('Integridade confirmada.'); renderAdminBackups(); }
        catch (error) { showToast(error.message, 'error'); }
      }));
    } catch (error) {
      shell('admin', page('Backup e restauração', 'Proteja os dados da operação.', '<p class="empty">Não foi possível carregar os backups.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderAdminFiscal() {
    try {
      const [settings, documents] = await Promise.all([api('/fiscal/settings'), api('/fiscal/documents')]);
      const issues = asList(settings.readiness_issues);
      const issueList = issues.length ? `<ul class="fiscal-issues">${issues.map(issue => `<li>${esc(issue)}</li>`).join('')}</ul>` : '<p class="muted">Cadastros não sigilosos completos. Certificado A1, senha e CSC só serão fornecidos na ativação controlada.</p>';
      const rows = asList(documents).map(document => `<article class="card line"><div><strong>NFC-e rascunho ${esc(String(document.series).padStart(3, '0'))}/${esc(String(document.number))}</strong><span class="muted">Check ${esc(document.check_id.slice(-8))} · ${money(document.total_cents)} · ${esc(statusLabel(document.status))}</span></div></article>`).join('') || '<p class="empty">Nenhum rascunho fiscal criado.</p>';
      const address = asObject(settings.address) || {};
      shell('admin', page('Fiscal NFC-e', 'Configuração preparatória para modelo 65. A transmissão continua desativada.', `<div class="section-actions"><button class="secondary" data-admin-back>Voltar à administração</button></div><div class="flash ${settings.ready_for_activation ? 'success' : 'error'}"><strong>${settings.ready_for_activation ? 'Dados não sigilosos completos.' : 'Configuração pendente.'}</strong>${issueList}</div><form id="fiscal-settings-form" class="card form-card"><h2>Emitente e numeração</h2><div class="form-grid"><label>Ambiente<select name="environment"><option value="HOMOLOGACAO" ${settings.environment === 'HOMOLOGACAO' ? 'selected' : ''}>Homologação</option><option value="PRODUCAO" ${settings.environment === 'PRODUCAO' ? 'selected' : ''}>Produção</option></select></label><label>CNPJ<input name="cnpj" inputmode="numeric" maxlength="14" value="${esc(settings.cnpj || '')}" placeholder="Somente números"></label><label>Inscrição estadual<input name="state_registration" maxlength="20" value="${esc(settings.state_registration || '')}"></label><label>Regime tributário<input name="tax_regime" inputmode="numeric" maxlength="4" value="${esc(settings.tax_regime || '')}"></label><label>Razão social<input name="legal_name" maxlength="120" value="${esc(settings.legal_name || '')}"></label><label>Nome fantasia<input name="trade_name" maxlength="120" value="${esc(settings.trade_name || '')}"></label><label>Código IBGE do município<input name="municipality_code" inputmode="numeric" maxlength="7" value="${esc(settings.municipality_code || '')}"></label><label>Série NFC-e<input name="series" type="number" min="1" max="999" value="${settings.series}"></label><label>Próximo número<input name="next_number" type="number" min="1" max="999999999" value="${settings.next_number}"></label><label>Logradouro<input name="street" maxlength="120" value="${esc(address.street || '')}"></label><label>Número<input name="number" maxlength="20" value="${esc(address.number || '')}"></label><label>CEP<input name="zip_code" inputmode="numeric" maxlength="8" value="${esc(address.zip_code || '')}"></label></div><button class="primary">Salvar configuração preparatória</button></form><section class="card form-card"><h2>Segurança de ativação</h2><p class="muted">Certificado A1, senha do certificado, CSC/ID CSC e, quando aplicável, CSRT ficam fora do banco e não são exibidos nesta tela. A ativação requer homologação SEFAZ, contador responsável e credenciais armazenadas com ACL.</p></section><h2>Rascunhos fiscais</h2><div class="list">${rows}</div>`));
      root.querySelector('[data-admin-back]')?.addEventListener('click', () => { state.adminPanel = null; renderAdmin(); });
      root.querySelector('#fiscal-settings-form')?.addEventListener('submit', async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const optional = key => String(form.get(key) || '').replace(/\D/g, '') || null;
        const text = key => String(form.get(key) || '').trim() || null;
        const button = event.currentTarget.querySelector('button');
        button.disabled = true;
        try {
          await api('/fiscal/settings', { method: 'PUT', body: JSON.stringify({ environment: form.get('environment'), state_code: 'CE', cnpj: optional('cnpj'), state_registration: text('state_registration'), legal_name: text('legal_name'), trade_name: text('trade_name'), municipality_code: optional('municipality_code'), tax_regime: optional('tax_regime'), series: Number(form.get('series')), next_number: Number(form.get('next_number')), address: { street: text('street') || '', number: text('number') || '', zip_code: optional('zip_code') || '' } }) });
          setNotice('Configuração fiscal preparatória salva; transmissão permanece desativada.');
          renderAdminFiscal();
        } catch (error) { button.disabled = false; showToast(error.message, 'error'); }
      });
    } catch (error) {
      shell('admin', page('Fiscal NFC-e', 'Preparação para NFC-e modelo 65.', '<p class="empty">Não foi possível carregar a configuração fiscal.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderReports() {
    if (!state.reportPanel) {
      shell('reports', page('Relatórios', 'Selecione o relatório que deseja consultar.', '<div class="admin-selector report-selector"><button class="admin-choice" data-report-panel="operational"><strong>Operacional</strong><span>Indicadores de pedidos, preparo e cancelamentos.</span></button><button class="admin-choice" data-report-panel="history"><strong>Histórico</strong><span>Consulte checks e todos os lançamentos de cada mesa.</span></button><button class="admin-choice" data-report-panel="productivity"><strong>Produtividade</strong><span>Mix de produtos, garçons, giros de mesa e cozinha.</span></button></div>'));
      root.querySelectorAll('[data-report-panel]').forEach(button => button.addEventListener('click', () => {
        state.reportPanel = button.dataset.reportPanel;
        state.historyCheckId = null;
        renderReports();
      }));
      return;
    }
    if (state.reportPanel === 'history') {
      await renderHistoryReport();
      return;
    }
    if (state.reportPanel === 'productivity') {
      await renderProductivityReport();
      return;
    }
    try {
      const filter = state.reportDate ? `?report_date=${encodeURIComponent(state.reportDate)}` : '';
      const report = await api(`/analytics/overview${filter}`);
      const reportFilter = `<form class="report-filter" id="report-date-form"><label>Data do relatório<input type="date" name="report_date" value="${esc(report.report_date)}"></label><button class="secondary">Aplicar data</button></form>`;
      const kitchenAverage = report.kitchen_cycle_seconds?.average;
      shell('reports', page('Relatórios operacionais', 'Valores representam pedidos registrados, não pagamentos.', `${reportFilter}<div class="stats"><article class="stat">Pedidos registrados<b>${report.orders_registered}</b></article><article class="stat">Valor registrado<b>${money(report.registered_value_cents)}</b></article><article class="stat">Tempo médio de atendimento da cozinha<b>${kitchenAverage === null || kitchenAverage === undefined ? '—' : `${(kitchenAverage / 60).toFixed(1)} min`}</b></article><article class="stat">Cancelamentos<b>${(report.cancellation_rate * 100).toFixed(1)}%</b></article></div><p class="muted">Amostra: ${report.sample_size}; excluídos: ${report.excluded_count}; definição ${esc(report.definition_version)}.</p>`));
      root.querySelector('#main-content').insertAdjacentHTML('afterbegin', '<div class="section-actions"><button class="secondary" data-report-back>Voltar aos relatórios</button></div>');
      root.querySelector('[data-report-back]')?.addEventListener('click', () => { state.reportPanel = null; renderReports(); });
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

  async function renderProductivityReport() {
    try {
      const filter = state.reportDate ? `?report_date=${encodeURIComponent(state.reportDate)}` : '';
      const report = await api(`/analytics/productivity${filter}`);
      const filterForm = `<form class="report-filter" id="productivity-date-form"><label>Data do relatório<input type="date" name="report_date" value="${esc(report.report_date)}"></label><button class="secondary">Aplicar data</button></form>`;
      const productRows = asList(report.product_mix).slice(0, 10).map(row => `<tr><td>${esc(row.product_name)}</td><td>${esc(row.group_name)}</td><td>${row.quantity}</td><td>${money(row.registered_value_cents)}</td></tr>`).join('') || '<tr><td colspan="4">Sem dados.</td></tr>';
      const waiterRows = asList(report.waiters).map(row => `<tr><td>${esc(row.name)}</td><td>${row.orders_registered}</td><td>${row.items_delivered}</td><td>${money(row.registered_value_cents)}</td></tr>`).join('') || '<tr><td colspan="4">Sem dados.</td></tr>';
      const kitchenRows = asList(report.kitchen).map(row => `<tr><td>${esc(row.station_name)}</td><td>${row.items}</td><td>${row.median_cycle_seconds === null ? '—' : `${Math.round(row.median_cycle_seconds)} s`}</td><td>${(row.cancellation_rate * 100).toFixed(1)}%</td></tr>`).join('') || '<tr><td colspan="4">Sem dados.</td></tr>';
      shell('reports', page('Relatórios de produtividade', 'Indicadores operacionais baseados em pedidos registrados; não representam pagamentos ou horas de folha.', `<div class="section-actions"><button class="secondary" data-report-back>Voltar aos relatórios</button></div>${filterForm}<div class="stats"><article class="stat">Checks abertos<b>${report.summary.checks_opened}</b></article><article class="stat">Checks encerrados<b>${report.summary.checks_closed}</b></article><article class="stat">Ticket médio registrado<b>${money(report.summary.average_check_cents)}</b></article><article class="stat">Ciclo mediano da mesa<b>${report.summary.median_table_cycle_seconds === null ? '—' : `${Math.round(report.summary.median_table_cycle_seconds / 60)} min`}</b></article></div><h2>Mix de produtos</h2><div class="table-scroll"><table><thead><tr><th>Produto</th><th>Grupo</th><th>Qtd.</th><th>Valor registrado</th></tr></thead><tbody>${productRows}</tbody></table></div><h2>Produtividade por garçom</h2><div class="table-scroll"><table><thead><tr><th>Garçom</th><th>Pedidos</th><th>Itens entregues</th><th>Valor registrado</th></tr></thead><tbody>${waiterRows}</tbody></table></div><h2>Desempenho da cozinha</h2><div class="table-scroll"><table><thead><tr><th>Setor</th><th>Itens</th><th>Ciclo mediano</th><th>Cancelamentos</th></tr></thead><tbody>${kitchenRows}</tbody></table></div>`));
      root.querySelector('[data-report-back]')?.addEventListener('click', () => { state.reportPanel = null; renderReports(); });
      root.querySelector('#productivity-date-form')?.addEventListener('submit', event => { event.preventDefault(); state.reportDate = new FormData(event.currentTarget).get('report_date'); renderProductivityReport(); });
    } catch (error) {
      shell('reports', page('Relatórios de produtividade', 'Acompanhe a operação por produto, garçom, mesa e cozinha.', '<p class="empty">Não foi possível carregar o relatório.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderHistoryReport() {
    try {
      if (state.historyCheckId) {
        await renderCheckHistoryDetail();
        return;
      }
      const filter = state.reportDate ? `?report_date=${encodeURIComponent(state.reportDate)}` : '';
      const checksPayload = await api(`/analytics/checks${filter}`);
      const checks = asList(checksPayload);
      const rows = checks.map(check => `<button class="card history-check" data-check-id="${check.check_id}"><div><strong>Check ${esc(check.check_id.slice(-8))}</strong><span class="muted">Mesa ${esc(check.table_label)} · aberto em ${new Date(check.opened_at).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}</span></div><div><span class="badge ${esc(check.state.toLowerCase())}">${esc(statusLabel(check.state, check.state_label))}</span><strong>${money(check.total_cents)}</strong></div></button>`).join('') || '<p class="empty">Nenhum check nesta data.</p>';
      const selectedDate = state.reportDate || new Date().toISOString().slice(0, 10);
      shell('reports', page('Relatório histórico', 'Checks do dia, ordenados pelo identificador do check.', `<div class="section-actions"><button class="secondary" data-report-back>Voltar aos relatórios</button></div><form class="report-filter" id="history-date-form"><label>Data do relatório<input type="date" name="report_date" value="${esc(selectedDate)}"></label><button class="secondary">Aplicar data</button></form><div class="list history-list">${rows}</div>`));
      root.querySelector('[data-report-back]')?.addEventListener('click', () => { state.reportPanel = null; renderReports(); });
      root.querySelector('#history-date-form')?.addEventListener('submit', event => {
        event.preventDefault();
        state.reportDate = new FormData(event.currentTarget).get('report_date');
        renderHistoryReport();
      });
      root.querySelectorAll('[data-check-id]').forEach(button => button.addEventListener('click', () => {
        state.historyCheckId = button.dataset.checkId;
        renderHistoryReport();
      }));
    } catch (error) {
      shell('reports', page('Relatório histórico', 'Consulte os lançamentos por check.', '<p class="empty">Não foi possível carregar o histórico.</p>'));
      showToast(error.message, 'error');
    }
  }

  async function renderCheckHistoryDetail() {
    try {
      const checkPayload = await api(`/analytics/checks/${encodeURIComponent(state.historyCheckId)}`);
      const check = asObject(checkPayload);
      if (!check || typeof check !== 'object') throw new Error('Resposta inválida do histórico.');
      const checkOrders = Array.isArray(check?.orders) ? check.orders : [];
      const checkEvents = Array.isArray(check?.events) ? check.events : [];
      const orders = checkOrders.map(order => `<article class="card order"><div class="order-heading"><h3>Pedido ${esc(order.id.slice(-6))}</h3><span class="badge ${esc(order.status.toLowerCase())}">${esc(statusLabel(order.status, order.status_label))}</span></div><div class="order-items">${(Array.isArray(order.items) ? order.items : []).map(item => `<div class="order-item"><div><strong>${esc(item.product_name)}</strong><span class="muted">Quantidade: ${item.quantity} · ${money(item.line_total_cents)}</span></div><span class="badge ${esc(item.status.toLowerCase())}">${esc(statusLabel(item.status, item.status_label))}</span></div>`).join('')}</div></article>`).join('') || '<p class="empty">Sem pedidos registrados.</p>';
      const events = checkEvents.map(event => `<article class="history-event"><strong>${esc(event.description)}</strong><span>${esc(event.actor || 'Sistema')} · ${new Date(event.at).toLocaleString('pt-BR')}</span>${event.reason ? `<span class="muted">Motivo: ${esc(event.reason)}</span>` : ''}${event.old_state_label || event.new_state_label ? `<span class="muted">${esc(event.old_state_label || '—')} → ${esc(event.new_state_label || '—')}</span>` : ''}</article>`).join('') || '<p class="empty">Sem eventos registrados.</p>';
      shell('reports', page(`Check ${check.check_id.slice(-8)} · Mesa ${check.table_label}`, `Aberto em ${new Date(check.opened_at).toLocaleString('pt-BR')} · ${statusLabel(check.state, check.state_label)}.`, `<div class="section-actions"><button class="secondary" data-history-back>Voltar à lista</button></div><h2>Pedidos</h2><div class="list">${orders}</div><h2 class="history-heading">Linha do tempo</h2><div class="card history-timeline">${events}</div>`));
      root.querySelector('[data-history-back]')?.addEventListener('click', () => { state.historyCheckId = null; renderHistoryReport(); });
    } catch (error) {
      showToast(error.message, 'error');
      state.historyCheckId = null;
      renderHistoryReport();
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
      await probeConnection();
      connectRealtime();
      syncPendingOrders();
    } catch {
      renderLogin();
    }
  }

  window.addEventListener('online', async () => {
    if (await probeConnection()) {
      connectRealtime();
      await syncPendingOrders();
      refreshCurrentRoute();
    }
  });
  window.addEventListener('offline', () => setInternetOnline(false));
  window.setInterval(() => probeConnection().then(online => {
    if (online && state.me) syncPendingOrders();
  }), 5_000);
  bootstrap();
})();
