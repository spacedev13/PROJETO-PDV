# ADR-008 — PostgreSQL local e preparação NFC-e

**Data:** 30/11/2026  
**Estado:** aceito

## Contexto

O PDV passou da fase inicial em SQLite/WAL e precisa operar com concorrência de
terminais, restauração verificável e evolução segura do esquema. O cliente
também solicitou preparação para NFC-e modelo 65 no Ceará, sem autorização de
transmissão nesta etapa.

## Decisão

- PostgreSQL é o banco operacional único, executado no servidor local e nunca
  publicado na LAN.
- A aplicação e o banco são implantados por Docker Compose; Caddy entrega HTTPS
  local e encaminha apenas tráfego HTTP interno para a aplicação.
- Backups PostgreSQL usam `pg_dump` customizado, hash SHA-256, imagens do
  catálogo e um snapshot de configuração não sigilosa. A restauração ocorre
  inicialmente em banco isolado via `PDV_RESTORE_DATABASE_URL`.
- NFC-e é um módulo explicitamente desativado: mantém dados não sigilosos do
  emitente, classificação fiscal por produto e rascunhos auditáveis. Certificado
  A1, senha, CSC/ID CSC e CSRT ficam fora do banco, em segredo protegido.
- Nenhuma NFC-e é assinada, autorizada, cancelada ou transmitida até homologação
  fiscal, credenciais válidas e ativação formal por instalação.

## Consequências

Há maior custo operacional que SQLite, compensado por bloqueio concorrente,
backup/restauração PostgreSQL e capacidade de evolução. A emissão fiscal exige
validação de contador, credenciamento estadual, certificado e testes oficiais;
o rascunho não tem valor fiscal e não substitui a NFC-e autorizada.
