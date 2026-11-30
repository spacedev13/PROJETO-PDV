# NFC-e modelo 65 — preparação para ativação no Ceará

O módulo está em modo **desativado**. Ele não transmite documentos, não assina
XML e não armazena segredos no banco.

## O que já fica preparado

- cadastro do emitente, série e próxima numeração;
- NCM, CFOP, CST/CSOSN, origem e unidade por produto;
- rascunho de NFC-e por check, com numeração controlada e auditoria;
- endpoints separados de rascunho, autorização e cancelamento; os dois últimos
  recusam chamadas enquanto a transmissão estiver desativada;
- estrutura de histórico para XML, protocolo de autorização e evento de
  cancelamento.

## Pré-requisitos obrigatórios para ativar

1. Credenciamento NFC-e ativo da empresa na SEFAZ-CE e definição com contador
   de CFOP, NCM, CST/CSOSN, CEST, regime tributário e regras de ICMS.
2. Certificado digital A1 do emitente e senha em armazenamento protegido por
   ACL, fora do banco e do repositório.
3. CSC e ID CSC de NFC-e da SEFAZ-CE; CSRT somente quando exigido para o
   cenário do emitente/responsável técnico.
4. Dados completos do emitente e endereço/código IBGE; série e numeração sem
   colisão; produtos classificados e validados pelo contador.
5. Implementação/homologação do assinador XML, XSDs e Web Services vigentes de
   autorização, retorno, consulta, inutilização e recepção de evento de
   cancelamento. O ambiente de homologação vem antes de produção.
6. DANFE NFC-e e QR Code conforme a UF, contingência NFC-e, monitoramento de
   rejeições e guarda de XML/protocolos pelo prazo legal aplicável.

## Limites atuais

O PDV ainda não possui pagamentos/caixa, que são dados necessários para uma
NFC-e fiscal completa. A ativação deve incluir esse módulo e a homologação com
certificado real; não é seguro inferir forma de pagamento no fechamento da mesa.

## Referências oficiais

- [MOC NF-e/NFC-e](https://moc.sped.fazenda.pr.gov.br/NFe_NFCe/VisaoGeral.html)
- [Portal NFC-e/CF-e da SEFAZ-CE](https://cfe.sefaz.ce.gov.br/mfe/portal)
