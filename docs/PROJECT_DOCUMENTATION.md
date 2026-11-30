# ClickPDV — Documentação Técnica e Funcional do Projeto

Aplicação local e offline-first de Ponto de Venda (PDV) para operação de salão, bar e cozinha em restaurantes. A especificação de referência está em [PDV_PROJECT_SPEC.md](../PDV_PROJECT_SPEC.md).

---

## 1. Visão Geral da Arquitetura e Fluxo de Funcionamento

O sistema opera em arquitetura cliente-servidor local, com estado autoritativo no servidor e persistência transacional em PostgreSQL:

```text
Navegador (NiceGUI + HTML/CSS/JS)
        │  HTTPS (443) / WSS
        ▼
Caddy 2.10 (Proxy Reverso + TLS Interno + Cabeçalhos de Segurança)
        │  HTTP (8080) + X-Forwarded-For (rede Docker pdv-proxy)
        ▼
FastAPI + Uvicorn (pdv.main / pdv.api)
   ├── Middleware HTTP: request_id, resolução de IP confiável, device_allowed, limite de corpo
   ├── Segurança: cookie opaco HttpOnly, X-CSRF-Token, RBAC
   ├── Serviços de Domínio (pdv.services) ──► SQLAlchemy 2 ──► PostgreSQL 16 (rede interna pdv-backend)
   │                                              │
   │                                     OutboxEvent + PrintJob
   │                                              │
   └── Workers Async (pdv.realtime) ◄─────────────┘
          ├── RealtimeHub (WebSocket) ──► sinaliza "refresh" ao navegador (que reconcilia via HTTP)
          └── Impressão ESC/POS (python-escpos) ──► impressoras térmicas TCP/IP na LAN
```

### Como uma operação acontece de ponta a ponta

1. **Entrada segura (Caddy → FastAPI):** O navegador acessa `https://clickpdv.local` (ou o host definido em `PDV_PUBLIC_HOST`). O Caddy encerra o TLS com sua autoridade certificadora interna (`tls internal`), redireciona HTTP (`80`) para HTTPS (`443`) e encaminha a requisição para `pdv:8080` na rede isolada `pdv-proxy`, preservando o IP de origem em `X-Forwarded-For`.
2. **Controle de dispositivo e sessão (`pdv.main` / `pdv.network` / `pdv.security`):** O middleware do FastAPI resolve o IP real do cliente (aceitando `X-Forwarded-For` apenas de proxies listados em `PDV_TRUSTED_PROXY_IPS`), verifica se o IP está autorizado na tabela `allowed_devices` (ou é loopback) e valida cookie de sessão (`pdv_session`), `Origin` e `X-CSRF-Token` nas rotas mutáveis.
3. **Regra de negócio e persistência (`pdv.services` / `pdv.models`):** O front-end não acessa o banco nem contém regras de negócio; toda validação de preço (em centavos), permissões RBAC, exclusividade de sessão por mesa, transição de estados e idempotência (`Idempotency-Key`) ocorre no servidor dentro de transações curtas no PostgreSQL.
4. **Sinalização em tempo real e impressão (`pdv.realtime`):** Dentro da mesma transação de negócio, eventos são gravados em `outbox_events` e `print_jobs`. Loops assíncronos (`outbox_loop` e worker de impressão) reivindicam registros via `lease` (usando `SELECT ... FOR UPDATE SKIP LOCKED` no PostgreSQL) fora da transação HTTP principal:
   - O `RealtimeHub` envia apenas um sinal leve via WebSocket (`{"type": "refresh", "event_type": ...}`), fazendo o navegador buscar o estado atualizado e confirmado via HTTP.
   - O worker de impressão conecta na impressora térmica via TCP/IP (`python-escpos`) e atualiza o status do job (`SENT`, `FAILED` ou `UNCERTAIN`).

---

## 2. Tecnologias Utilizadas e Papel no Sistema

| Tecnologia | Onde atua | Função no conjunto da aplicação |
| --- | --- | --- |
| **Python 3.14** | Runtime global (`pyproject.toml`) | Linguagem principal do backend, workers assíncronos, scripts CLI e camada de apresentação. |
| **uv** (`uv_build`) | `pyproject.toml`, `uv.lock`, `Dockerfile` | Gerenciador de pacotes, ambientes virtuais e build determinístico (`--locked`), expondo os entrypoints CLI (`pdv`, `pdv-bootstrap`, `pdv-backup`, `pdv-restore`, `pdv-migrate-postgresql`). |
| **FastAPI** | `src/pdv/main.py`, `src/pdv/api.py` | Framework web ASGI que expõe a API REST (`/api/v1/*`), o endpoint WebSocket (`/ws`), os middlewares de segurança/dispositivo, tratamento padronizado de `DomainError` e arquivos estáticos. |
| **Uvicorn** | Integrado ao FastAPI / NiceGUI | Servidor ASGI responsável por servir a aplicação HTTP/WebSocket na porta `8080` e executar os workers `asyncio` no ciclo de vida (`lifespan`). |
| **NiceGUI 4** | `src/pdv/ui.py` | Monta a casca HTML da aplicação web sobre o FastAPI (`ui.run_with`), gerencia viewport/título/ícone e injeta os assets da SPA (`styles.css` e `app.js`). |
| **HTML5 / CSS3 / JavaScript Vanilla** | `src/pdv/ui_static/app.js`, `styles.css` | Interface responsiva (mobile 360px, tablet e desktop) que consome a API HTTP, mantém fila local de pedidos com `Idempotency-Key` em falhas temporárias de rede, reconecta o WebSocket e renderiza prévia de impressão. |
| **Pydantic & pydantic-settings** | `src/pdv/schemas.py`, `src/pdv/config.py` | Validação estrita de contratos de entrada/saída da API e carregamento explícito de configurações via variáveis de ambiente `PDV_*` (sem leitura automática de `.env`). |
| **PostgreSQL 16** | `compose.yml` (`postgres:16-alpine`) | Banco de dados relacional transacional em rede interna (`pdv-backend`), com checksums de dados, autenticação `scram-sha-256` e índices parciais únicos para exclusividade de Check e atribuição. |
| **SQLAlchemy 2 & psycopg 3** | `src/pdv/models.py`, `src/pdv/db.py` | ORM tipado para modelagem relacional, gerenciamento de pool (`pool_pre_ping`, timeout de conexão) e queries concorrentes seguras (`SKIP LOCKED`). |
| **Alembic** | `alembic.ini`, `migrations/versions/` | Controle de versão do schema do banco (`0001` a `0012`), executado automaticamente na inicialização da aplicação (`alembic upgrade head`). |
| **Argon2 (`argon2-cffi`)** | `src/pdv/security.py` | Hashing seguro de senhas dos usuários e tokens de sessão/CSRF, aliado a bloqueio por tentativas de login (`login_attempts`). |
| **python-escpos** | `src/pdv/realtime.py` | Comunicação direta via protocolo ESC/POS sobre TCP/IP (`Network`) com impressoras térmicas locais para emissão de comandas de cozinha/bar e testes. |
| **Caddy 2.10** | `Caddyfile`, `compose.yml` | Proxy reverso de borda (portas `80`/`443`), provedor de HTTPS local com CA interna (`local_certs`), compressão (`zstd`/`gzip`) e cabeçalhos de segurança (`HSTS`, `X-Frame-Options`, `nosniff`). |
| **Docker & Docker Compose** | `Dockerfile`, `compose.yml` | Empacotamento reproduzível em container não-root (`pdv`), sistema de arquivos raiz somente leitura (`read_only: true`, `cap_drop: ALL`), orquestração de banco + app + proxy e persistência em volumes do host. |
| **pg_dump / pg_restore** | `src/pdv/backup.py`, `src/pdv/restore.py` | Utilitários nativos do PostgreSQL (`postgresql-client`) usados para gerar backups consistentes em formato customizado com manifesto SHA-256 e restauração isolada. |
| **Ruff, Mypy (strict), Pytest, httpx** | `pyproject.toml`, `tests/` | Ferramentas de qualidade de código: lint/formatação (`ruff`), checagem estática estrita (`mypy`) e suíte de testes automatizados de API, concorrência, segurança e fluxo operacional. |

---

## 3. Funcionalidades Implementadas

### 3.1. Autenticação, Segurança e Controle de Acesso
- **Sessão segura:** Login com usuário e senha (hash Argon2), emissão de cookie opaco `HttpOnly` (`pdv_session`), expiração por ociosidade (`PDV_SESSION_IDLE_HOURS`, padrão 8h) e expiração absoluta (`PDV_SESSION_ABSOLUTE_HOURS`, padrão 24h), além de proteção contra força bruta (`login_attempts`).
- **Proteção de borda:** Validação de `Origin` (`PDV_ALLOWED_ORIGINS`), exigência de `X-CSRF-Token` em todas as chamadas mutáveis autenticadas e cabeçalhos `X-Content-Type-Options`, `X-Frame-Options` e `Referrer-Policy`.
- **Autorização de dispositivos por IP (`allowed_devices`):** Apenas IPs cadastrados e ativos em **Administração > Dispositivos** (ou loopback local) podem acessar a aplicação; qualquer outro IP recebe `403 DEVICE_BLOCKED`.
- **RBAC por papéis editáveis:** Papéis pré-configurados (**Administrador**, **Garçom**, **Garçom Líder**, **Cozinha**) com permissões granulares (`users:manage`, `orders:cancel`, `tables:close`, `printers:configure`, etc.). Alterar o papel de um usuário revoga automaticamente suas sessões ativas.

### 3.2. Operação de Salão, Mesas e Checks
- **Checks dinâmicos (`table_sessions`):** Cada atendimento é um **Check** identificado por `check_id`. Ao clicar em **Nova mesa**, o usuário informa número ou nome; o sistema cria/reaproveita a mesa e abre um Check único (protegido por índice parcial no PostgreSQL para impedir duas sessões abertas simultaneamente na mesma mesa).
- **Atribuição e transferência:** Controle de garçom responsável por Check e transferência explícita de mesa/sessão (`/api/v1/table-sessions/{id}/transfer`).
- **Lançamento de pedidos idempotente:** Cálculo de preços e adicionais feito exclusivamente no servidor (valores inteiros em centavos), snapshots históricos de nome/preço do produto e exigência de `Idempotency-Key` persistida para evitar duplicidade em retentativas.
- **Cancelamento e entrega:**
  - Entrega por item pelo garçom (`/api/v1/orders/{id}/items/{item_id}/deliver`).
  - Cancelamento de itens não entregues (incluindo itens já prontos) permitido ao **Garçom Líder** (ou perfis com `orders:cancel`) em qualquer mesa do restaurante, atualizando o total, removendo da tela da cozinha e registrando auditoria.
- **Fechamento e prévia não fiscal:** O fechamento do Check exige conectividade de internet verificada pelo servidor (`pdv.connectivity`). Após fechar, exibe prévia de comprovante térmico não fiscal com opção **Simular impressão**.

### 3.3. Cozinha e Bar (KDS) e Notificações
- **Setores independentes:** Setores padrão **Cozinha** (`COZINHA`) e **Bar** (`BAR`), com roteamento automático de tickets por item.
- **Fluxo KDS:** Visualização de tickets pendentes/em preparo, ação de iniciar ticket (`/start`) e marcar item individual como pronto (`/ready`).
- **Avisos persistidos:** Quando a cozinha/bar conclui um item, uma notificação persistida é gerada para o salão (`/api/v1/notifications`) e um sinal de atualização é enviado via WebSocket.

### 3.4. Catálogo e Mídia
- **Estrutura de cardápio:** Grupos de produtos, grupos de opções/adicionais, produtos com preço em centavos, setor de preparo e rota opcional de impressora específica por produto (sobrescrevendo a rota padrão do setor).
- **Upload de imagens:** Armazenamento local controlado em `PDV_DATA_DIR` com validação de tamanho máximo (`PDV_PRODUCT_IMAGE_MAX_BYTES`, padrão 5 MB).
- **Acesso somente leitura:** Perfis operacionais (**Garçom**, **Garçom Líder**, **Cozinha**) visualizam o catálogo sem permissão de edição.

### 3.5. Impressão Térmica (ESC/POS)
- **Cadastro e roteamento:** Configuração de impressoras TCP/IP privadas/loopback (IP, porta, timeout) e associação por setor (`/api/v1/stations/{id}/printer-routes`) ou por produto.
- **Fila confiável (`print_jobs`):** Worker assíncrono com controle por `lease`. Falhas conhecidas são retentadas até 3 vezes; timeouts após possível envio entram em estado `UNCERTAIN` e exigem reimpressão explícita e auditável pela interface.
- **Teste e simulação:** Página de teste direto pela tela de administração e botão **Simular impressão** para validação sem hardware conectado.

### 3.6. Conectividade e Resiliência de Rede
- **Indicador de status:** Sonda periódica de internet (`pdv.connectivity`, em cache curto) exibida continuamente na UI (`Status: Online` / `Status: Offline`).
- **Continuidade local:** Se a comunicação com o servidor local oscilar durante o lançamento de um pedido, o front-end armazena o pedido localmente com a mesma `Idempotency-Key` e sincroniza automaticamente ao restabelecer a conexão. O fechamento de Check permanece bloqueado quando não há internet.

### 3.7. Relatórios e Histórico
- **Operacional:** Totais de pedidos registrados, cancelamentos e percentis de tempo de ciclo da cozinha (valores não representam faturamento/caixa).
- **Histórico:** Filtro por data de abertura e ordenação por `check_id`, exibindo pedidos, itens e linha do tempo completa (lançamento, preparo, entrega e cancelamento).
- **Produtividade:** Mix de produtos, pedidos/itens entregues por garçom, checks/ciclo mediano de mesa e ciclo/cancelamento por setor.

### 3.8. Backup, Restauração e Prontidão Fiscal
- **Backup completo (`pdv-backup` / UI Administração > Backup):** Gera arquivo `.dump` via `pg_dump`, copia imagens do catálogo e configuração não sigilosa e grava um manifesto com hashes **SHA-256**.
- **Restauração isolada (`pdv-restore`):** Valida integridade via manifesto e exige banco de destino isolado (`PDV_RESTORE_DATABASE_URL` + `--confirm --isolated`).
- **Preparação NFC-e (`pdv.fiscal`):** Estrutura de dados do emitente (`FiscalSettings`), campos fiscais nos produtos (`NCM`, `CFOP`, `CST/CSOSN`), snapshots fiscais nos itens de pedido e validação de prontidão (`fiscal_readiness`). A transmissão para SEFAZ permanece desativada por projeto (ver [FISCAL_NFCE_CE.md](FISCAL_NFCE_CE.md)).

### Fora de escopo atual
Não estão implementados por definição de escopo: processamento de pagamentos/TEF, fechamento de caixa financeiro, delivery, autoatendimento por QR Code e controle avançado de estoque.

---

## 4. Instalação, Configuração e Execução

### 4.1. Implantação Oficial com Docker Compose (PostgreSQL + Caddy HTTPS)

Esta é a topologia recomendada para operação local/LAN (`compose.yml`): o PostgreSQL não expõe porta externa, a aplicação `pdv` roda com sistema de arquivos somente leitura e o Caddy expõe apenas `80/443`. Consulte também [COMPOSE_DELIVERY.md](COMPOSE_DELIVERY.md).

1. **Arquivo de ambiente fora do repositório:** Copie `compose.runtime.env.example` para um diretório protegido (ex.: `D:\ClickPDV\runtime.env`) e defina `PDV_POSTGRES_PASSWORD`, `PDV_HOST_DATA_DIR` (ex.: `D:/ClickPDV/data`) e `PDV_PUBLIC_HOST` (padrão `clickpdv.local`).
2. **Subir os serviços:**
   ```powershell
   docker compose --env-file D:\ClickPDV\runtime.env up -d --build
   ```
3. **Provisionar restaurante e administrador (primeira execução):**
   ```powershell
   docker compose --env-file D:\ClickPDV\runtime.env exec pdv pdv-bootstrap --restaurant "Meu Restaurante" --admin-username admin
   ```
4. **Confiar na CA interna do Caddy e resolver o host:**
   - Exporte a raiz da CA: `docker compose --env-file D:\ClickPDV\runtime.env cp caddy:/data/caddy/pki/authorities/local/root.crt .\clickpdv-local-ca.crt` e instale-a em **Autoridades de Certificação Raiz Confiáveis** nos dispositivos da LAN.
   - Aponte `clickpdv.local` para o IP do servidor no DNS local ou no arquivo `hosts` (`127.0.0.1 clickpdv.local` para acesso na própria máquina).
5. **Autorizar o primeiro dispositivo:**
   - Em acesso via Docker Desktop (Windows), o tráfego chega ao proxy pelo gateway da rede Docker (`172.30.0.1` / `192.168.65.1`). Cadastre o IP em `allowed_devices` para liberar o acesso inicial e gerencie os demais terminais da LAN em **Administração > Dispositivos**.
6. **Acessar:** `https://clickpdv.local`.
7. **Inicialização automática:** Scripts disponíveis em `deploy/linux/clickpdv.service` e `deploy/windows/Install-ClickPDVStartup.ps1`.

### 4.2. Execução em Desenvolvimento Local (sem Docker)

Pré-requisitos: **Python 3.14** e **`uv`**.

```powershell
cd D:\dev\pdv
uv sync
uv run pdv-bootstrap --restaurant "Meu Restaurante" --admin-username admin
uv run pdv
```

A aplicação inicia em `http://127.0.0.1:8080`.

### 4.3. Variáveis de Ambiente (`PDV_*`)

O sistema não carrega arquivos `.env` automaticamente (`env_file=None`). Principais variáveis:

| Variável | Padrão | Uso |
| --- | --- | --- |
| `PDV_DATABASE_URL` | `sqlite:///./data/pdv.db` | URL de conexão com o banco (em produção/Docker: `postgresql+psycopg://...`). |
| `PDV_DATA_DIR` | `./data` | Diretório persistente de imagens e backups locais. |
| `PDV_SECURE_COOKIES` | `false` | Deve ser `true` quando servido atrás de HTTPS. |
| `PDV_ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Origens permitidas para chamadas mutáveis e WebSocket. |
| `PDV_TRUSTED_PROXY_IPS` | `""` | CIDRs de proxies confiáveis para leitura de `X-Forwarded-For` (no Compose: `172.30.0.0/24`). |
| `PDV_SESSION_IDLE_HOURS` | `8` | Tempo limite de inatividade da sessão (1 a 24h). |
| `PDV_SESSION_ABSOLUTE_HOURS` | `24` | Tempo máximo absoluto da sessão (1 a 72h). |
| `PDV_INTERNET_PROBE_URL` | `https://www.gstatic.com/generate_204` | Endpoint usado para verificar conectividade externa. |

---

## 5. Principais Endpoints da API (`/api/v1`)

- **Autenticação:** `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
- **Administração e Dispositivos:** `GET/POST /users`, `GET/POST /roles`, `GET/POST/PATCH /devices`, `GET/POST/PATCH /printers`, `POST /stations/{id}/printer-routes`, `GET /print-jobs`
- **Catálogo:** `GET/POST /product-groups`, `GET/POST /option-groups`, `GET/POST/PATCH /products`, `PUT /products/{id}/image`
- **Salão e Pedidos:** `GET/POST /tables`, `POST /tables/{id}/sessions`, `POST /table-sessions/{id}/transfer`, `POST /table-sessions/{id}/close`, `GET/POST /orders`, `POST /orders/{id}/items/{item_id}/cancel|deliver`
- **Cozinha/Bar (KDS) e Avisos:** `GET /kitchen/tickets`, `POST /kitchen/tickets/{id}/start`, `POST /kitchen/tickets/{id}/items/{item_id}/ready`, `GET /notifications`, `POST /notifications/{id}/read`
- **Relatórios, Fiscal, Backup e Saúde:** `GET /analytics/overview`, `GET /health/live`, `GET /health/ready`, `GET /fiscal/readiness`, `POST /backups`
- **Tempo real:** `WS /ws`

---

## 6. Verificações e Qualidade de Código

```powershell
uv run ruff check src tests migrations
uv run mypy src\pdv
uv run pytest -q --basetemp D:\dev\pdv\.test-tmp
uv run python -m compileall -q src migrations
```
