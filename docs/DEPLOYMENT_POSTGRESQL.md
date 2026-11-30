# Implantação local com PostgreSQL

1. Gere uma senha forte fora do repositório e defina `PDV_POSTGRES_PASSWORD`
   apenas no ambiente do servidor. Defina também `PDV_PUBLIC_HOST` para o nome
   local estável, por exemplo `pdv.local`.
2. Inicie a infraestrutura com `docker compose up -d --build`.
3. Faça o bootstrap inicial apenas em instalação vazia. Em operação, realize
   primeiro um backup PostgreSQL verificado; o comando de migração SQLite é
   legado e não integra a arquitetura de produção.
4. Instale a raiz da CA interna do Caddy nos dispositivos e acesse o PDV por
   `https://PDV_PUBLIC_HOST`; não abra HTTP direto aos terminais.
5. Confirme login, pedido, KDS, impressão simulada e relatório antes de abrir o
   acesso aos terminais.

O PostgreSQL não publica a porta 5432 na LAN. Somente Caddy publica 80/443; a
aplicação é interna e usa cookies `Secure`. A lista de dispositivos é aplicada
ao IP original apenas quando a requisição chega do proxy local confiável.

Backups PostgreSQL são arquivos `pg_dump` customizados, acompanhados de
manifesto SHA-256, imagens e configuração não sigilosa. A validação automática
confirma a estrutura do arquivo; restaure com `pdv-restore MANIFESTO --confirm
--isolated` em banco apontado por `PDV_RESTORE_DATABASE_URL` antes de qualquer
recuperação de produção.
