# Plano de migração para PostgreSQL

## Decisão

Substituir SQLite/WAL por PostgreSQL na implantação de produção em LAN antes do
piloto. A mudança preserva o monólito FastAPI e o contrato HTTP; somente a
persistência, o backup e a operação do banco mudam.

Esta decisão substitui o ADR-002 da especificação após atualização do
`PDV_PROJECT_SPEC.md`. Ela é justificada pela necessidade de vários terminais,
concorrência de escrita, fila de impressão e recuperação operacional. SQLite
continua permitido somente para desenvolvimento local e testes rápidos.

## Arquitetura alvo

```text
Navegadores na LAN
        |
        v
  pdv-app (porta 8080 publicada na LAN)
        |
        v
  PostgreSQL (rede Docker privada; porta não publicada)
        |
        +-- volume postgres-data

Backups: pg_dump + imagens + manifesto SHA-256 em volume de backup separado
```

O Compose terá um serviço `pdv-app` e um serviço `postgres`. O banco não será
exposto à LAN; apenas o serviço da aplicação usará a rede interna do Compose.
Dados, imagens e backups ficam em volumes persistentes fora da imagem. A
aplicação rodará com usuário sem privilégios de superusuário; migrações usam
credencial própria, restrita ao esquema do PDV.

## Alterações de código necessárias

1. Adicionar o driver PostgreSQL compatível com o runtime e tornar
   `PDV_DATABASE_URL` obrigatório em produção, no formato
   `postgresql+psycopg://...`. Credenciais serão fornecidas por segredo do
   ambiente, nunca versionadas.
2. Manter IDs textuais, dinheiro em centavos e `DateTime(timezone=True)` para
   não alterar contratos nem dados históricos. Campos JSON usarão `JSONB` no
   PostgreSQL por variante SQLAlchemy.
3. Alterar índices parciais de `sqlite_where` para conter também
   `postgresql_where`: grupo raiz/subgrupo, sessão aberta por mesa e atribuição
   ativa. Esses índices continuam sendo a última barreira para corridas.
4. Substituir `BEGIN IMMEDIATE` por uma unidade de trabalho dependente do
   dialeto. No PostgreSQL, comandos concorrentes usarão transações curtas,
   restrições únicas, versão esperada e `SELECT ... FOR UPDATE SKIP LOCKED`
   para reivindicar outbox e jobs de impressão.
5. Tratar `IntegrityError`, deadlock e falha de serialização no limite do caso
   de uso. Retentativa só será feita para comandos idempotentes; comandos sem
   chave idempotente devolvem conflito controlado.
6. Substituir backup SQLite (`sqlite3.Connection.backup`, `PRAGMA
   integrity_check`) por `pg_dump` em formato customizado, manifesto SHA-256 e
   teste de restauração com `pg_restore` em banco isolado. A UI deixará de
   mencionar SQLite.
7. Criar testes de integração contra PostgreSQL descartável e manter a matriz
   SQLite apenas enquanto esse modo de desenvolvimento existir.

## Estratégia de migração de dados

Não haverá sincronização bidirecional entre SQLite e PostgreSQL. A troca será
realizada em janela de manutenção, com escrita bloqueada.

1. Executar backup SQLite verificado e registrar versão Alembic de origem.
2. Ensaiar a conversão em cópia do banco: criar PostgreSQL vazio, aplicar
   Alembic até `head` e executar um utilitário de cópia ordenada por dependência
   de chave estrangeira.
3. Preservar todos os IDs, timestamps, snapshots, eventos, chaves de
   idempotência, auditoria e jobs. Não gerar novos IDs durante a cópia.
4. Comparar contagem e hash lógico por tabela, totais de pedidos não cancelados,
   quantidade de checks abertos, eventos, jobs pendentes e usuários ativos.
5. Restaurar o dump do ensaio em banco isolado e executar smoke tests: login,
   abertura de check, pedido idempotente, KDS, entrega, cancelamento,
   impressão simulada, histórico e backup.
6. Na janela real, parar o PDV, executar backup final, repetir a cópia,
   reexecutar as verificações e iniciar a aplicação apontando exclusivamente ao
   PostgreSQL.

O rollback é possível antes de qualquer escrita pós-corte: parar a aplicação e
voltar a configuração para o SQLite preservado. Após escrita no PostgreSQL, o
rollback requer restauração explícita ou nova migração; não se deve copiar dados
de volta automaticamente.

## Critérios de aceite

- `alembic upgrade head` funciona em PostgreSQL vazio e em banco com a versão
  anterior suportada.
- A cópia preserva 100% das chaves, relações e contagens verificadas.
- Dois pedidos simultâneos com a mesma chave produzem um único pedido.
- Duas aberturas da mesma mesa produzem uma sessão aberta e um conflito
  controlado.
- Dois workers não processam o mesmo evento ou job reclamado.
- Backup e restauração em banco isolado passam nos smoke tests.
- Teste de carga da especificação (20 terminais; 10 pedidos/minuto por 30
  minutos) mede p95 de confirmação abaixo de 1,5 s na LAN, sem impressão
  síncrona.

## Riscos e controles

| Risco | Controle |
| --- | --- |
| Divergência no corte | Janela sem escrita, backup final e validação por contagem/hash lógico. |
| Migração histórica acoplada ao SQLite | Testar cadeia Alembic completa em PostgreSQL e corrigir DDL dependente de dialeto antes do corte. |
| Credencial exposta | Segredo fora do repositório, ACL de arquivo e usuário de banco com menor privilégio. |
| Banco indisponível | Health/readiness, backup restaurável, volume persistente e procedimento de recuperação documentado. |
| Duplicação de impressão | Locks/leases no banco, dedupe key e estado `UNCERTAIN` preservados. |
