# PDV local para restaurantes

Aplicação local e offline-first para operação de salão e cozinha. O sistema usa Python, FastAPI, NiceGUI, SQLAlchemy 2, Alembic e SQLite em WAL. A especificação de referência está em [PDV_PROJECT_SPEC.md](../PDV_PROJECT_SPEC.md).

## Arquitetura

```text
Navegador (NiceGUI + JavaScript) ──► FastAPI /api/v1
                                         │
                              aplicação e regras de domínio
                                         │
                              SQLite local (WAL, FK, FULL)
                                         │
                         outbox / notificações / jobs de impressão
                                         │
                                ESC/POS TCP/IP opcional
```

O front-end não acessa o ORM: ele usa apenas os contratos HTTP. Regras de preço, permissões, escopo de mesa/setor, estados e concorrência são aplicadas no servidor.

## Funcionalidades implementadas

- Sessão opaca em cookie HttpOnly, CSRF, revogação persistida e RBAC por papéis editáveis.
- Administração de usuários, papéis, mesas, grupos, opções, produtos, setores e impressoras.
- Uma sessão aberta por mesa e uma atribuição ativa por sessão, protegidas por índices parciais SQLite.
- Pedido com cálculo de preço no servidor, snapshots históricos, opções, valores em centavos e `Idempotency-Key` persistida.
- Tickets por setor, início/conclusão de item, entrega separada, cancelamento com regras de estado e notificações persistidas.
- Outbox transacional e WebSocket que apenas sinaliza reconciliação; o estado confirmado vem sempre de HTTP.
- Jobs de impressão com lease, retry, estados `SENT`, `FAILED` e `UNCERTAIN`; reimpressão cria um novo job auditável.
- Relatório operacional de pedidos registrados, cancelamentos e percentis de ciclo de cozinha. Valores não representam pagamento ou faturamento.
- Backup SQLite consistente via API de backup, manifesto SHA-256, `integrity_check` e `foreign_key_check`.
- Interface responsiva para login, mesas/pedidos, KDS, avisos, catálogo, usuários/mesas e relatório.

Itens deliberadamente fora do escopo não foram criados: pagamento, caixa, integração fiscal, delivery, autoatendimento, QR Code e estoque avançado.

## Instalação e execução

Pré-requisito: Python 3.14 e `uv`.

```powershell
cd D:\dev\pdv
uv sync
uv run pdv-bootstrap --restaurant "Meu Restaurante" --admin-username admin
uv run pdv
```

O bootstrap solicita a senha do administrador de modo interativo; não existe senha padrão. A aplicação inicia em `http://127.0.0.1:8080`. Em produção, publique somente atrás de TLS local e defina `PDV_SECURE_COOKIES=true`.

Configurações aceitas por variáveis de ambiente:

| Variável | Padrão | Uso |
| --- | --- | --- |
| `PDV_DATABASE_URL` | `sqlite:///./data/pdv.db` | Banco SQLite persistente. |
| `PDV_DATA_DIR` | `./data` | Diretório de dados e backups locais. |
| `PDV_SECURE_COOKIES` | `false` | Deve ser `true` em HTTPS. |
| `PDV_ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Origens permitidas para requisições mutáveis e WebSocket. Inclua esquema, host e porta da URL de operação. |
| `PDV_SESSION_IDLE_HOURS` | `8` | Limite configurável de inatividade. |
| `PDV_SESSION_ABSOLUTE_HOURS` | `24` | Expiração máxima da sessão. |

O projeto não carrega arquivos `.env`; segredos e parâmetros de produção devem ser fornecidos pelo serviço/sistema operacional com ACL adequada.

## Operação

1. Provisione o administrador com `pdv-bootstrap`.
2. No painel de administração, cadastre mesas e usuários.
3. No catálogo, crie grupo e produtos. O setor `EXPEDICAO` é provisionado para o fluxo inicial.
4. O garçom abre uma mesa, cria pedidos e só considera o pedido concluído após a resposta da API.
5. A cozinha inicia e conclui itens no KDS. O garçom recebe aviso persistido e confirma a entrega.
6. Para impressão, cadastre impressora TCP privada/local e associe-a ao setor por `POST /api/v1/stations/{station_id}/printer-routes`.

O worker integrado reivindica jobs por lease. Falha conhecida é retentada até três vezes; timeout depois de possível envio fica em `UNCERTAIN` e requer reimpressão explícita, pois não é possível provar se o papel foi emitido.

## API principal

- `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
- `GET/POST /api/v1/users`, `GET/POST /api/v1/roles`
- `GET/POST /api/v1/product-groups`, `GET/POST /api/v1/option-groups`, `GET/POST/PATCH /api/v1/products`
- `GET/POST /api/v1/tables`, `POST /api/v1/tables/{id}/sessions`, `POST /api/v1/table-sessions/{id}/transfer`
- `GET/POST /api/v1/orders`, `POST /api/v1/orders/{id}/items/{item_id}/cancel|deliver`
- `GET /api/v1/kitchen/tickets`, `POST /api/v1/kitchen/tickets/{id}/start`, `POST /api/v1/kitchen/tickets/{id}/items/{item_id}/ready`
- `GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/read`
- `GET /api/v1/analytics/overview`, `GET /api/v1/health/live`, `GET /api/v1/health/ready`

Chamadas mutáveis autenticadas exigem `X-CSRF-Token`; criação de pedido exige `Idempotency-Key`. Os erros usam o envelope `error.code`, `error.message`, `error.details` e `request_id`.

## Banco e migrações

As migrações versionadas estão em `migrations/versions/`; a inicialização executa `alembic upgrade head`. Para uma instalação controlada, rode a migração antes do deploy. O banco habilita por conexão:

- `foreign_keys=ON`
- `journal_mode=WAL`
- `busy_timeout=5000`
- `synchronous=FULL`

SQLite permite um escritor por vez. As operações mutáveis usam transação curta `BEGIN IMMEDIATE`; não há I/O de impressão ou rede dentro da transação.

## Backup e restauração

```powershell
uv run pdv-backup D:\backups\pdv
```

O comando cria cópia consistente e manifesto com hash. Para restaurar, pare o serviço, preserve a base atual, valide hash e `PRAGMA integrity_check` em ambiente isolado, restaure a cópia e execute smoke test de login, pedido e impressão. Não execute downgrade destrutivo no banco ativo.

## Verificações executadas

```powershell
uv run ruff check src tests migrations
uv run mypy src\pdv
uv run pytest -q --basetemp D:\dev\pdv\.test-tmp
uv run python -m compileall -q src migrations
```

Os testes cobrem login, CSRF, criação de catálogo/mesa, exclusividade de sessão, pedido idempotente, preço calculado no servidor, transições KDS e entrega. A migração foi aplicada a SQLite real e passou em `PRAGMA integrity_check`.

Não foi possível concluir inspeção visual automatizada em navegador porque o host de browser do ambiente de validação estava indisponível. Valide manualmente em viewport de 360 px e tablet antes do piloto, além de impressora física, TLS local, backup/restauração e carga no hardware alvo.
