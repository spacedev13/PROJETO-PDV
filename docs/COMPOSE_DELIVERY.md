# Primeira implantação Docker Compose

Esta é a topologia oficial para uma instalação comercial local: `Caddy` é a
única porta exposta na LAN, `pdv` contém a aplicação e `postgres` permanece em
uma rede interna sem porta publicada. No Windows, os dados persistem em
`D:\\ClickPDV\\data`: banco PostgreSQL, imagens, backups e a autoridade
certificadora local do Caddy.

## Endereço da LAN

O endereço padrão é **`https://clickpdv.local`**. Configure o DNS local do
roteador ou do servidor para apontar `clickpdv.local` ao IP reservado da
máquina que hospeda o ClickPDV.

Não use `http://clickpdv.local` como endereço operacional: ele redireciona para
HTTPS porque as sessões usam cookies `Secure`. Não é possível usar
`clickpdv.com.br` sem controlar o DNS desse domínio e possuir um certificado
TLS correspondente. Para um domínio real controlado, altere
`PDV_PUBLIC_HOST` e substitua a estratégia de certificado local por um
certificado válido para esse domínio.

## Instalação

1. Instale Docker Engine com o plugin Docker Compose. Em Windows, use Docker
   Desktop configurado para Linux containers; em produção, prefira um servidor
   Linux LTS dedicado.
2. Reserve o IP LAN do servidor no DHCP e crie o registro DNS
   `clickpdv.local`.
3. Copie `compose.runtime.env.example` para um diretório protegido fora do
   repositório, por exemplo `D:\ClickPDV\runtime.env`, e troque
   `PDV_POSTGRES_PASSWORD` por uma senha longa e exclusiva. Restrinja a leitura
   desse arquivo à conta de serviço que executará Docker. Mantenha
   `PDV_HOST_DATA_DIR=D:/ClickPDV/data` para persistir os dados no disco `D:`.
4. No diretório do projeto, inicie a pilha:

   ```powershell
   docker compose --env-file D:\ClickPDV\runtime.env up -d --build
   docker compose ps
   ```

5. Apenas na primeira instalação, crie o restaurante e o administrador:

   ```powershell
   docker compose exec pdv pdv-bootstrap --restaurant "Meu Restaurante"
   ```

6. Exporte a CA interna criada pelo Caddy e instale-a como autoridade confiável
   nos navegadores/dispositivos da LAN. Sem esse passo, o navegador alerta que
   o certificado local não é confiável:

   ```powershell
   docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt .\clickpdv-local-ca.crt
   ```

7. Libere no firewall do servidor somente TCP `80` e `443` para as sub-redes
   LAN autorizadas. Nunca publique `5432` nem `8080`. No painel de
   administração, cadastre os IPs dos terminais autorizados em **Dispositivos**.

## Verificação e operação

```powershell
docker compose ps
docker compose logs --tail 100 pdv caddy postgres
```

Todos os serviços devem estar `healthy`/`running`; a migração Alembic é aplicada
na inicialização do serviço `pdv`. Valide login, abertura de check, lançamento,
KDS, entrega, fechamento de teste, relatório e prévia de impressão antes de
liberar os terminais. A NFC-e continua desativada por projeto até a homologação
fiscal e as credenciais do cliente.

Para parar sem remover dados, use `docker compose down`. Não apague
`D:\ClickPDV\data` em produção: esse diretório contém os dados persistentes.
A rede de proxy usa
`172.30.0.0/24`; se ela conflitar com uma rota da instalação, ajuste esse CIDR
e `PDV_TRUSTED_PROXY_IPS` juntos no `compose.yml` antes da primeira subida.

## Resultado da validação desta entrega

- imagem construída a partir do `Dockerfile`;
- PostgreSQL inicializado com checksums e autenticação SCRAM na rede;
- migrações aplicadas até `0012_fiscal_order_item_snapshot`;
- healthcheck da aplicação confirmado;
- Caddy confirmado em HTTPS local e redirecionamento HTTP -> HTTPS;
- favicon `SINO ANIMADO.png` servido como `image/png` e referenciado no HTML.
