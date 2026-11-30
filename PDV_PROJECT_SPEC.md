# PDV local para restaurantes — especificação de engenharia

**Estado:** especificação de referência para implementação incremental · **Idioma:** pt-BR · **Escopo:** instalação por restaurante · **Revisão:** 21/11/2026

## 1. Contrato do documento

Este documento é a fonte de verdade para um PDV de salão operado por funcionários. Define o comportamento observável, persistência, segurança, contratos e gates de entrega. O Codex deve implementar fatias verticais pequenas, sem interpretar recomendações como funcionalidades prontas. Se uma decisão mudar, registrar um ADR, atualizar requisitos, migrações, contratos e testes na mesma mudança.

**Decisões definitivas (D):** servidor local, operação LAN sem depender da internet para pedidos/KDS, Python, FastAPI, NiceGUI inicial, SQLAlchemy 2, Alembic, PostgreSQL local, monólito modular, WebSockets para atualização, pedidos apenas por funcionários autorizados, KDS, impressão desacoplada e relatórios operacionais. **Recomendações de engenharia (R):** parâmetros numéricos, regras de encerramento, retenção, provisionamento TLS e limites de instalação abaixo; validar em piloto antes de prometer SLA comercial. **Fora do escopo:** QR Code, cardápio digital, interface ou sessões de clientes, chamada de garçom, autoatendimento, delivery, marketplace, pagamentos, caixa, conciliação e estoque avançado. NFC-e modelo 65 encontra-se somente em preparação, desativada até credenciamento, homologação e ativação controlada. Valores de pedidos não são receita recebida.

O escopo de cada instalação é um restaurante. `restaurants` contém uma linha de identidade/configuração local; `restaurant_id` nas entidades facilita auditoria e migração futura, mas **não** autoriza multiempresa na mesma instância. Não existe fluxo público anônimo de operação. Integrações externas não são necessárias para criar, consultar ou preparar pedidos.

## 2. Requisitos rastreáveis

### 2.1 Funcionais

| Código | Comportamento exigido | Evidência de aceite |
|---|---|---|
| RF-001 | Administrador provisiona usuários, papéis e permissões; desativação revoga acesso | Usuário desativado não consegue API, UI ou WS |
| RF-002 | Login, logout, expiração e revogação local de sessões | Cookie revogado falha inclusive após reinício |
| RF-003 | Gestor administra grupos, subgrupos, produtos, imagens, preços, opções e disponibilidade | Produto esgotado permanece visível e é recusado na confirmação |
| RF-004 | Gestor cadastra mesas, terminais, setores, rotas e impressoras | Atributos inválidos e duplicados geram erro controlado |
| RF-005 | Garçom autorizado abre sessão de mesa e assume responsabilidade exclusiva | Abertura simultânea resulta em uma sessão ativa |
| RF-006 | Responsável ou gestor transfere mesa com histórico e notificação ao novo responsável | Notificação pronta usa responsável atual |
| RF-007 | Garçom cria pedido com itens, quantidades, opções e observações; servidor calcula preço | Payload com preço adulterado não altera total |
| RF-008 | Mesmo pedido reenviado com mesma chave e corpo recebe a mesma resposta | Há exatamente um pedido, tickets e efeitos lógicos |
| RF-009 | Garçom consulta pedidos/estados da sessão; usuários não autorizados não acessam outra mesa | 403/404 conforme política de autorização |
| RF-010 | KDS mostra tickets por setor, mesa, entrada, tempo, itens e observações | Tela de cozinha responde ao filtro de setor |
| RF-011 | Cozinha inicia/conclui itens ou ticket, com gesto de duplo toque/clique e confirmação acessível | Estado é persistido; repetição não duplica conclusão |
| RF-012 | Garçom recebe aviso quando itens ficam prontos e confirma entrega separadamente | `ready_at` e `delivered_at` diferem e são auditáveis |
| RF-013 | Cancelamento obedece estado e permissão, preserva histórico e informa KDS | Cancelamento indevido devolve conflito/permissão |
| RF-014 | Comandas são enfileiradas por setor e impressas com rastreio e retentativa | Impressora desligada não desfaz pedido |
| RF-015 | Gestor consulta histórico, métricas, percentis e filtros por data/mesa/sessão/produto/setor | Cálculos conferem com eventos de teste |
| RF-016 | Administrador executa backup verificado e restauração controlada | Restauração em ambiente isolado passa `integrity_check` |
| RF-017 | Operação é auditada: permissões, preço, cancelamentos, transferência, reimpressão e configuração | Ação, ator e horário persistem sem segredo |
| RF-018 | Cliente web identifica desconexão e reconcilia o estado após reconexão | Pedido só aparece confirmado com resposta do servidor |

### 2.2 Não funcionais e alvos iniciais

| Código | Exigência e validação |
|---|---|
| RNF-001 | Operar sem internet; teste com WAN cortada e LAN ativa para login, pedidos, KDS e impressão. |
| RNF-002 | PostgreSQL local em volume persistente, pool limitado, transações curtas, backup `pg_dump` e restauração isolada; teste de concorrência e reinício. |
| RNF-003 | Autenticação, autorização por ação e recurso, TLS, CSRF, limites de entrada e logs sem credenciais; testes negativos. |
| RNF-004 | Nenhum estado confirmado só por WebSocket; recuperação por snapshot HTTP após lacuna de sequência ou reconexão. |
| RNF-005 | Efeitos assíncronos duráveis e ao menos uma tentativa após reinício; deduplicação em consumidores. |
| RNF-006 | Acessibilidade básica: alvos de toque amplos, teclado e confirmação alternativa ao duplo clique, contraste e estado por texto. |
| RNF-007 | Alvo de piloto, a medir no hardware real: 20 terminais, 10 pedidos/minuto por 30 min, p95 de confirmação HTTP < 1,5 s na LAN sem impressão síncrona; corrigir gargalos antes de compromisso contratual. |
| RNF-008 | Disponibilidade limitada pelo servidor e LAN únicos; monitorar e testar recuperação de falhas; documentar RPO/RTO medidos. |
| RNF-009 | UTC persistido, zona IANA do restaurante para exibição e filtros de calendário; dinheiro em centavos inteiros. |
| RNF-010 | Migrações reversíveis quando possível; backup antes de alteração destrutiva; rollback de versão documentado. |
| RNF-011 | UI responsiva testada em largura móvel de ~360 px e tablet; comandos críticos visíveis, sem hover obrigatório. |
| RNF-012 | Telemetria, logs e diagnóstico locais, sem serviço remoto obrigatório; retenção e espaço em disco monitorados. |

## 3. Arquitetura e implantação

```mermaid
flowchart TD
  W["Navegador do garçom"] --> A["FastAPI e NiceGUI"]
  K["KDS no navegador"] --> A
  M["Administração e relatórios"] --> A
  A --> S["Serviços de aplicação e domínio"]
  S --> B["PostgreSQL local em volume persistente"]
  S --> O["Outbox e workers locais"]
  O --> B
  O --> P["Impressoras por setor"]
  O --> A
```

Servidor único ligado por Ethernet ao switch/roteador; celulares e tablets por Wi-Fi, impressoras TCP/IP na LAN; IP reservado por DHCP e nome local resolvível estável. Instalação por cliente, processo ASGI único inicialmente, worker de tarefas integrado ao mesmo serviço com eleição/lease no banco. **R:** processo separado de worker se a impressão bloquear o processo web; usar a mesma política de claim e não depender de memória compartilhada. NiceGUI e FastAPI devem compartilhar autenticação e serviços; nunca chamar endpoints com credenciais administrativas embutidas. Evitar múltiplos processos Uvicorn até comprovar que conexões NiceGUI, broadcast e workers funcionam sem estado em memória entre processos. O banco é a única verdade durável.

Direção de dependências: `ui/api -> application -> domain`; `infrastructure -> interfaces de application/domain`; composição em `main.py`. Uma unidade de trabalho gerencia toda a transação de um caso de uso. A UI recebe DTOs; não acessa ORM diretamente. Dados e banco ficam em volumes persistentes fora do código, com permissões do usuário de serviço. Rotas e serviços aceitam `restaurant_id` do contexto de instalação, nunca do corpo do cliente.

| Módulo | Responsabilidade | Dependência autorizada |
|---|---|---|
| identity | Senhas, sessão, RBAC, provisionamento | core, banco |
| catalog | Produtos, grupos, opções, preço, disponibilidade | identity, banco |
| tables | Mesas, sessões, responsável e histórico | identity, banco |
| orders | Confirmação, snapshots, idempotência, cancelamento, entrega | catalog, tables, identity |
| kitchen | Setores, tickets, estados e distribuição | orders, identity |
| printing | Rotas, jobs, adaptadores ESC/POS, reimpressão | kitchen, orders, identity |
| notifications | Avisos persistidos e leitura | orders, tables, kitchen |
| analytics | Consultas de leitura sobre snapshots e eventos | modelos publicados dos módulos |
| core/infrastructure | Config, conexão, UoW, outbox, WS, logs, backup | sem regra de negócio |

Estrutura sugerida: `pyproject.toml`, `.env.example`, `src/pdv/{main.py,config.py,core/,modules/{identity,catalog,tables,orders,kitchen,printing,notifications,analytics,terminals}/,infrastructure/{persistence,realtime,background_jobs,printers}/,ui/{admin,waiter,kitchen,analytics,components}/}`, `migrations/versions/`, `tests/{unit,integration,e2e,failure}/`, `scripts/{bootstrap,backup,restore}.py`, `deploy/{systemd,windows}/`, `docs/{architecture,database,security,deployment,adr}/`. Em cada módulo, criar `domain/`, `application/`, `infrastructure/`, `api/` apenas quando houver código real. Compartilhar apenas DTOs e interfaces explícitas; sem importação circular.

Stack aprovada: Python, FastAPI/Pydantic 2/pydantic-settings, NiceGUI, Uvicorn, SQLAlchemy 2/Alembic, PostgreSQL, WebSockets, python-escpos com driver substituível, Pytest/HTTPX, Playwright para fluxos críticos, SQL/Pandas/Plotly para análises apropriadas, Ruff e mypy/Pyright, Docker Compose e uv ou equivalente. Fixar versões exatas em lockfile **na implementação**, após verificar compatibilidade e suporte atuais; este documento fixa linhas arquiteturais, não versões transitórias. SQL agregado deve ser preferido a carregar todo o histórico em Pandas. ESC/POS só com teste no modelo físico. PostgreSQL usa transações explícitas, índices parciais e locks/advisory locks onde necessários para manter invariantes.

## 4. Políticas operacionais fechadas para o MVP

| Tema | Regra inicial (R, validar em piloto) |
|---|---|
| Abertura/posse | Uma sessão ativa por mesa; quem abre se torna responsável se tiver `tables:assign`. Outro garçom só consulta se autorizado; transferência exige dono atual ou gerente. |
| Encerramento | Só gerente ou responsável com `tables:close`; proibir enquanto houver itens não entregues/não cancelados ou jobs de cozinha pendentes. Não depender do estado da impressora para fechar, mas exibir alerta de jobs falhos. Não inferir pagamento. |
| Transferência | Atualização atômica fecha atribuição anterior e cria nova; notificações futuras destinadas ao responsável ativo **na hora da geração**; avisos já criados mantêm destinatário histórico. |
| Cancelamento | Item ainda `RECEIVED`/`PREPARING`: gerente com motivo obrigatório; `READY` exige gerente e confirmação explícita; `DELIVERED` não cancela no MVP, requer correção administrativa fora do fluxo. Cancelar pedido apenas se todos os itens forem canceláveis; cancelamento parcial via item. |
| Entrega | Responsável atual ou gerente confirma cada item pronto; registrar ator e horário; não presumir entrega automática. A sessão pode ficar aberta com itens entregues. |
| Reimpressão | Gerente com `printers:reprint`, motivo obrigatório, job novo apontando para original, etiqueta REIMPRESSÃO; duplicidade física é possível. |
| Produto removido | Desativação lógica; snapshots históricos preservados; produto inativo não pode ser selecionado. |
| Falha servidor | UI bloqueia alterações, mantém rascunho local efêmero sem confirmar, permite reenviar com mesma chave após reconexão. Se resposta incerta, consultar idempotência antes de reenviar. |
| Retenção | Proposta: logs diagnósticos 30 dias com rotação; auditoria e dados de pedido sem purga automática no MVP; backup diário por 30 dias e semanal por 12 semanas em mídia separada; validar política legal/contratual local. |
| Certificados | CA privada da instalação distribuída por canal administrativo controlado e registrada nos dispositivos; certificado servidor com SAN para nome/IP estáveis. Em dispositivos sem confiança instalada, bloquear produção em HTTP. Rotação testada. |
| Impressoras | Compatibilidade declarada por modelo/firmware testados; TCP/IP ESC/POS inicial, timeout e reimpressão controlados. |

## 5. Modelo de domínio e invariantes

**Mesa** é local físico; **sessão de mesa** é atendimento delimitado com identificador próprio; **pedido** agrupa itens confirmados de uma sessão; **item** é unidade lógica com quantidade e snapshots; **ticket** é trabalho de um setor com subconjunto de itens (um item tem exatamente uma rota principal no MVP); **notificação** registra um aviso para usuário; **job de impressão** registra intenção de enviar bytes; **outbox** registra efeito pós-commit. `order.created` significa persistido, e `RECEIVED` significa roteado ao setor, não impresso. Se item não exigir preparo, configurá-lo para um setor operacional compatível, mantendo trilha uniforme, ou definir explicitamente fluxo especial em ADR posterior.

Invariantes: uma sessão ativa por mesa; um responsável exclusivo ativo por sessão; pedidos só em sessão `OPEN`; preço e configuração de opções recalculados dentro da transação; quantidades inteiras 1..99 no MVP; dinheiro não negativo em centavos; exclusões históricas proibidas; estados/horários só avançam por comandos autorizados; item/ticket de mesmo pedido e setor; agregado READY somente quando todos os itens não cancelados estão READY ou DELIVERED; pedido DELIVERED quando todos os itens não cancelados estão DELIVERED; pedido CANCELLED quando todos os itens estão CANCELLED; se houver mistura, mostrar estado derivado `PARTIAL` na UI, sem persistir estado agregado contraditório. Um pedido integralmente cancelado não integra tempos de entrega.

### 5.1 Máquinas de estado

| Objeto | Estados persistidos | Transições válidas e comando |
|---|---|---|
| Sessão | OPEN, CLOSED | abrir -> OPEN; fechar OPEN -> CLOSED se invariante de fechamento satisfeita; CLOSED terminal |
| Item | RECEIVED, PREPARING, READY, DELIVERED, CANCELLED | RECEIVED -> PREPARING/READY/CANCELLED; PREPARING -> READY/CANCELLED; READY -> DELIVERED/CANCELLED mediante gerente; terminal DELIVERED/CANCELLED |
| Ticket | RECEIVED, PREPARING, READY, CANCELLED | derivado do conjunto de `kitchen_ticket_items`; RECEIVED -> PREPARING -> READY, podendo RECEIVED -> READY; CANCELLED se todos os itens cancelados; misto = PARTIAL derivado |
| Pedido | CREATED (transitório dentro da transação), RECEIVED, PREPARING, READY, DELIVERED, CANCELLED | persistir `RECEIVED` ao roteamento inicial atômico; estados seguintes derivados dos itens; `PARTIAL` é DTO, não gravação; CREATED não visível após commit |

Operações que afetem mais de um item alteram todos os itens elegíveis **na mesma transação** com versão esperada; falha parcial causa rollback. `order_events` guarda transições por item/ticket/pedido com `old_state`, `new_state`, `actor_id`, horário e metadados. `orders.status` pode ser cache derivado revalidado na transação; a máquina canônica é a dos itens. Um ticket integralmente concluído sai da visão ativa, mas permanece consultável. O gesto de duplo clique/toque solicita conclusão e mostra confirmação com mesa, quantidade e setor; botão simples “Concluir” acessível por teclado oferece a mesma ação. `POST` repetido com mesma versão devolve resultado idempotente se mesmo comando identificado, senão 409.

### 5.2 Fluxo transacional de criação

1. API autentica sessão, verifica `orders:create`, valida formato e chave `Idempotency-Key` UUID/ULID gerada pelo cliente para esta intenção.
2. Canonicaliza payload (campos ordenados, identificadores/quantidades/opções/observações normalizadas), calcula hash com contexto de rota, ator e restaurante. Dentro de transação PostgreSQL curta, tenta reservar a chave em `(restaurant_id, actor_id, operation, key)`; colisão retorna resultado já persistido ou 409 se hash difere.
3. Reconsulta sessão OPEN e permissão de atuar nela; carrega produtos, disponibilidade, grupos de opção e rota, verifica revisão corrente; valida mínimos/máximos e valores; cria snapshots de nome/preço/opção e calcula total em centavos com aritmética inteira.
4. Insere pedido, itens, opções, tickets por setor e associação de itens, eventos iniciais, outbox de notificação/roteamento e intenções de impressão de modo idempotente; grava a resposta HTTP serializada na linha de idempotência. Um único commit.
5. Só após commit devolve 201 e sinaliza worker/WS. Impressora ou socket indisponível não reverte o pedido. Falha antes do commit não confirma nada; falha de rede após commit é resolvida repetindo mesma chave e payload ou consultando a chave.

O servidor não aceita `unit_price`, `total`, `actor_id`, `restaurant_id`, `status` ou `created_at` no corpo. Não executar I/O externo dentro da transação. Janela de retenção da chave: enquanto o pedido existir para permitir replay determinístico; nunca expirar automaticamente sem política documentada de deduplicação histórica.

## 6. Esquema relacional inicial

Convenções PostgreSQL: UUID/ULID em `TEXT`, UTC em `TIMESTAMPTZ`, `BOOLEAN` para flags, centavos em `INTEGER`, enums em `TEXT` com `CHECK` quando necessários e metadados em `JSONB`. `id TEXT PRIMARY KEY` salvo tabelas de junção; `restaurant_id TEXT NOT NULL REFERENCES restaurants(id) ON DELETE RESTRICT` em toda tabela operacional. Campos `created_at`, `updated_at` quando relevantes; `version INTEGER NOT NULL DEFAULT 1` em agregados concorrentes. Índices B-tree e parciais conforme filtros. Todos os FKs `RESTRICT/NO ACTION` por padrão; `CASCADE` somente em junções puramente configuráveis sem histórico. Nenhum delete físico de dados referenciados. Regras entre linhas, como FK composta de mesmo restaurante e total calculado, exigem constraints compostas/triggers ou validação transacional acompanhada de testes; não confiar apenas no código UI.

| Tabela | Campos essenciais, vínculos e restrições | Índices e política |
|---|---|---|
| `restaurants` | `id`, `name TEXT NOT NULL`, `timezone TEXT NOT NULL` IANA, `currency TEXT DEFAULT 'BRL'`, `created_at`; uma linha por instalação | `CHECK(currency='BRL')` inicial; sem delete |
| `users` | `id`, `restaurant_id`, `username TEXT NOT NULL`, `display_name`, `password_hash`, `active INTEGER`, `credential_version`, `created_at`, `updated_at`; senha só hash | `UNIQUE(restaurant_id, username COLLATE NOCASE)`; desativar, nunca apagar após operação |
| `roles` | `id`, `restaurant_id`, `code`, `name`, `active`; `code` estável | `UNIQUE(restaurant_id,code)`; RESTRICT se atribuído |
| `permissions` | `code TEXT PRIMARY KEY`, `description`; catálogo interno de permissões | código global; migrações versionadas |
| `user_roles` | `user_id FK users`, `role_id FK roles`, `assigned_at`, `assigned_by FK users`; PK `(user_id,role_id)` | índice `(role_id,user_id)`; remoção controlada e auditada |
| `role_permissions` | `role_id FK roles`, `permission_code FK permissions`; PK composta | índice inverso por permission_code; remoção auditada |
| `auth_sessions` | `id`, `user_id`, `token_hash UNIQUE`, `created_at`, `expires_at`, `last_seen_at`, `revoked_at`, `credential_version`, `terminal_id NULL`; token opaco só em cookie | `(user_id,revoked_at,expires_at)`; limpeza apenas expirada sob política |
| `terminals` | `id`, `restaurant_id`, `name`, `kind CHECK(WAITER/ADMIN/KDS/CASHIER)`, `active`, `enrollment_secret_hash NULL`, `last_seen_at`; rótulo não é prova de identidade | `UNIQUE(restaurant_id,name)`; desativar |
| `printers` | `id`, `restaurant_id`, `name`, `connection_type CHECK(TCP)`, `host`, `port CHECK(1..65535)`, `active`, `encoding`, `paper_width`, `timeout_ms`, `config_json`; validar host/IP permitido | `UNIQUE(restaurant_id,name)`; desativar, sem credenciais em claro |
| `terminal_printers` | `terminal_id FK`, `printer_id FK`, `purpose`, `active`; PK `(terminal_id,printer_id,purpose)` | vínculos configuráveis; não determina sozinho rota da cozinha |
| `station_printers` | `station_id FK kitchen_stations`, `printer_id FK printers`, `kind CHECK(TICKET/CONFERENCE)`, `active`; PK `(station_id,printer_id,kind)` | rota autoritativa de impressão de setor; mesmo restaurante; desativação lógica do vínculo |
| `kitchen_stations` | `id`, `restaurant_id`, `code`, `name`, `active`, `target_seconds NULL`; `COZINHA` e `BAR` no bootstrap | `UNIQUE(restaurant_id,code)`; desativar |
| `product_groups` | `id`, `restaurant_id`, `parent_id FK product_groups NULL`, `name`, `sort_order`, `active`; máximo um nível de subgrupo no MVP | `UNIQUE(restaurant_id,parent_id,name)` exige índice especial para `parent_id IS NULL`; impedir ciclos e terceiro nível |
| `products` | `id`, `restaurant_id`, `group_id FK`, `name`, `description`, `image_path NULL`, `price_cents CHECK>=0`, `availability CHECK(ACTIVE/SOLD_OUT/HIDDEN)`, `unavailable_reason NULL`, `sort_order`, `station_id FK`, `active`, `version`; horário programado fica fora do MVP | `(restaurant_id,group_id,availability,sort_order)`, nome para busca; desativar |
| `option_groups` | `id`, `restaurant_id`, `name`, `min_select`, `max_select`, `allow_quantity`, `active`; `0<=min<=max` | `UNIQUE(restaurant_id,name)`; RESTRICT em históricos |
| `product_option_groups` | `product_id FK`, `option_group_id FK`, `sort_order`, `min_override NULL`, `max_override NULL`; PK `(product_id,option_group_id)` | validar overrides e mesmo restaurante; remoção afeta só novas vendas |
| `product_options` | `id`, `option_group_id FK`, `name`, `price_delta_cents INTEGER`, `active`, `sort_order`; remoção de ingrediente por opção de delta zero ou negativo controlado, total final >=0 | `(option_group_id,active,sort_order)`; desativar |
| `product_station_routes` | `product_id FK`, `station_id FK`, `effective_at`, `active`; PK `(product_id,station_id)`; no MVP exatamente uma rota ativa por produto, referência principal `products.station_id` ou escolher apenas esta tabela, **não duplicar duas fontes de verdade** | se adotada, índice único parcial por `product_id WHERE active=1`; histórico em ticket; recomenda-se usar apenas `products.station_id` no MVP e introduzir tabela por migração quando houver múltiplas rotas |
| `dining_tables` | `id`, `restaurant_id`, `label`, `active`, `sort_order`, `version` | `UNIQUE(restaurant_id,label COLLATE NOCASE)`; desativar |
| `table_sessions` | `id`, `restaurant_id`, `table_id FK`, `state CHECK(OPEN/CLOSED)`, `opened_at`, `closed_at NULL`, `opened_by FK`, `closed_by FK NULL`, `version`; fechamento exige itens concluídos | `UNIQUE(table_id) WHERE state='OPEN'`; `(restaurant_id,opened_at)`; sem delete |
| `table_assignments` | `id`, `session_id FK`, `waiter_id FK users`, `assigned_at`, `ended_at NULL`, `assigned_by FK`, `reason NULL`; intervalos não sobrepostos | `UNIQUE(session_id) WHERE ended_at IS NULL`; `(waiter_id,ended_at)`; sem delete |
| `orders` | `id`, `restaurant_id`, `session_id FK`, `created_by FK`, `status CHECK(RECEIVED/PREPARING/READY/DELIVERED/CANCELLED)`, `total_cents CHECK>=0`, `created_at`, `version`; `status` cache agregado | `(session_id,created_at,id)`, `(restaurant_id,created_at,id)`; sem delete |
| `order_items` | `id`, `order_id FK`, `product_id FK`, `product_name_snapshot`, `group_name_snapshot`, `quantity CHECK(1..99)`, `unit_price_cents CHECK>=0`, `options_total_cents INTEGER`, `line_total_cents CHECK>=0`, `note TEXT <=500`, `station_id FK`, `status CHECK(...)`, `received_at`, `preparing_at NULL`, `ready_at NULL`, `delivered_at NULL`, `cancelled_at NULL`, `version` | `(order_id,status)`, `(station_id,status,received_at)`; sem delete |
| `order_item_options` | `id`, `item_id FK`, `option_id FK NULL`, `group_name_snapshot`, `option_name_snapshot`, `quantity CHECK>0`, `price_delta_cents INTEGER`, `total_delta_cents INTEGER` | `(item_id)`; snapshot permanece se opção desativada |
| `order_events` | `id`, `restaurant_id`, `order_id FK`, `item_id FK NULL`, `ticket_id FK NULL`, `event_type`, `old_state NULL`, `new_state NULL`, `actor_id FK NULL`, `occurred_at`, `metadata_json`, `command_id UNIQUE NULL`; trilha imutável | `(order_id,occurred_at,id)`, `(event_type,occurred_at)`; sem UPDATE/DELETE pela aplicação |
| `order_idempotency_keys` | `id`, `restaurant_id`, `actor_id FK`, `operation`, `key`, `request_hash`, `resource_id FK orders NULL`, `http_status`, `response_json`, `created_at`; reserva e resposta atômicas no commit | `UNIQUE(restaurant_id,actor_id,operation,key)`; reuso divergente 409; sem purga automática |
| `kitchen_tickets` | `id`, `order_id FK`, `station_id FK`, `state`, `created_at`, `started_at NULL`, `ready_at NULL`, `version`; estado derivado/cache dos itens | `UNIQUE(order_id,station_id)` MVP; `(station_id,state,created_at,id)`; sem delete |
| `kitchen_ticket_items` | `ticket_id FK`, `order_item_id FK`; PK `(ticket_id,order_item_id)` | `UNIQUE(order_item_id)` no MVP; conferir mesmo pedido e setor; sem delete |
| `print_jobs` | `id`, `restaurant_id`, `ticket_id FK NULL`, `printer_id FK`, `kind`, `status CHECK(PENDING/CLAIMED/SENT/FAILED/UNCERTAIN)`, `payload_snapshot_json`, `attempts`, `next_attempt_at`, `lease_until NULL`, `last_error NULL`, `sent_at NULL`, `original_job_id FK NULL`, `reprint_reason NULL`, `created_at`, `dedupe_key UNIQUE`; bytes/texto canônicos por job | `(status,next_attempt_at)`, `(printer_id,created_at)`; sem delete antes da retenção de pedidos |
| `notifications` | `id`, `recipient_id FK`, `order_id FK`, `item_id FK NULL`, `type`, `payload_json`, `created_at`, `read_at NULL`, `dedupe_key UNIQUE` | `(recipient_id,read_at,created_at)`; sem delete operacional automático |
| `outbox_events` | `id`, `restaurant_id`, `event_type`, `aggregate_type`, `aggregate_id`, `payload_json`, `status CHECK(PENDING/CLAIMED/PROCESSED/FAILED)`, `attempts`, `next_attempt_at`, `lease_owner NULL`, `lease_until NULL`, `processed_at NULL`, `last_error NULL`, `created_at`, `dedupe_key UNIQUE` | `(status,next_attempt_at,created_at)`; reter para diagnóstico e deduplicação |
| `audit_logs` | `id`, `restaurant_id`, `actor_id FK NULL`, `action`, `target_type`, `target_id`, `at`, `result`, `reason NULL`, `request_id`, `safe_diff_json`; sem senha/token | `(restaurant_id,at,id)`, `(target_type,target_id,at)`; append-only |
| `operational_targets` | `id`, `restaurant_id`, `station_id FK NULL`, `product_id FK NULL`, `target_seconds CHECK>0`, `effective_from`, `effective_to NULL`, `created_by FK`; intervalo sem sobreposição por escopo | `(station_id,product_id,effective_from)`; histórico imutável |

**Ajuste obrigatório de desenho:** se a implementação decidir manter `product_station_routes`, remover `products.station_id` como origem de rota ou usá-lo somente como projeção derivada comprovada; a escolha inicial recomendada é `products.station_id`. `print_jobs` podem ser criados na transação do pedido ou a partir da outbox, nunca por ambos sem `dedupe_key` determinística (`ticket_id:printer_id:kind:v1`). `notifications` seguem a mesma regra. `auth_sessions` e estado de entregas requerem migração inicial junto ao esquema proposto.

Constraints PostgreSQL exemplares:

```sql
CREATE UNIQUE INDEX ux_open_session_per_table
  ON table_sessions(table_id) WHERE state = 'OPEN';
CREATE UNIQUE INDEX ux_active_assignment
  ON table_assignments(session_id) WHERE ended_at IS NULL;
CREATE INDEX ix_kds_active
  ON kitchen_tickets(station_id, state, created_at, id);
```

Para `NULL` em unicidade de grupo raiz, usar dois índices parciais: `(restaurant_id,name)` onde `parent_id IS NULL` e `(restaurant_id,parent_id,name)` onde `parent_id IS NOT NULL`. Regras de mesmo restaurante podem ser reforçadas por FKs compostas `(restaurant_id,id)` com `UNIQUE(restaurant_id,id)` em cada pai. Índices de relatórios devem ser verificados com `EXPLAIN (ANALYZE, BUFFERS)` em base representativa; evitar índice para toda coluna. Migrações Alembic versionadas, pool limitado com `pool_pre_ping`, transações curtas e níveis de isolamento padrão do PostgreSQL devem ser validados com corrida de dois escritores e rollback. Não expor ou armazenar o banco em compartilhamento de rede.

## 7. Contratos HTTP v1

Base `/api/v1`; JSON UTF-8; IDs UUID/ULID opacos; `Content-Type: application/json`; datas ISO UTC. Cookie de sessão HttpOnly/Secure/SameSite, token CSRF em mutações de browser. Todas as rotas exigem autenticação salvo `/auth/login` e health mínimo. Permissões verificadas no backend por recurso e operação. `GET` paginados por `limit` (1..100, padrão 30) e cursor estável `(created_at,id)`; filtro de tempo `[from,to)` convertido da zona local para UTC no servidor. Respostas incluem `request_id`; listas `{data:[...], next_cursor:null}`. `If-Match` com `version` nos comandos concorrentes, 409/412 coerentes. Matriz resume contratos; schemas Pydantic específicos materializam estes campos.

| Método e rota | Permissão | Entrada, resposta e semântica |
|---|---|---|
| `POST /auth/login` | pública | `{username,password}` -> 200 `{user,permissions,csrf_token}` + cookie; 401 genérico, 429 tentativas; log sem segredo |
| `POST /auth/logout` | autenticado | CSRF -> 204, revoga sessão persistida; repetição 204 |
| `GET /auth/me` | autenticado | -> 200 identidade/permissões, 401 expirada |
| `GET/POST /users` | `users:manage` | filtros e paginação / `{username,display_name,password,role_ids}` -> 201; 409 nome duplicado |
| `PATCH /users/{id}` | `users:manage` | nome, `active`, papéis com versão; 200; não remover último administrador ativo; revogar sessões em desativação/credenciais |
| `POST /users/{id}/reset-password` | `users:manage` | senha nova gerada/definida por fluxo administrativo protegido; 204; revogação; auditar |
| `GET/POST /product-groups` | `products:read`/`products:create` | parent_id opcional, nome, ordem; 201/409; rejeitar ciclo |
| `PATCH /product-groups/{id}` | `products:update` | nome, parent_id, active, versão; 200 |
| `GET/POST /products` | `products:read`/`products:create` | filtros grupo/availability/texto; criação nome, grupo, `price_cents`, station_id, opções; 201/422 |
| `GET/PATCH /products/{id}` | `products:read`/`products:update` | snapshot atual/alterações com versão; 200/409/412; preço e status auditados |
| `POST /products/{id}/image` | `products:update` | imagem multipart com limite e validação; 200 path gerenciado; rejeitar MIME/extensão/conteúdo divergentes |
| `GET/POST /option-groups` e `PATCH /option-groups/{id}` | `products:read`/`products:update` | mínimos/máximos, opções e vínculos; 200/201/422; snapshots anteriores intactos |
| `GET/POST /tables` e `PATCH /tables/{id}` | `tables:view`/`tables:manage` | label/active/ordem; 201/200/409 duplicada; mesa com sessão aberta não desativável |
| `POST /tables/{id}/sessions` | `tables:open` | corpo `{}`; 201 `{session_id,state,version,assigned_to}`; uma ativa; colisão 409 com identificador atual se autorizado |
| `GET /table-sessions/{id}` | `tables:view` + escopo | estado, responsável, pedidos resumidos; 403 se não autorizado |
| `POST /table-sessions/{id}/claim` | `tables:assign` | `{expected_version}`; 200 atribuição, 409 posse/versão divergente |
| `POST /table-sessions/{id}/transfer` | `tables:transfer` | `{to_user_id,reason,expected_version}`; 200 novo responsável; auditar; 409 corrida |
| `POST /table-sessions/{id}/close` | `tables:close` | `{expected_version}` -> 200 CLOSED; 409 itens pendentes |
| `GET /orders` | `orders:view` + escopo | `session_id`, período, cursor; lista com totais de pedidos; sem pagamento |
| `POST /orders` | `orders:create` + escopo | chave obrigatória; payload abaixo -> 201; replay 201 mesma representação e ID; divergência 409 |
| `GET /orders/{id}` | `orders:view` + escopo | itens, opções snapshot, estados e horários; 404 ausente, 403 escopo negado |
| `POST /orders/{id}/items/{item_id}/cancel` | `orders:cancel` | `{reason,expected_version}` -> 200 estado; 403/409; gera evento e aviso |
| `POST /orders/{id}/items/{item_id}/deliver` | `orders:deliver` + responsável/gerente | `{expected_version}` -> 200 com `delivered_at`; 409 se não READY |
| `GET /kitchen/tickets` | `kitchen:view` + setor | filtros `station_id`, `state`, cursor; tickets ativos ordenados por entrada |
| `POST /kitchen/tickets/{id}/start` | `kitchen:update` + setor | `{expected_version,command_id}` -> 200; 409 transição inválida |
| `POST /kitchen/tickets/{id}/items/{item_id}/ready` | `kitchen:update` + setor | `{expected_version,command_id}` -> 200; atualiza item e agregado |
| `POST /kitchen/tickets/{id}/ready` | `kitchen:update` + setor | `{expected_version,command_id,confirmed:true}` -> 200; 422 sem confirmação |
| `GET/POST/PATCH /terminals` | `terminals:manage` (GET específico autorizado) | configuração e ativação, nunca confiar no `terminal_id` do corpo como autenticação |
| `GET/POST/PATCH /printers` | `printers:configure` | host/porta/opções validados; 200/201; restrição de IP/host LAN |
| `POST /printers/{id}/test` | `printers:configure` | `{kind:'connection'|'test_page'}` -> 202 job, consulta posterior; sem I/O durante request |
| `GET /print-jobs` | `printers:view` | filtros status/impressora/período e cursor; erros saneados |
| `POST /print-jobs/{id}/retry` | `printers:retry` | `{reason}` -> 202, idem se já PENDING; risco de duplicata exposto |
| `POST /print-jobs/{id}/reprint` | `printers:reprint` | `{reason}` -> 201 novo job ligado ao original |
| `GET /notifications` | usuário autenticado | apenas próprio destinatário; cursor e `unread_only` |
| `POST /notifications/{id}/read` | próprio destinatário | 204 idempotente |
| `GET /analytics/{overview,orders,tables,kitchen,waiters}` | `reports:view` | filtros período/mesa/sessão/setor/produto, paginação em linhas; métricas e denominadores |
| `GET /health/live` | LAN/local | 200 processo responsivo, sem detalhes internos |
| `GET /health/ready` | `system:diagnose` ou localhost | 200/503 com banco, outbox, disco e migração; nunca segredos |

Permissões adicionais à matriz: `products:read`, `tables:view/manage/open/close`, `orders:view/deliver`, `printers:view/retry/reprint`, `terminals:manage`, `system:diagnose`. Perfis iniciais são presets editáveis: administrador todas; gerente catálogo, mesas, cancelamento, impressão, relatórios; garçom pedidos/mesas atribuídas/entrega; cozinha somente tickets do setor. Regra de escopo soma à permissão: gerente pode consultar qualquer mesa; garçom apenas sua sessão ativa e pedidos criados por si após transferência conforme política de histórico, sem poder alterar sessão que deixou; cozinha apenas seu setor. Alteração de papéis e sessões revoga imediatamente cookies ou valida versão de credenciais/permissões por requisição.

### 7.1 Exemplo de pedido

```http
POST /api/v1/orders
Idempotency-Key: 019b804c-7c71-7d07-9cc7-e0cc83119140
Content-Type: application/json
```

```json
{"session_id":"ses_01","items":[{"product_id":"prd_42","quantity":2,"note":"Sem cebola","options":[{"option_id":"opt_bacon","quantity":1}]}]}
```

```json
{"id":"ord_01","session_id":"ses_01","status":"RECEIVED","total_cents":5800,"created_at":"2026-11-21T18:30:00Z","items":[{"id":"itm_01","product_name":"Hambúrguer","quantity":2,"unit_price_cents":2500,"options_total_cents":400,"line_total_cents":5800,"status":"RECEIVED"}],"ticket_ids":["tkt_01"],"version":1}
```

Definição: `options_total_cents` é **por unidade** (400), `line_total_cents = quantity * (unit_price_cents + options_total_cents)`; `order_item_options.total_delta_cents = option.quantity * price_delta_cents` por unidade. Validação rejeita item com total unitário negativo, opção sem vínculo, produto esgotado/oculto/inativo, sessão fechada e corpo desconhecido. Preço atualizado entre seleção e confirmação usa preço atual e resposta de confirmação atualizada; UI exibe mudança antes de enviar nova intenção quando possível.

### 7.2 Erro comum

```json
{"error":{"code":"CONFLICT_STATE","message":"O item já mudou de estado.","details":{"current_status":"READY","current_version":4}},"request_id":"req_01"}
```

400 formato/protocolo, 401 autenticação, 403 permissão/escopo, 404 recurso não existente (evitar vazamento quando indicado), 409 conflito de estado/idempotência, 412 versão `If-Match`, 413 upload, 422 validação, 429 limite de tentativas, 503 indisponibilidade temporária de banco após retentativa limitada. Nunca devolver stack trace, senha, hash, IP de impressora para papel sem permissão. `Retry-After` em 429/503 quando aplicável. `GET /orders` pode filtrar por chave de idempotência apenas para próprio autor e operação, sem expor chaves alheias.

## 8. Tempo real, outbox e notificações

`GET /api/v1/stream` via WebSocket autenticado pelo cookie de sessão, origem permitida e token CSRF/nonce de handshake de curta duração quando o navegador usar cookie; sem credencial em query string. Cada assinatura é autorizada: canal `waiter:{user_id}` somente próprio, `station:{station_id}` para cozinha atribuída/gerente, `management` para gerente. Desconectar ao expirar/revogar sessão; heartbeat/ping e limite de fila por cliente. Não transmitir snapshots sensíveis a canais gerais.

Envelope:

```json
{"event_id":"evt_01","type":"kitchen.ticket_completed","aggregate_id":"tkt_01","sequence":203,"occurred_at":"2026-11-21T18:40:00Z","payload":{"ticket_id":"tkt_01","order_id":"ord_01","table_label":"12","station_id":"hot"}}
```

Eventos previstos: `order.created`, `order.received`, `order.preparing`, `order.ready`, `order.delivered`, `order.cancelled`, `table.assigned`, `table.transferred`, `kitchen.ticket_created`, `kitchen.ticket_completed`, `printer.job_failed`. `sequence` é monotônica por stream persistido ou substituída por cursor de outbox ordenado com critério estável; não fabricar sequência em memória. Cliente deduplica `event_id`, ao conectar e reconectar faz GET de snapshot por escopo, e ao detectar lacuna faz GET novamente. Socket apenas sinaliza atualização, nunca confirma mutação pendente. Se emissão WS falhar, outbox continua rastreável; atualização recuperada no próximo GET. Reavaliar permissão no envio e revogar canais em alteração de papel/mesa.

Outbox gravada na mesma transação do estado que a gerou. Worker reivindica lote elegível em transação curta com lease (`status=PENDING` ou CLAIMED vencido; atualização condicional por versão/owner), libera banco, executa efeito, marca PROCESSED ou agenda retry exponencial com jitter e máximo configurável. Após limite, FAILED visível ao operador com opção de retry. Antes de reenviar, consumidores consultam dedupe key; impressão física não oferece exatamente uma vez. Workers não devem manter locks durante socket/impressora. Reinicialização retoma leases vencidas. Processamento de notificação: um `dedupe_key` por `(item_id,ready_at,recipient_id)`; se houve transferência antes de READY, destinatário é lido **na transação de READY**. Se não houver responsável, persistir aviso de exceção para gerente. Transferência não redireciona notificações antigas. Envio por WS é efêmero; `notifications` persiste o aviso até leitura.

Jobs de impressão são gerados uma vez por ticket e rota ativa em `station_printers` (setor -> impressora), com snapshot de texto na criação; `terminal_printers` serve impressões manuais. `print_jobs` retém estado PENDING, CLAIMED, SENT (bytes enviados sem comprovação física), FAILED (falha conhecida), UNCERTAIN (timeout depois de envio potencial). Reenvio de UNCERTAIN exige operador ciente do risco; reimpressão cria job distinto rotulado. `python-escpos` é adaptador com interface `send(job)->SendResult`, timeout, limite de bytes e encoding configurado; drivers de teste simulam falha antes/depois do envio. Formato inclui restaurante, mesa, pedido, setor, horário local com zona, itens, quantidades, opções, observações e marcador REIMPRESSÃO. Teste de conexão e página de teste entram na mesma fila, sem travar a API.

## 9. Concorrência e falhas

| Cenário | Proteção de banco/aplicação | Resultado externo |
|---|---|---|
| Abertura simultânea | índice único parcial `table_id WHERE OPEN`, transação curta | um 201, outro 409 e referência autorizada |
| Dois garçons assumem | índice único de assignment ativo, versão da sessão, update condicional | um vencedor, outro 409 com responsável atualizado |
| Envio repetido | chave única + hash e resposta na mesma transação; retentativa da intenção original | mesmo pedido sem efeitos lógicos adicionais |
| Produto esgota no envio | leitura após início da transação de escrita; versão/disponibilidade verificada no commit | 409 `PRODUCT_UNAVAILABLE`, rascunho preservado |
| Dois cozinheiros concluem | `UPDATE ... WHERE version=? AND status IN (...)`, `command_id` único | um 200, outro replay ou 409, sem segundo aviso |
| Transferência junto ao READY | transação PostgreSQL curta; destinatário resolvido dentro da transação READY | aviso vai a quem era responsável no ponto de serialização |
| Worker reinicia no envio | lease e dedupe; estado UNCERTAIN para impressão ambígua | pedido permanece; revisão humana antes de reenvio arriscado |
| Cancelamento e KDS | update condicional e evento persistido; KDS recarrega snapshot | item cancelado não pode depois virar READY |
| Banco ocupado | busy timeout limitado, transações curtas e backoff controlado para comandos seguros | 503/Retry-After; UI nunca mostra confirmação prematura |
| Wi-Fi cai após commit | mesma chave e payload no retry; GET por ID/chave se resposta incerta | resposta original ou estado persistido |

PostgreSQL admite concorrência de leitores e escritores; testar contenção, bloqueios e p95 no hardware alvo. Usar atualização condicional por versão e, quando necessário, `SELECT FOR UPDATE` pontual, sem manter I/O externo sob lock. Não compartilhar sessão SQLAlchemy entre tarefas; uma sessão por UoW/request. Requisições administrativas de imagens e relatórios devem manter transações curtas.

## 10. Segurança detalhada

- **Identidade:** Argon2id com parâmetros medidos no servidor; hash com sal por senha. Senha administrativa inicial via comando local interativo único, sem senha padrão; exigir troca no primeiro acesso se provisória. Sessão opaca aleatória >=256 bits, somente hash no banco; duração recomendada 8 h de inatividade e máximo absoluto 24 h, ajustáveis, logout/revogação e rotação em login. Rate limit por conta e origem com armazenamento persistente ou mecanismo local resistente a reinício, atraso progressivo e alerta sem enumeração de usuário.
- **Autorização:** default deny para endpoint, WS, chamada NiceGUI e job administrativo. RBAC + escopo de sessão/setor. Testar IDOR com IDs de outra mesa, setor ou usuário. Separar `users:manage` de criação de sessão e de alteração do próprio privilégio; proibir remoção do último administrador ativo.
- **Transporte:** HTTPS com certificado confiável para nome/IP SAN; proxy reverso local com TLS ou terminação equivalente, bind restrito à LAN, firewall só portas necessárias. Cookies `Secure`, `HttpOnly`, `SameSite=Lax`/`Strict` conforme navegação, CSRF por token vinculado à sessão em métodos mutantes, checagem Origin em HTTP/WS, lista explícita de Host e sem CORS aberto. Headers CSP adaptados aos recursos NiceGUI testados, `X-Content-Type-Options: nosniff`, política de frame e referrer. Redirecionar HTTP apenas no provisionamento controlado; produção somente HTTPS.
- **Entrada:** schemas `extra='forbid'` para comandos; tamanho máximo de corpo/nota/imagem; normalização Unicode e escaping no render NiceGUI/HTML e na impressão, sem HTML cru de usuário. Upload de imagem por extensão/MIME e assinatura, decodificar/reencodar com limites de pixel e tamanho, gerar nome aleatório, armazenar fora da raiz executável; impedir path traversal e imagem poliglota. SQL parametrizado, jamais interpolar filtros em SQL. Endereço de impressora configurável somente por administrador, validar subnet/allowlist para evitar SSRF e conexões arbitrárias.
- **Segredos e host:** variáveis de ambiente/arquivo de configuração protegido por ACL; não registrar cookie, hash, senha ou payload integral de autenticação. Serviço roda com conta restrita; banco/backups com ACL, acesso administrativo auditado, atualizações verificadas e dependências auditadas. Dispositivo perdido: revogar sessão/terminal; terminal é inventário e política adicional, nome enviado pelo browser nunca prova identidade.
- **Auditoria:** eventos append-only para login relevante, credenciais/papéis, preço, disponibilidade, cancelamento, transferência, reimpressão, certificados e configuração. `safe_diff_json` com campos permitidos, `request_id` e resultado; se auditoria obrigatória falhar, a mutação crítica falha junto à transação. Proteger log contra edição por papéis operacionais. Revisar retenção contratual e privacidade antes do piloto.

## 11. Analytics: definições reproduzíveis

Todos os intervalos são calculados com timestamps UTC; filtros de “dia” interpretam meia-noite a meia-noite seguinte na zona IANA do restaurante, convertidos a `[from_utc,to_utc)`; horário de verão deve ser tratado por biblioteca de zona. Unidade segundos, arredondamento somente na apresentação. Excluir pares de horário faltante/invertido e apresentar contador excluído. Agrupar item por `product_id` e snapshots de nome histórico; setor do ticket no momento do pedido. Quantidade é unidade vendida, mas uma linha de item de quantidade 2 conta como **uma observação temporal** de preparo quando pronta em conjunto; granularidade por unidade exige desdobrar itens em futura migração.

| Métrica | Fórmula, população e rótulo |
|---|---|
| Espera para início | `preparing_at - received_at` de itens iniciados, segundos |
| Preparo | `ready_at - preparing_at` de itens com ambos; se RECEIVED -> READY direto, manter `preparing_at=received_at` com marca `auto_started=true` no evento para não perder dado; contar separadamente |
| Ciclo de cozinha | `ready_at - received_at` de itens prontos |
| Retirada | `delivered_at - ready_at` de itens entregues |
| Atendimento até entrega | `delivered_at - received_at` de itens entregues; `received_at` é confirmação persistida, não toque inicial |
| Percentis | p50/p90/p95 por interpolação linear inclusiva documentada (ou `statistics.quantiles` configurada consistentemente); retornar `null` se N=0 e mostrar N |
| Dentro do prazo | itens prontos cujo ciclo de cozinha <= alvo vigente no instante de recebimento / itens prontos com alvo configurado |
| Cancelamento | itens cancelados / itens confirmados no período de `received_at`; também apresentar pedidos integralmente cancelados / pedidos confirmados |
| Produtividade garçom | pedidos criados por ator, sessões assumidas distintas, entregas confirmadas por ator, tempos com N; transferências expostas, sem pontuação punitiva automática |
| Valor registrado | soma `line_total_cents` de itens não cancelados, filtrados por criação do pedido; “valor de pedidos registrados”, jamais faturamento recebido |

Relatórios: `overview`, `orders`, `tables` (mesa + sessão para evitar mistura), `kitchen` por setor/produto/categoria, `waiters` com contexto de carga e transferências. `GET` retorna `sample_size`, `excluded_count`, fuso, período e versão da definição de métrica. Atraso de ticket considera alvo histórico por item, não compara produtos distintos com um único SLA. Índices em horários, `session_id`, `station_id/status`; paginação de linhas antes de renderizar; consultas pesadas em leitura curta, com cache derivado invalidável se medido necessário.

## 12. Backup, recuperação e operação

Backup consistente via `pg_dump` em formato customizado para arquivo temporário no mesmo volume de destino, incluir imagens e configuração **sem** exportar segredos em claro para mídia insegura; manifesto com hash SHA-256, versão da aplicação/migração, zona, timestamp e lista de arquivos. Verificar hash e restaurar periodicamente com `pg_restore` em banco isolado, compactar/encriptar se mídia removível, trocar arquivo temporário atomicamente e copiar a mídia separada. Agendar diário fora do pico; retenção proposta seção 4. Testar restauração mensal em ambiente isolado: preservar dados atuais, conferir hash, restaurar banco/imagens/config, aplicar somente migração compatível, iniciar e conferir pedido recente. Procedimento de falha de disco: substituir disco/host, instalar versão compatível, restaurar último backup validado, recuperar configuração TLS, resolver IP/nome, testar login, pedido simulado e impressora; comunicar janela de perda desde o último backup. RPO alvo inicial <=24 h e RTO alvo <=4 h **sujeitos a medição**, não garantia. Nobreak para servidor e rede reduz desligamentos abruptos; não cria alta disponibilidade.

Implantação Linux recomendada: usuário dedicado, diretório `/var/lib/restaurant-pdv` e logs/config protegidos, serviço systemd com restart e limites, proxy TLS local, firewall LAN, reserva DHCP/DNS local, sincronização de relógio local/RTC confiável sem internet. Windows possível por serviço supervisionado com ACL e tarefa de backup; validar NiceGUI, drivers ESC/POS, path e atualização. Bootstrap gera chave de sessão/config segura e primeiro admin por console; cadastra setores, mesas, produtos e impressoras; imprime teste. Migração antes de versão nova: bloquear escritas, backup validado, executar Alembic em janela, health e smoke tests; rollback por pacote anterior + backup antes de migração incompatível. Nunca rodar downgrade destrutivo no banco ativo. Atualização preserva dados fora do diretório do código. Desinstalação não remove dados sem exportação/ação separada.

Observabilidade local: logs estruturados JSON (`timestamp,level,request_id,actor_id pseudonimizado,action,resource_id,result,duration_ms`), rotação/retention, sem payload sensível; métricas de latência p50/p95, conexões e locks PostgreSQL, espaço em disco, idade/quantidade FAILED/CLAIMED da outbox, jobs de impressão por estado, conexões WS, lag de eventos e backups verificados. `/health/live` só indica processo; `/health/ready` autorizado verifica DB leitura curta, esquema, espaço mínimo, worker e fila, devolve 503 se não apto. Alertas visíveis no painel administrativo local e exportação de diagnóstico saneado.

## 13. Testes e critérios de saída

Unitários: preço em centavos incluindo opções negativas e quantidade, grupos min/max, disponibilidade, estados e agregação, permissão+escopo, métrica com tempos faltantes/transferências. Integração em **PostgreSQL real isolado**: índices parciais, constraints, Alembic upgrade de base vazia e versão anterior, rollback e concorrência entre conexões, idempotência com duas requisições, outbox/restart/lease, notificação no ponto de transferência, impressão simulada. API HTTPX: autenticação, CSRF, 401/403/409/412/422, limite payload, acesso cruzado, sessão expirada. Playwright: garçom em 360 px, KDS com tickets em múltiplas colunas/rolagem, dupla ação com confirmação e botão acessível, perda/reconexão de rede sem “sucesso” falso. Falha: impressora offline e timeout incerto, Wi-Fi após commit, processo encerrado entre commit e worker, lock de banco, disco quase cheio, token revogado, evento duplicado.

Gate geral de toda fase: migration aplicada em base vazia e atualizada, lint/tipagem/testes relevantes verdes, revisão de autorização e limites de entrada, logs e mensagens de erro sem segredo, manual de operação atualizado, cenário feliz e pelo menos uma falha relevante reproduzidos, critérios da fase demonstrados. Sem testes que apenas espelhem implementação; demonstrar invariantes por cenários concorrentes e negativos.

## 14. Roadmap com entregas verificáveis

| Fase | Dependência, entrega e critério específico |
|---|---|
| 1 Fundação | Repositório, config, DB/migração PostgreSQL, UoW, sessão, RBAC, CSRF, logs, health. Login/expiração/revogação e integridade referencial testados sem internet. |
| 2 Administração | Usuários, catálogo/opções, disponibilidade, mesas, terminais, setores/impressoras. Permissões negativas, preço e desativação preservando histórico. |
| 3 PDV | Sessão, posse/transferência, pedido, snapshots, idempotência, consulta e UI móvel. Corrida de abertura/envio produz uma operação persistida. |
| 4 KDS | Tickets por setor, transições por item, WS, reconexão, entrega/notificações. Reinício recupera tickets; conclusão separada de entrega. |
| 5 Impressão | Rotas, jobs, ESC/POS testável, retry/reprint, painel. Impressora offline não afeta commit; timeout incerto indicado. |
| 6 Analytics | Relatórios, percentis, filtros e rótulos financeiros corretos. Dataset conhecido confirma N, denominadores e fuso. |
| 7 Piloto | Backup/restauração, hardening, teste de carga/falha, empacotamento Linux e Windows viável, impressoras reais. Aceite de operação com WAN desligada, restauração e observabilidade medidas. |

Cada fase produz PRs/unidades pequenas: migração+entidade+constraint; serviço+teste de invariante; API+autorização+teste; UI+fluxo; operação+falha simulada. Não declarar fase concluída apenas por telas visíveis.

## 15. Riscos, decisões e dúvidas do piloto

| Risco | Mitigação e evidência necessária |
|---|---|
| Um servidor ou roteador falha | Nobreak, backup externo, procedimento de restauração e teste de falha |
| Contenção PostgreSQL sob escrita | Transações curtas, índices, pool limitado e medição RNF-007; ajustar somente com evidência |
| Impressora não confirma papel | Estados SENT/UNCERTAIN, painel de revisão e reimpressão auditada |
| Certificado local causa atrito móvel | Provisionamento gerenciado e teste Android/iOS, rotação antes da expiração |
| NiceGUI/UI perde estado ao reiniciar | Reconstruir tudo do backend e não escalar workers sem teste específico |
| Tempo de preparo distorcido | Definições por item, marcação de início automático e N explícito |
| Disco cresce | Monitoramento, backups, leitura curta e retenção controlada |
| Funcionário compartilha credencial | Sessões individuais, revogação e auditoria, treinamento no piloto |

ADRs vigentes: ADR-001 monólito local; ADR-003 centavos inteiros/snapshot; ADR-004 outbox ao menos uma vez; ADR-005 TLS local e sessão em cookie; ADR-006 ticket por setor e estado por item; ADR-007 implantação supervisionada; ADR-008 PostgreSQL e preparação fiscal. Reavaliar no piloto: performance real, modelos de impressora, política de retenção, certificados em dispositivos próprios, alvo de preparo e necessidade de múltiplas rotas por produto. Mudanças requerem evidência e revisão dos contratos relacionados.

## 16. Instruções para o Codex

Antes de mudar código, ler esta especificação e identificar RF/RNF, entidades, transições, endpoint e gate impactados. Respeitar exclusões, direção modular, autorização no backend, migrações e dinheiro inteiro. Não confiar em preço/estado/ator fornecido pela UI; não ignorar exceções nem fazer rede/impressão dentro de transação; preservar compatibilidade da API v1 ou versionar mudança. Para cada fatia: registrar decisão relevante, implementar constraint e caso de uso, testar fluxo feliz/negativo/corrida quando aplicável, atualizar contrato e operação, validar critérios antes de concluir. Em conflito entre requisito e implementação, corrigir a implementação ou propor ADR com justificativa antes de alterar o comportamento. Testar no hardware piloto antes de afirmar desempenho, compatibilidade de impressora ou disponibilidade.

## 17. Emenda de arquitetura — 30/11/2026

Esta revisão substitui as referências operacionais a SQLite/WAL por PostgreSQL
local, conforme `docs/ADR-008-postgresql-and-fiscal-readiness.md`. Referências
históricas a `PRAGMA`, `BEGIN IMMEDIATE`, checkpoint WAL e `SQLITE_BUSY` devem
ser interpretadas como requisitos legados, não como critério de aceite atual.
O novo critério é: migração Alembic compatível, pool limitado, integridade
referencial, bloqueio/isolamento PostgreSQL quando necessário e backup
`pg_dump` restaurado em banco isolado.

NFC-e modelo 65 foi acrescentada como preparação de integração, sem alterar a
proibição de transmitir documentos sem credenciamento, certificado, CSC, dados
tributários, módulo de pagamentos e homologação oficial. Consulte
`docs/FISCAL_NFCE_CE.md` antes de qualquer ativação.

### Glossário

**PDV:** ponto de venda operacional; **KDS:** display de comandas da cozinha; **sessão de mesa:** atendimento específico de uma mesa; **ticket:** subconjunto de itens encaminhado a um setor; **snapshot:** dados congelados no momento do pedido; **idempotência:** repetição segura da mesma intenção; **outbox:** efeitos pendentes gravados com a operação principal; **lease:** reserva temporária de trabalho por worker; **WAL:** diário de escrita SQLite; **RPO/RTO:** perda máxima de dados/tempo de recuperação medidos.
