# ROPA — Registro das Operações de Tratamento de Dados Pessoais

**Controlador:** Centro de Estatística Aplicada (CEA) — IME/USP
**Base normativa:** `RGN-013`, `RGN-015`, `RRS-004`, LGPD (Lei nº 13.709/2018)
**Última atualização:** 2026-11-30 (Ciclo 01)

Este registro consolida as operações de tratamento do sistema **Inscrições CEA**.
Ele é mantido junto da DPIA (`docs/privacidade/DPIA.md`) e do inventário de
subprocessadores. Toda alteração de subprocessador ou de host externo de dataset
exige atualização deste documento e do `allowlist_dpa.csv`.

## 1. Operações de tratamento

| Operação | Finalidade | Categorias de dados | Titulares | Base legal | Retenção |
|---|---|---|---|---|---|
| Inscrição e seleção | Receber, analisar e acompanhar projetos e consultas | Identificação, contato, vínculo institucional, dados do projeto | Candidatos e pesquisadores | Execução de procedimento preliminar ao contrato / legítimo interesse institucional | Enquanto houver fluxo e pelo prazo contábil-institucional |
| Auditoria de dados de pesquisa | Avaliar datasets submetidos por candidatos | Dados desidentificados do projeto, metadados de submissão e revisão | Candidatos e participantes dos datasets | Legítimo interesse institucional e finalidade de pesquisa | Conforme retenção contábil e de PII (`PII_RETENTION_DAYS`, `ACCOUNTING_RETENTION_DAYS`) |
| Uso didático e científico | Ilustrar métodos estatísticos em ensino e publicações | Dados autorizados, anonimizados sempre que possível | Candidatos que autorizam | LGPD art. 7º, § 3º (estudos por órgão de pesquisa) — distinto de consentimento | Conforme a inscrição e os prazos institucionais |
| Cobrança e conciliação | Emitir taxas, Pix, boletos, isenções e devoluções | Identificação, valores, dados bancários | Candidatos | Execução de contrato e obrigação legal/contábil | Prazo contábil e fiscal aplicável |
| Comunicações operacionais | Confirmar etapas, decisões e cobranças | Nome, e-mail, dados da inscrição | Candidatos e equipe CEA | Execução de contrato / legítimo interesse | Enquanto necessário à operação |
| Atendimento a direitos (DSAR) | Responder a solicitações de titulares | Dados de identificação e histórico do pedido | Titulares | Obrigação legal (LGPD art. 18) | Registro de mediação e decisão |

## 2. Subprocessadores e destinatários

| Subprocessador/sistema | Finalidade | Dados compartilhados | Instrumento | Observação |
|---|---|---|---|---|
| Senha Única USP | Autenticação institucional | Identificador USP, vínculo | Instrumento institucional USP | Acesso restrito por perfil |
| WSPIX | Geração e conciliação de Pix | Valor, identificação da cobrança, status | DPA/contrato institucional | Segredos em cofre; webhook autenticado |
| WS-Boleto | Emissão, consulta e baixa de boletos | Valor, identificação da cobrança | DPA/contrato institucional | SOAP sobre TLS |
| SMTP IME/USP | Notificações operacionais | Nome, e-mail, dados da inscrição | Instrumento institucional | Conteúdo mínimo necessário |
| Proxy de egress de dataset | Encaminhamento de download de datasets externos | URL de dataset e metadados de acesso | DPA/contrato institucional | Obrigatório em homolog/prod (`DATASET_EGRESS_PROXY`) |
| Hosts externos de dataset | Armazenamento/consulta de dataset de pesquisa | Dataset desidentificado submetido | DPA por host em `allowlist_dpa.csv` | Somente hosts aprovados, sem wildcard |

## 3. Hosts externos de dataset (allowlist exata)

O envio de dataset por link externo é aceito apenas para `(host, porta)` presente
em `DATASET_ALLOWED_HOSTS` e no inventário `docs/privacidade/allowlist_dpa.csv`.
Não há correspondência por wildcard nem por subdomínio. Cada registro deve conter
`dpa_reference`, `dpa_valid_until`, `approver` e `approved_at`.

O comando `python manage.py check_dataset_allowlist --strict` falha quando o CSV
e as settings divergem ou quando o DPA está ausente/vencido. O resultado é usado
no boot/CI e o mesmo registro de host alimenta o inventário de subprocessadores.

**Estado atual:** nenhum host externo de dataset aprovado neste ciclo. O envio
por link externo permanece recusado até que um host seja avaliado, registrado no
CSV e configurado em `DATASET_ALLOWED_HOSTS`.

## 4. Transferências internacionais

Não há transferência internacional planejada para os fluxos atuais. Caso um host
externo de dataset ou subprocessador implique transferência internacional, a
avaliação deverá ser registrada na DPIA e a cláusula contratual correspondente
anexada ao DPA do host.

## 5. Controles de segurança

- Allowlist exata por host e porta, com DPA vigente por host.
- Resolução DNS validada antes do envio; IPs privados, loopback, reservados e
  link-local são recusados.
- Egress obrigatoriamente encaminhado por `DATASET_EGRESS_PROXY` em homolog/prod.
- Pseudonimização reversível sob custódia de chave, com reidentificação auditada.
- Registro de leitura, exportação e eventos de auditoria.
- Retenção contábil separada da retenção de PII.

## 6. Revisão

Este ROPA é revisado a cada ciclo de deliberação e sempre que houver novo
subprocessador, novo host de dataset ou alteração de base legal. O risco residual
de envio a hosts externos aprovados está formalmente aceito em `RRS-004`.
