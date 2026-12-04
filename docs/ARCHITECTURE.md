# ARCHITECTURE.md

## 1. Propósito

Este documento descreve a arquitetura do sistema **Inscrições CEA**, responsável por gerenciar o fluxo de inscrição, pagamento, auditoria de dados, agendamento, decisão, acompanhamento e cobrança dos serviços de assessoria estatística do **Centro de Estatística Aplicada (CEA) — IME/USP**.

O sistema é destinado a dois públicos:

1. **Candidatos**
   - acessam o sistema com login;
   - criam inscrições;
   - acompanham o andamento;
   - pagam taxas via Pix ou boleto;
   - enviam dados para auditoria em Projetos;
   - consultam anexos e histórico.

2. **Equipe interna**
   - administra períodos letivos;
   - analisa auditorias;
   - agenda triagens e reuniões;
   - gerencia cobranças;
   - confirma pagamentos manuais;
   - decide casos rejeitados;
   - emite relatórios;
   - preserva dados históricos para auditoria.

---

## 2. Princípios arquiteturais

### 2.1 Acesso autenticado

Toda interação com inscrições exige usuário autenticado.

Não existe formulário público de inscrição sem login.

O sistema possui:

- login com Senha Única USP;
- login com e-mail e senha para candidatos externos;
- recuperação de senha;
- vinculação de contas;
- resgate de inscrições existentes.

---

### 2.2 Inscrições pertencem a usuários

Cada inscrição possui um usuário responsável.

Inscrições criadas no portal possuem dono definido.

Inscrições importadas de dados existentes podem permanecer sem dono até que ocorra resgate seguro por parte do candidato.

---

### 2.3 Regras de negócio em serviços

Views e endpoints devem ser finos.

Regras críticas ficam em serviços dedicados:

- criação de inscrição;
- cálculo de taxas;
- geração de cobrança;
- escolha de método de pagamento;
- auditoria de dados;
- mudança de modalidade;
- transferência de período;
- reembolso administrativo;
- reconciliação de pagamentos.

---

### 2.4 Estados explícitos

O sistema usa códigos de estado estáveis para inscrições, auditorias, pagamentos e cobranças.

A interface exibe rótulos amigáveis em português, mas o banco e os serviços usam códigos internos.

---

### 2.5 Pagamentos como domínio próprio

Pix, boleto e pagamento manual fazem parte de um módulo financeiro próprio.

Esse módulo controla:

- taxas devidas;
- cobranças;
- instrumentos de pagamento;
- substituição de cobrança;
- expiração;
- confirmação;
- reembolso;
- conciliação.

---

### 2.6 Auditoria com histórico completo

Toda submissão de dados de Projeto é registrada.

Correções, aprovações, rejeições e decisões administrativas são preservadas.

---

### 2.7 Arquivos como ativos auditáveis

Todo arquivo relevante possui metadados:

- nome original;
- chave de armazenamento;
- tamanho;
- tipo MIME;
- checksum;
- data de upload;
- finalidade;
- inscrição relacionada.

---

### 2.8 Retenção integral

Registros e arquivos são mantidos por prazo indeterminado para fins de auditoria, histórico institucional e suporte administrativo.

Exclusões ou anonimizações somente ocorrem por decisão institucional explícita e registrada.

---

## 3. Stack recomendada

| Camada | Tecnologia |
|---|---|
| Linguagem | Python 3.14 |
| Framework web | Django 5.2 LTS |
| Banco de dados | MariaDB 10.5.21 (PyMySQL; banco externo por `DB_HOST`) |
| Templates | Django Templates (Figtree self-hosted; WCAG 2.1/2.2 AA) |
| Frontend | HTML server-side + CSS + JavaScript progressivo |
| Autenticação USP | OAuth 1.0a com Senha Única (`senhaunica-socialite-python`) |
| Autenticação externa | e-mail e senha com verificação de e-mail |
| Fila/tarefas | Celery + Redis + Celery beat (uma réplica de beat) |
| Pix | cliente HTTP/JSON com `httpx` (WSPIX/REST) |
| Boleto | cliente SOAP com `zeep` (WS-Boleto) |
| PDF | HTML/CSS + WeasyPrint |
| Arquivos | storage privado local (volume `media`; NFS/S3 em multi-host) |
| E-mail | SMTP em homolog/prod; `log`/arquivo em dev/testes |
| Relatórios | exportação CSV/XLSX com neutralização de fórmulas |

---

## 4. Estrutura do projeto

```text
sistema_cea/
├── core/
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   ├── middleware.py
│   ├── logging.py
│   ├── task_locks.py
│   └── wsgi.py
├── apps/
│   ├── base/          # health, páginas de erro, rate limit, logging
│   ├── users/         # usuários, papéis, Senha Única, login local
│   ├── terms/         # períodos letivos e migração de pendentes
│   ├── applications/  # inscrições, catálogo, 09/11, cancelamento, lixeira
│   ├── payments/      # taxas, instrumentos, isenção, reembolso, conciliação
│   ├── pix/           # WSPIX, webhook, verificação ativa, expiração
│   ├── bank_slips/    # WS-Boleto, polling, regeneração
│   ├── audits/        # seleção, submissão, revisão docente
│   ├── meetings/      # triagens e reuniões de consulta
│   ├── notifications/ # templates, outbox, e-mail
│   ├── files/         # file_assets e anexos
│   ├── documents/     # PDFs e comprovantes
│   ├── reports/       # relatórios financeiro/auditoria e exports
│   └── imports/       # resgate, importação legada e comandos E2E
├── templates/         # base, erros 403/404/429/500 e telas
├── e2e/               # Playwright (fora da imagem runtime)
├── docs/              # documentação versionada (fora da imagem runtime)
├── media/             # storage privado (volume)
└── manage.py
```

---

## 5. Módulos principais

### 5.1 `users`

Responsável por:

- usuários;
- login local;
- login via Senha Única;
- cadastro de candidatos;
- recuperação de senha;
- vinculação de identidade;
- papéis e permissões;
- resgate de inscrições existentes.

---

### 5.2 `terms`

Responsável por:

- períodos letivos;
- janelas de inscrição;
- período atual;
- próximo período;
- transferências automáticas.

---

### 5.3 `applications`

Responsável por:

- inscrições;
- protocolo;
- modalidade;
- estado principal;
- dados do candidato;
- dados do projeto;
- dados bancários para reembolso;
- anexos;
- vínculo com usuário dono.

---

### 5.4 `payments`

Responsável por:

- taxas devidas;
- estado financeiro agregado;
- orquestração de cobranças;
- pagamento manual;
- substituição de cobrança;
- solicitação de reembolso;
- relatório financeiro.

---

### 5.5 `pix`

Responsável por:

- geração de Pix;
- consulta;
- expiração;
- QR Code;
- webhook;
- reconciliação;
- histórico de eventos Pix.

---

### 5.6 `bank_slips`

Responsável por:

- geração de boleto registrado;
- consulta de situação;
- download de PDF;
- cancelamento;
- registro em caso de falha;
- operações em lote;
- substituição de boletos.

---

### 5.7 `audits`

Responsável por:

- envio de dados de Projeto;
- análise docente;
- pedido de correção;
- aprovação;
- rejeição;
- histórico de submissões e revisões (o Parecer Final soberano fica em
  `ServiceApplication.final_decision`).

---

### 5.8 `meetings`

Responsável por:

- triagens de Projeto;
- reuniões de Consulta;
- agendamento;
- reagendamento;
- cancelamento;
- decisão;
- feedback docente.

---

### 5.9 `notifications`

Responsável por:

- templates de e-mail;
- envio para candidato;
- envio para equipe interna;
- registro de despacho;
- controle de eventos notificados.

---

### 5.10 `files`

Responsável por:

- upload;
- validação de tamanho;
- armazenamento privado;
- download autorizado;
- checksum;
- importação de arquivos existentes.

---

### 5.11 `documents`

Responsável por:

- geração de PDFs;
- ficha completa;
- resumo da inscrição;
- comprovantes;
- relatórios em PDF, quando necessário.

---

### 5.12 `reports`

Responsável por:

- relatório financeiro;
- relatório de auditoria;
- exportações;
- sincronização de pagamentos.

---

### 5.13 `imports`

Responsável por:

- importação de dados existentes;
- preservação de inscrições históricas;
- importação de anexos;
- suporte ao resgate de contas;
- reconciliação pós-importação.

---

### 5.14 Integrações externas (sem app próprio)

Não existe app Django `integrations`. Os clientes externos vivem nos apps de
domínio, com adaptadores simuláveis em testes:

- cliente Pix (`PixGateway`) em `apps/pix/`;
- cliente SOAP de boleto (`BankSlipGateway`) em `apps/bank_slips/`;
- login USP em `apps/users/senhaunica.py`;
- storage de arquivos em `apps/files/services.py`.

---

## 6. Nomenclatura de domínio

| Conceito | Nome técnico |
|---|---|
| Período letivo | `AcademicTerm` |
| Inscrição | `ServiceApplication` |
| Candidato | `User` com papel `candidate` |
| Taxa devida | `FeeRequirement` |
| Instrumento de pagamento | `PaymentInstrument` |
| Cobrança Pix | `PixPaymentInstrument` |
| Cobrança boleto | `BankSlipPaymentInstrument` |
| Pagamento manual | `ManualPaymentConfirmation` |
| Solicitação de reembolso | `RefundRequest` |
| Auditoria de dados | `DatasetAuditSubmission` |
| Revisão docente | `DatasetAuditReview` |
| Decisão administrativa (histórica, aposentada) | `DatasetAuditResolution` |
| Parecer Final | `FinalDecisionService` (campos `final_decision*` em `ServiceApplication`) |
| Triagem de Projeto | `ProjectScreening` |
| Reunião de Consulta | `ConsultationMeeting` |
| Evento/auditoria | `ApplicationEvent` |
| Modelo de notificação | `NotificationTemplate` |
| Anexo de inscrição | `ApplicationAttachment` |
| Arquivo físico | `FileAsset` |
| Resgate de inscrição | `LegacyOwnershipClaim` |

---

## 7. Papéis e permissões

### 7.1 Papéis

| Papel | Descrição |
|---|---|
| `candidate` | candidato autenticado |
| `teacher` | docente que analisa auditorias e reuniões |
| `secretariat` | equipe administrativa e financeira |
| `administrator` | acesso total |

---

### 7.2 Candidato

Pode:

- criar conta;
- fazer login;
- criar inscrição;
- acompanhar inscrições próprias;
- escolher método de pagamento;
- gerar Pix;
- gerar boleto;
- enviar dados para auditoria;
- corrigir dados quando solicitado;
- baixar anexos próprios;
- ver histórico da inscrição.

Não pode:

- acessar inscrições de terceiros;
- alterar dados financeiros;
- confirmar pagamento;
- agendar reuniões;
- alterar modalidade;
- editar períodos;
- acessar relatórios internos.

---

### 7.3 Docente

Pode:

- visualizar inscrições relevantes;
- analisar dados enviados em auditoria;
- aprovar dados;
- rejeitar dados;
- solicitar correção;
- registrar feedback em triagens e reuniões;
- agendar/reagendar/cancelar participações é da secretaria; a decisão final em triagens e reuniões é da secretaria (ver §7.4).

Não deve acessar:

- dados financeiros completos;
- confirmação manual de pagamento;
- registro da decisão final de triagens e reuniões;
- gestão de usuários;
- gestão de períodos;
- relatórios financeiros completos.

---

### 7.4 Secretaria

Pode:

- gerenciar inscrições;
- gerenciar períodos;
- confirmar pagamento manual;
- gerenciar cobranças;
- selecionar inscrições para auditoria em levas;
- registrar o Parecer Final soberano da inscrição;
- converter modalidade;
- transferir período;
- criar solicitações de reembolso;
- apoiar resgate de contas;
- acessar relatórios financeiros;
- gerenciar notificações.

---

### 7.5 Administrador

Pode:

- realizar tudo que a Secretaria pode;
- gerenciar usuários e papéis;
- acessar configurações sensíveis;
- executar operações administrativas avançadas;
- auditar o sistema.

---

### 7.6 Regras de segurança e Django Admin (P0-2)

- **Login local** é exclusivo de `candidate` em homolog/prod; Docente,
  Secretaria e Administrador entram apenas pela Senha Única (RN-001/RN-002).
- **`/admin/`** é restrito a Administradores (`is_staff`). A Secretaria opera
  pelas telas próprias e não tem `is_staff` nem o grupo
  `"Secretaria (admin restrito)"` (migração `users.0007`).
- Em homolog/prod, `/admin/login/` redireciona para a Senha Única preservando
  `next`; o formulário de senha local nunca é exibido.
- **Admin blindado:** nenhum modelo de negócio, financeiro ou de trilha permite
  criar/excluir; campos de estado e valores são somente leitura. A ação
  `delete_selected` é removida (retenção total).
- **Downloads por objeto:** boleto, QR Pix, comprovante e anexos só são
  servidos ao dono da inscrição ou à Secretaria/Administrador. Docente recebe a
  Ficha Completa sem CPF, dados bancários, recibo e taxas, e não acessa
  comprovante financeiro.
- **Ações de escrita** (logout, reembolso aprovar/executar, isenção etc.) usam
  `POST` + CSRF; `GET` retorna `405`.
- **Conflito de interesse** é bloqueado por
  `assert_no_conflict_of_interest` (`apps/users/permissions.py`) em decisões
  sobre a própria inscrição/submissão, sem exceção para `is_superuser`.
- **Links absolutos** usam `APP_URL` quando definida (anti Host Header
  Poisoning). Comandos de DEV/E2E só rodam com `APP_ENV=dev|test`.

---

## 8. Autenticação

## 8.1 Login obrigatório

A página inicial exige autenticação.

Ao acessar `/`:

- usuário autenticado é direcionado ao painel;
- usuário não autenticado vê login/cadastro.

Rotas principais:

```text
/
/auth/login/
/auth/password_reset/
/cadastro/
/login/usp/
/callback/
```

---

## 8.2 Conta externa

Cadastro mínimo:

- nome completo;
- e-mail;
- senha;
- aceite de termos.

Campos opcionais:

- CPF/CNPJ;
- telefone;
- instituição.

Requisitos:

- senha com hash forte;
- confirmação de e-mail;
- recuperação de senha;
- rate limiting;
- proteção contra força bruta.

---

## 8.3 Login via Senha Única USP

Fluxo:

1. usuário escolhe entrar com Senha Única;
2. sistema redireciona ao provedor;
3. provedor autentica;
4. sistema recebe dados;
5. usuário local é criado ou atualizado;
6. sessão é iniciada.

Dados sincronizados:

- nome;
- e-mail;
- número USP.

---

## 8.4 Vinculação de identidades

Um usuário pode possuir mais de um método de login.

Entidade:

```text
IdentityProviderLink
```

Campos:

| Campo | Descrição |
|---|---|
| `user` | usuário local |
| `provider` | `local` ou `usp_senha_unica` |
| `external_id` | identificador externo |
| `external_email` | e-mail externo |
| `linked_at` | data de vinculação |

Regras:

- evitar duplicidade por e-mail;
- vinculação exige confirmação;
- eventos de segurança são registrados.

---

## 9. Períodos letivos

Entidade:

```text
AcademicTerm
```

Campos:

| Campo | Tipo | Descrição |
|---|---|---|
| `year` | inteiro | ano |
| `period` | choice | `first` ou `second` |
| `teaching_start_date` | date | início do período letivo |
| `teaching_end_date` | date | fim do período letivo |
| `submission_start_date` | date | início das inscrições |
| `submission_end_date` | date | fim das inscrições |
| `created_at` | datetime | criação |
| `updated_at` | datetime | atualização |

Rótulos:

```text
first = 1º Semestre
second = 2º Semestre
```

Regras:

- `year + period` único;
- período atual é o mais recente;
- próximo período:
  - `first` → `second` do mesmo ano;
  - `second` → `first` do ano seguinte;
- Projetos podem ser bloqueados fora da janela de inscrição;
- Consultas podem ser permitidas fora da janela, conforme regra institucional.

---

## 10. Inscrições

Entidade principal:

```text
ServiceApplication
```

---

## 10.1 Campos de identificação

| Campo | Descrição |
|---|---|
| `protocol` | protocolo único |
| `term` | período letivo |
| `owner` | usuário dono |
| `modality` | `project` ou `consultation` |
| `lifecycle_status` | status principal |
| `payment_state` | estado financeiro agregado |
| `dataset_audit_required` | se exige auditoria |
| `dataset_audit_state` | estado da auditoria |
| `origin` | `created_portal` ou `imported` |
| `modality_credit_amount` | crédito de modalidade |
| `soft_deleted_at` | exclusão lógica |

---

## 10.2 Dados de contato

| Campo | Descrição |
|---|---|
| `researcher_name` | nome do pesquisador |
| `contact_email` | e-mail de contato |
| `contact_phone` | telefone |
| `has_whatsapp` | telefone possui WhatsApp |
| `tax_id` | CPF/CNPJ do pesquisador |

---

## 10.3 Dados institucionais

| Campo | Descrição |
|---|---|
| `institution_name` | instituição/unidade |
| `course_name` | curso |
| `mentor_name` | orientador/colaborador |

Campos de múltipla escolha:

- vínculo institucional;
- finalidade do projeto;
- área de conhecimento;
- agência de fomento.

---

## 10.4 Reembolso

| Campo | Descrição |
|---|---|
| `wants_refund_receipt` | deseja recibo de reembolso |
| `refund_receipt_details` | dados para reembolso |

---

## 10.5 Conta bancária para reembolso

| Campo | Descrição |
|---|---|
| `refund_account_holder_name` | titular |
| `refund_account_holder_tax_id` | CPF/CNPJ do titular |
| `refund_bank_name` | banco |
| `refund_branch_number` | agência |
| `refund_bank_account_number` | conta |
| `refund_bank_account_type` | `checking` ou `savings` |

---

## 10.6 Dados do projeto

| Campo | Descrição |
|---|---|
| `project_title` | título |
| `context_summary` | aspectos gerais |
| `general_objectives` | objetivos gerais |
| `variables_and_measurements` | características e variáveis |
| `contextual_factors` | outras características relevantes |
| `sampling_and_limitations` | amostra, restrições e limitações |
| `data_management_plan` | armazenamento dos dados |
| `expected_results` | conclusões esperadas |
| `expected_support` | ajuda esperada do CEA |
| `data_already_collected` | dados já coletados |

---

## 10.7 Aceites

| Campo | Descrição |
|---|---|
| `data_use_authorization_accepted` | autorização de uso de dados |
| `mentor_declaration_accepted` | declaração de ciência do orientador |

---

## 10.8 Protocolo

Regras:

- protocolo único;
- 9 dígitos;
- preenchido com zeros à esquerda;
- gerado por serviço dedicado;
- colisão tratada com nova geração;
- índice único no banco.

Serviço:

```text
ProtocolGenerator
```

---

## 10.9 Origem da inscrição

Campo:

```text
origin
```

Valores:

| Valor | Descrição |
|---|---|
| `created_portal` | criada por usuário autenticado |
| `imported` | importada de dados existentes |

Para inscrições importadas:

```text
owner = NULL
origin = imported
legacy_contact_email = e-mail original
legacy_contact_tax_id = CPF/CNPJ original
```

---

## 11. Catálogo de opções

Entidades:

```text
CatalogOption
ApplicationCatalogSelection
```

---

## 11.1 `CatalogOption`

| Campo | Descrição |
|---|---|
| `category` | categoria |
| `code` | código estável |
| `label` | rótulo em português |
| `is_active` | ativo |

---

## 11.2 Categorias

| Categoria | Descrição |
|---|---|
| `institutional_tie` | vínculo institucional |
| `project_purpose` | finalidade do projeto |
| `knowledge_area` | área de conhecimento |
| `funding_agency` | agência de fomento |

---

## 11.3 Opções

### Vínculo institucional

| code | label |
|---|---|
| `student` | Estudante |
| `staff` | Funcionário |
| `faculty` | Professor |
| `other` | Outro |

### Finalidade

| code | label |
|---|---|
| `undergraduate_research` | Iniciação Científica |
| `master` | Mestrado |
| `doctorate` | Doutorado |
| `livre_docencia` | Livre Docência |
| `publication` | Publicação |
| `other` | Outra |

### Área de conhecimento

| code | label |
|---|---|
| `technological` | Tecnológica |
| `health_biological` | Médica ou Biológica |
| `social_human` | Social ou Humana |
| `economic` | Econômica |
| `other` | Outra |

### Agência de fomento

| code | label |
|---|---|
| `fapesp` | FAPESP |
| `finep` | FINEP |
| `cnpq` | CNPq |
| `other` | Outra |

Quando a opção for `other`, a inscrição armazena texto complementar.

---

## 12. Arquivos

Entidade central:

```text
FileAsset
```

Campos:

| Campo | Descrição |
|---|---|
| `id` | UUID |
| `original_filename` | nome original |
| `storage_key` | chave no storage |
| `content_type` | MIME type |
| `size_bytes` | tamanho |
| `sha256_checksum` | checksum |
| `purpose` | finalidade |
| `application` | inscrição relacionada |
| `uploaded_by` | usuário |
| `created_at` | data de criação |

Finalidades:

| `purpose` | Descrição |
|---|---|
| `application_attachment` | anexo da inscrição |
| `dataset_submission` | arquivo de auditoria |
| `payment_receipt` | comprovante |
| `pix_qrcode_image` | imagem QR |
| `pix_pdf` | PDF do Pix |
| `bank_slip_pdf` | PDF do boleto |
| `document_export` | documento gerado |

Regras:

- arquivos privados;
- download somente com permissão;
- validação de tamanho;
- validação de tipo;
- nomes sanitizados;
- checksum registrado.

---

## 13. Anexos de inscrição

Entidade:

```text
ApplicationAttachment
```

Campos:

| Campo | Descrição |
|---|---|
| `application` | inscrição |
| `file_asset` | arquivo |
| `description` | descrição opcional |
| `created_at` | data |

Regras:

- anexos de inscrição possuem limite total recomendado de 8 MB;
- múltiplos arquivos são permitidos;
- candidato vê anexos das próprias inscrições;
- equipe interna acessa conforme papel.

---

## 14. Fluxo do candidato (processo acadêmico 09/11)

O fluxo do Projeto é **sequencial**: a taxa de inscrição (R$ 80,00) é criada na
submissão; após o pagamento/isentação a Secretaria agenda a triagem; o docente
registra apenas o feedback; a Secretaria seleciona manualmente a inscrição para
auditoria (em levas); o docente revisa os dados; e a Secretaria registra o
**Parecer Final soberano**. A Taxa de Projeto (R$ 250,00 ou R$ 190,00 com
crédito) só é emitida no Parecer Final `approved_as_project`.

```text
Submissão (taxa de inscrição R$ 80,00; awaiting_payment)
  ↓ pagamento/isentação
awaiting_screening_scheduling
  ↓ Secretaria agenda
awaiting_screening_result
  ↓ Docente: screening_completed
awaiting_audit_selection
  ↓ Secretaria seleciona em leva (batch 1..N)
awaiting_dataset_submission
  ↓ candidato envia dados desidentificados
awaiting_dataset_review
  ↓ docente aprova/rejeita/corrige
awaiting_final_decision
  ↓ Secretaria (Parecer Final)
approved_as_project | approved_as_consultation | not_approved
```

Correção e rejeição:

```text
awaiting_dataset_review
  ↓ needs_correction → awaiting_dataset_correction → awaiting_dataset_review
  ↓ rejected         → awaiting_final_decision (Parecer Final decide)
```

A auditoria **não bloqueia** o Parecer Final: a Secretaria pode aprovar como
Projeto mesmo sem auditoria aprovada. Nesse caso grava
`final_decision_divergence_alert=True` e o evento
`application.final_decision_divergence_alert`.

### 14.1 Triagem e reunião

- Triagem (Projeto): feedback `screening_completed` encerra a triagem e leva a
  inscrição a `awaiting_audit_selection`. Não existe decisão final na triagem.
- Feedback `screening_not_completed` mantém a inscrição em
  `awaiting_screening_result`; a Secretaria pode **Reagendar** (novo ciclo de
  feedback, histórico preservado) ou **Encerrar como Não aprovado** (RN-027).
- Consulta: após `consultation_completed`, a Secretaria decide
  `approved_as_project` (promoção ao fluxo de Projeto, sem emitir a Taxa de
  Projeto na hora), `approved_as_consultation` ou `not_approved`.
- Agendamento exige taxa inicial paga ou isenta (RN-025), exceto importados.
- Reagendamento/cancelamento: bloqueados após `completed`; evento cancelado
  pode ser reagendado/reaberto sem duplicar histórico.

### 14.2 Cancelamento, Lixeira e transferência

- **Cancelamento formal** (`ApplicationCancellationService`): permitido ao
  candidato apenas em `awaiting_payment` sem pagamento confirmado; pela
  Secretaria/Admin em inscrições em andamento (e aprovadas, para viabilizar
  devolução). Fecha cobranças abertas, agendamentos e submissão vigente, grava
  `application.canceled` e mantém a inscrição visível.
- **Lixeira** (`ApplicationSoftDeleteService`): só para inscrições **sem**
  pagamento confirmado, sem `requires_review`, sem devolução ativa e sem Pix
  dentro da validade; preenche `soft_deleted_at`, fecha cobranças/agendamentos e
  grava `application.deleted`. A restauração preserva todo o histórico.
- **Transferência de semestre** (`TermTransferService`, porta única): bloqueada
  em `approved_*`, `not_approved`, `canceled`; nunca usa `transferred` como novo
  destino. Preserva o estágio alcançado (auditoria aprovada/rejeitada,
  submissões, triagem/reunião realizadas). Sem sucessor imediato, marca
  `transfer_pending=True` para migração explícita na tela de semestres.

### 14.3 Conversão de modalidade

`apps/payments/modality.py` é a **porta única** de conversão Projeto ↔ Consulta.
A conversão aplica limpeza simétrica: cancela agendamentos abertos, taxa oposta
não paga (`is_canceled=True`), instrumentos em aberto, encerra submissões
vigentes e recalcula complemento/crédito. O total pago de todas as taxas é
considerado (excesso registrado, sem cobrança indevida).

---

## 15. Máquina de estados da inscrição

## 15.1 Status

| Código | Rótulo sugerido |
|---|---|
| `awaiting_payment` | Aguardando pagamento |
| `awaiting_screening_scheduling` | Aguardando agendamento da triagem |
| `awaiting_screening_result` | Aguardando resultado da triagem |
| `awaiting_consultation_scheduling` | Aguardando agendamento da reunião |
| `awaiting_consultation_result` | Aguardando resultado da reunião |
| `awaiting_audit_selection` | Aguardando seleção para auditoria |
| `awaiting_dataset_submission` | Aguardando envio de dados |
| `awaiting_dataset_review` | Aguardando análise de dados |
| `awaiting_dataset_correction` | Aguardando correção de dados |
| `awaiting_final_decision` | Aguardando Parecer Final |
| `approved_as_project` | Aprovado como projeto |
| `approved_as_consultation` | Aprovado como consulta |
| `not_approved` | Não aprovado |
| `canceled` | Cancelada |
| `transferred` | Legado (aposentado como destino) |

`transferred` permanece apenas para leitura de registros históricos; novas
transferências preservam o estado acadêmico e atualizam `term`.

## 15.2 Transições

As transições canônicas vivem em `apps/applications/state_machine.py`. Destaques:

- pagamento/isentação da taxa inicial: `awaiting_payment → awaiting_screening_scheduling`
  (Projeto) ou `→ awaiting_consultation_scheduling` (Consulta);
- `screening_completed`: `awaiting_screening_result → awaiting_audit_selection`;
- seleção manual: `awaiting_audit_selection → awaiting_dataset_submission`;
- revisão aprovada/rejeitada: `awaiting_dataset_review → awaiting_final_decision`;
- Parecer Final: `awaiting_final_decision → approved_as_project |
  approved_as_consultation | not_approved` (também aceito diretamente de
  `awaiting_audit_selection` e dos estados de auditoria);
- cancelamento: permitido a partir dos estados em andamento e de `approved_*`;
- `not_approved`, `canceled` e `transferred` são terminais.

---

## 16. Auditoria de dados

A auditoria é manual e em **levas** (RN-028). A antiga decisão administrativa
pós-rejeição (`DatasetAuditResolution`) foi **aposentada dos fluxos ativos**;
o modelo permanece somente para leitura histórica. O destino da revisão é sempre
o Parecer Final.

## 16.1 Seleção para auditoria

`DatasetAuditService.select_for_audit()`:

- exige modalidade Projeto, inscrição viva, `awaiting_audit_selection` e taxa de
  inscrição paga/isenta (importados dispensados);
- usa `transaction.atomic()` + `select_for_update()` (sem `skip_locked`, MariaDB
  10.5) e trava o semestre para numerar a leva;
- grava `audit_selection_batch` (1..N por semestre), `selected_for_audit_at`,
  `dataset_audit_required=True`, estado `awaiting_submission` e evento
  `audit.selected_for_audit`;
- envia `audit_selection_invitation` ao candidato.

## 16.2 Submissão de dados

- exige declaração de **desidentificação**;
- canal por arquivo: extensões permitidas (CSV/XLS(X)/ODS/PDF/TXT/JSON/ZIP/SAV/DTA),
  até 10 MB, MIME perigoso bloqueado;
- canal por link: **exclusivamente HTTPS**, com bloqueio de SSRF (loopback,
  IP privado/link-local, `.local`, `metadata.google.internal`);
- fecha a submissão anterior (`is_current=False`, `current_unique_lock=NULL`) e
  grava a nova como vigente;
- move a inscrição para `awaiting_dataset_review`.

## 16.3 Revisão docente

Resultados: `approved`, `rejected`, `needs_correction`.

- `needs_correction` → `awaiting_dataset_correction`;
- `approved`/`rejected` → `awaiting_final_decision`, preservando
  `dataset_audit_state`;
- cada revisão grava evento `audit.reviewed`.

## 16.4 Parecer Final soberano

`FinalDecisionService.record_final_decision()`:

- exclusivo de Secretaria/Administrador, com conflito de interesse e
  `select_for_update()`;
- imutável após o registro;
- exige avaliação válida (feedback de encontro realizado) para aprovar;
  `not_approved` aceita encerramento de faltoso com feedback
  `screening_not_completed`;
- divergência em relação à auditoria gera
  `application.final_decision_divergence_alert` e o campo booleano homônimo;
- encerra a submissão vigente (`is_current=False`) em todos os resultados;
- `approved_as_project`: emite Taxa de Projeto idempotente (R$ 250,00 ou
  R$ 190,00 com crédito válido de R$ 60,00);
- `approved_as_consultation`: modalidade Consulta, sem auditoria; cria
  complemento idempotente de R$ 60,00 se a taxa inicial paga foi R$ 80,00,
  exceto quando `application_fee.is_waived`;
- `not_approved`: cancela agendamentos e cobranças em aberto, sem devolução
  automática.

---

## 17. Pagamentos

O módulo financeiro usa entidades próprias.

Entidades principais:

```text
FeeRequirement
PaymentInstrument
PixPaymentInstrument
BankSlipPaymentInstrument
ManualPaymentConfirmation
RefundRequest
ApplicationEvent
```

---

## 18. Taxas devidas

Entidade:

```text
FeeRequirement
```

Campos:

| Campo | Descrição |
|---|---|
| `application` | inscrição |
| `fee_type` | tipo de taxa |
| `base_amount` | valor base |
| `adjustment_amount` | ajuste |
| `amount` | valor final devido |
| `adjustment_reason` | motivo do ajuste |
| `reason` | motivo da taxa |
| `is_waived` | isenta |
| `waiver_reason` | motivo da isenção |
| `created_at` | criação |

Tipos de taxa:

| Código | Rótulo |
|---|---|
| `application_fee` | Taxa de inscrição |
| `project_fee` | Taxa de projeto |
| `supplement_fee` | Complemento de taxa |

Valores padrão:

| Situação | Valor |
|---|---:|
| Taxa de inscrição para Projeto | R$ 80,00 |
| Taxa de inscrição para Consulta | R$ 140,00 |
| Taxa de projeto | R$ 250,00 |
| Complemento padrão Projeto → Consulta | R$ 60,00 |

Os valores podem ser configuráveis, mas a taxa criada preserva o valor vigente no momento da criação.

---

## 19. Instrumentos de pagamento

Entidade base:

```text
PaymentInstrument
```

Campos comuns:

| Campo | Descrição |
|---|---|
| `fee_requirement` | taxa relacionada |
| `method` | `pix`, `bank_slip` ou `manual` |
| `state` | estado |
| `amount` | valor |
| `created_at` | criação |
| `expires_at` | expiração |
| `paid_at` | pagamento |
| `created_by` | usuário interno, se aplicável |
| `superseded_by` | instrumento substituto |

Estados:

| Estado | Descrição |
|---|---|
| `created` | criado |
| `active` | ativo |
| `paid` | pago |
| `expired` | expirado |
| `canceled` | cancelado |
| `superseded` | substituído |
| `failed` | falhou |
| `manual_confirmed` | confirmado manualmente |
| `requires_review` | requer revisão |

Regra fundamental:

```text
Apenas um instrumento ativo por taxa.
No máximo um instrumento quitado (paid/manual_confirmed) por taxa;
pagamento excedente é isolado em requires_review com devolução.
```

Serviço responsável:

```text
PaymentOrchestrationService
```

---

## 20. Escolha do método de pagamento

Na área logada, o candidato escolhe o método:

```text
Pagar com Pix
Pagar com boleto
```

Regras:

- Pix e boleto podem coexistir historicamente;
- apenas um instrumento ativo por vez;
- se o candidato escolher Pix:
  - boleto ativo não pago é marcado como substituído;
  - tenta-se cancelar o boleto no serviço externo se ainda possível;
- se o candidato escolher boleto:
  - Pix ativo é marcado como substituído ou expirado;
  - novo boleto é gerado;
- substituições preservam histórico.

---

## 21. Pix

O Pix é integrado via API REST/JSON.

Cliente:

```text
PixGateway
```

Implementação recomendada:

```text
httpx
```

---

## 21.1 Endpoints consumidos

| Operação | Endpoint |
|---|---|
| Gerar Pix | `POST /pix/gerar` |
| Consultar Pix | `GET /pix/<idfpix>` |
| Listar pagos | `GET /pix/listarConcluidos` |
| Gerar PDF | `GET /pix/<idfpix>/pdf` |
| Gerar QR Code | `GET /pix/<idfpix>/qrcode` |
| Simular pagamento | `PATCH /pix/<idfpix>/simularPag` |
| Configurar webhook | `POST /pix/webhookConfig` |
| Remover webhook | `DELETE /pix/webhookConfig` |

---

## 21.2 Entidade Pix

```text
PixPaymentInstrument
```

Campos específicos:

| Campo | Descrição |
|---|---|
| `payment_instrument` | relação com instrumento |
| `pix_reference` | `idfpix` |
| `qr_code_payload` | Pix copia e cola |
| `qr_code_image_asset` | imagem QR |
| `external_status` | status retornado |
| `generated_at` | geração |
| `expires_at` | expiração |
| `paid_at` | pagamento |
| `payer_name` | pagador |
| `payer_tax_id` | documento do pagador |
| `bank_return_code` | retorno bancário |

---

## 21.3 Expiração

O Pix expira em:

```text
1 hora
```

Equivalente a:

```text
3600 segundos
```

Esse valor é configurável, mas o padrão operacional é 1 hora.

Regras:

- após expiração, o instrumento vira `expired`;
- o candidato pode gerar novo Pix;
- a taxa continua pendente até pagamento válido;
- rotina periódica atualiza Pix expirados;
- reconciliação verifica pagamentos ocorridos próximos da expiração.

---

## 21.4 Geração do Pix

Serviço:

```text
PixPaymentService
```

Fluxo:

1. verificar taxa devida;
2. verificar se já existe Pix ativo;
3. se existir, reutilizar;
4. se expirado, substituir;
5. chamar `PixGateway.generate`;
6. salvar `idfpix`, QR Code e imagem;
7. registrar evento;
8. exibir para o candidato.

Payload mínimo:

```json
{
  "tipoPessoa": "PF",
  "docPesOrg": "12345678901",
  "nomePesOrg": "Nome da Pessoa",
  "valor": "80,00",
  "infoCobranca": "CEA 123456789 Taxa de inscrição",
  "expiracao": 3600,
  "codigoFonteRecurso": 423,
  "codigoUnidadeDespesa": 1,
  "estruturaHierarquica": "\\DISTRIBUIDOR"
}
```

Observações:

- `valor` em formato pt-BR;
- `docPesOrg` apenas números;
- `tipoPessoa` pode ser `PF` ou `PJ`;
- candidato com `is_foreigner_without_cpf=True` e sem CPF usa o CNPJ
  institucional (`PAYMENT_FOREIGNER_CNPJ`) como `PJ`, com
  `PAYMENT_FOREIGNER_NAME` no lugar do nome do pesquisador;
- dados financeiros de produção devem vir de configuração.

---

## 21.5 Webhook Pix

Endpoint:

```text
POST /webhooks/pix/
```

Header esperado:

```text
X-Token
```

Regras:

1. aplicar allowlist opcional `PIX_WEBHOOK_ALLOWED_IPS` (defesa em
   profundidade; token continua obrigatório);
2. validar token em tempo constante;
3. registrar payload bruto sem PII desnecessária;
4. buscar Pix pelo `idfpix`;
5. verificar valor;
6. ignorar eventos duplicados/recursivos;
7. atualizar instrumento para pago;
8. atualizar taxa;
9. registrar evento;
10. atualizar painel do candidato.

Tabela de eventos:

```text
PixWebhookEvent
```

Campos:

| Campo | Descrição |
|---|---|
| `pix_reference` | `idfpix` |
| `raw_payload` | JSON bruto |
| `token_valid` | token válido |
| `processed` | processado |
| `processing_state` | `received`, `verification_pending`, `confirmed`, `review`, `failed` |
| `error_message` | erro |
| `received_at` | recebimento |

**Verificação Ativa (`?verificar=1`):** eventos em
`received`/`verification_pending`/`failed` são reprocessados pela rotina
diária, que consulta o WSPIX com `verificar=1` e confirma o pagamento de forma
idempotente. Falha de um evento não interrompe os demais (DLQ/retry).

---

## 21.6 Consulta ativa

Quando o candidato abre a página de pagamento:

- sistema consulta Pix;
- se necessário, usa parâmetro `verificar`;
- atualiza estado local;
- exibe status atual.

---

## 21.7 Reconciliação

Rotinas:

### Curto prazo

Consultar Pix ativos e expirados recentemente.

### Diário

Usar:

```text
listarConcluidos
```

Regra:

- período máximo de 30 dias;
- conciliar pagamentos não recebidos por webhook;
- registrar divergências.

Tarefa:

```text
reconcile_completed_pix_task
```

---

## 22. Boleto bancário

O boleto é integrado via SOAP/WSDL.

Cliente:

```text
BankSlipGateway
```

Implementação recomendada:

```text
zeep
```

---

## 22.1 Endpoints/WSDL

Desenvolvimento:

```text
https://dev.uspdigital.usp.br/wsboleto/wsdl/boleto.wsdl
```

Produção:

```text
https://uspdigital.usp.br/wsboleto/wsdl/boleto.wsdl
```

---

## 22.2 Métodos consumidos

| Método | Uso |
|---|---|
| `gerarBoletoRegistrado` | gerar boleto |
| `obterSituacao` | consultar situação |
| `obterSituacaoLote` | consultar em lote |
| `obterBoleto` | baixar PDF |
| `cancelarBoleto` | cancelar boleto |
| `cancelarBoletoLote` | cancelar em lote |
| `registrarBoleto` | registrar em caso de falha |
| `obterDetalhe` | detalhar boleto |
| `obterDetalheLote` | detalhar em lote |

---

## 22.3 Entidade boleto

```text
BankSlipPaymentInstrument
```

Campos específicos:

| Campo | Descrição |
|---|---|
| `payment_instrument` | relação com instrumento |
| `bank_slip_reference` | código externo do boleto |
| `due_date` | vencimento |
| `bank_status` | status bancário |
| `document_amount` | valor do documento |
| `discount_amount` | desconto |
| `paid_amount` | valor pago |
| `registration_date` | data de registro |
| `payment_date` | data de pagamento |
| `cancellation_date` | data de cancelamento |
| `pdf_asset` | PDF armazenado, opcional |

Status bancário:

| Código | Descrição |
|---|---|
| `E` | Emitido |
| `P` | Pago |
| `V` | Verificar |
| `C` | Cancelado |

---

## 22.4 Autenticação SOAP

A autenticação é feita por headers SOAP:

```text
username
password
```

Regras:

- nomes sensíveis a maiúsculas/minúsculas;
- credenciais em variáveis de ambiente;
- não logar senha;
- timeouts configuráveis;
- tratamento de fault SOAP.

---

## 22.5 Geração de boleto

Serviço:

```text
BankSlipPaymentService
```

Fluxo:

1. verificar taxa devida;
2. verificar se já existe boleto ativo;
3. montar payload;
4. chamar `gerarBoletoRegistrado`;
5. armazenar `bank_slip_reference`;
6. registrar evento;
7. disponibilizar download.

Campos importantes:

| Campo | Observação |
|---|---|
| `codigoUnidadeDespesa` | código da unidade |
| `codigoFonteRecurso` | código da fonte |
| `estruturaHierarquica` | estrutura financeira |
| `valorDocumento` | formato `80.00` |
| `dataVencimentoBoleto` | formato `dd/mm/aaaa` |
| `tipoSacado` | `PF` ou `PJ` |
| `cpfCnpj` | apenas números; estrangeiro sem CPF usa o CNPJ institucional (`PAYMENT_FOREIGNER_CNPJ`) |
| `nomeSacado` | nome do pagador; estrangeiro sem CPF usa `PAYMENT_FOREIGNER_NAME` |
| `instrucoesObjetoCobranca` | instruções |

Vencimento padrão:

```text
data de criação + 3 dias
```

Esse valor pode ser configurável.

---

## 22.6 Substituição de boleto

Quando uma cobrança é substituída:

1. boleto antigo vira `superseded`;
2. se ainda estiver emitido e não pago:
   - tentar cancelar no serviço externo;
3. novo boleto é criado;
4. histórico preservado.

---

## 23. Pagamento manual

Entidade:

```text
ManualPaymentConfirmation
```

Campos:

| Campo | Descrição |
|---|---|
| `payment_instrument` | instrumento |
| `confirmed_by` | usuário |
| `confirmed_at` | data |
| `note` | observação |

Regras:

- pagamento manual confirma taxa;
- não altera status externo do Pix/boleto;
- estado do instrumento pode ficar `manual_confirmed`;
- evento registrado;
- relatório financeiro considera manual como pago;
- nenhuma notificação automática é enviada ao candidato quando o pagamento é confirmado manualmente.

O candidato pode ver o status atualizado no painel.

---

## 24. Estado financeiro agregado

O `payment_state` é recalculado por `refresh_payment_state` em
`apps/payments/services.py`, considerando apenas as taxas não isentas e não
canceladas. Os valores possíveis são os de `ServiceApplication.PaymentState`,
garantidos pelo check físico `chk_service_applications_payment_state`:

| `payment_state` | Condição |
|---|---|
| `None` | não há taxa não isenta e não cancelada (nenhuma taxa emitida ou isenção integral) |
| `pending` | há taxa não isenta em aberto e nenhuma delas paga |
| `partially_paid` | ao menos uma taxa não isenta paga e ainda há taxa em aberto |
| `paid` | todas as taxas não isentas estão quitadas |
| `partially_refunded` | valor do enum reservado à devolução parcial; o fluxo vigente recusa reembolso parcial (INV-002) |
| `refunded` | reembolso integral executado (`RefundRequestService`), gravado diretamente na inscrição |

`refresh_payment_state` produz `None`, `pending`, `partially_paid` ou `paid`.
`refunded` é gravado pela execução do reembolso integral; `partially_refunded`
permanece no enum sem uso pelo fluxo atual, que só admite devolução integral.

A seleção da próxima taxa a exibir fica em `FeeSelectionService`, que ordena
inscrição → projeto → complemento e devolve a primeira taxa não isenta e não
paga; sem taxa pendente, devolve a primeira taxa existente.

---

## 25. Regras financeiras

## 25.1 Taxa inicial e fluxo sequencial

- A submissão cria uma única taxa inicial no valor da modalidade vigente
  (`application_fee`: R$ 80,00 em Projeto; R$ 140,00 em Consulta).
- O pagamento ou a isenção integral da taxa inicial leva a inscrição a
  `awaiting_screening_scheduling` (Projeto) ou
  `awaiting_consultation_scheduling` (Consulta).
- Em Projeto, a triagem apenas registra feedback e leva a
  `awaiting_audit_selection`; a seleção para auditoria é manual e em levas.
- Nenhuma taxa é emitida na triagem ou na seleção para auditoria.

---

## 25.2 Parecer Final aprovado como projeto

`FinalDecisionService` registra o Parecer Final soberano e emite a Taxa de
Projeto uma única vez (idempotente):

- valor base: R$ 250,00;
- com crédito de modalidade de R$ 60,00 válido: R$ 190,00;
- não cria uma segunda taxa inicial.

---

## 25.3 Parecer Final aprovado como consulta

- a modalidade passa a Consulta e a auditoria deixa de ser exigida;
- taxa de Projeto não paga é cancelada;
- se a taxa inicial estiver isenta, não há cobrança complementar;
- se o total já pago for igual ou superior a R$ 140,00, não há nova cobrança e
  eventual excesso segue para análise/reembolso;
- se houver valor pago parcial, cria-se um único complemento limitado à
  diferença efetivamente devida;
- se nada foi pago, a taxa inicial única é alinhada para R$ 140,00, sem criar
  uma segunda taxa sobre valor não pago.

---

## 25.4 Consulta paga convertida em Projeto

Quando uma Consulta já paga se torna Projeto:

- o valor pago de R$ 140,00 é mantido;
- não há reembolso automático;
- registra-se crédito de modalidade de R$ 60,00;
- quando a inscrição for aprovada como Projeto:
  - taxa de projeto base: R$ 250,00;
  - desconto de R$ 60,00;
  - valor devido: R$ 190,00.

Exemplo:

```text
Taxa de consulta paga: R$ 140,00
Taxa de inscrição Projeto equivalente: R$ 80,00
Diferença: R$ 60,00

Taxa de projeto base: R$ 250,00
Crédito aplicado: R$ 60,00
Taxa de projeto devida: R$ 190,00
```

---

## 25.5 Consulta não paga convertida em Projeto

Quando uma Consulta ainda não paga se torna Projeto:

- a cobrança de Consulta de R$ 140,00 é substituída pela taxa de inscrição de
  Projeto de R$ 80,00 no momento da conversão;
- a inscrição entra em `awaiting_payment` e só envia os dados para auditoria
  após pagar a taxa de inscrição;
- não há crédito de modalidade, pois não houve pagamento anterior.

---

## 25.6 Parecer Final não aprovado com pagamento

A decisão acadêmica `not_approved` é registrada no Parecer Final e não dispara
devolução automática:

- as taxas já pagas permanecem registradas para fins contábeis;
- cobranças e agendamentos em aberto são encerrados;
- a Secretaria pode abrir solicitação de reembolso administrativo integral
  (`RefundRequestService`), converter a modalidade ou transferir de período.

---

## 25.7 Inscrição paga rejeitada ou convertida

Casos com pagamento existente podem ocorrer em:

- inscrições importadas;
- conversões de Consulta para Projeto;
- exceções administrativas.

Nesses casos:

- a conversão de modalidade recalcula taxas e créditos sem duplicar a taxa
  inicial;
- eventual excesso de pagamento é registrado e pode originar solicitação de
  reembolso integral;
- não há reembolso automático fora de `RefundRequestService`.

---

## 26. Solicitação de reembolso

Entidade:

```text
RefundRequest
```

Campos:

| Campo | Descrição |
|---|---|
| `application` | inscrição |
| `payment_instrument` | pagamento relacionado |
| `amount` | valor |
| `reason` | motivo |
| `status` | estado |
| `requested_by` | solicitante |
| `approved_by` | aprovador |
| `executed_by` | executor |
| `executed_at` | data de execução |
| `receipt_file_asset` | comprovante de devolução |
| `denial_reason` | fundamento da negativa |
| `denied_by` / `denied_at` | autor e data da negativa |
| `note` | observação |
| `created_at` | criação |

Estados:

| Estado | Descrição |
|---|---|
| `requested` | solicitada |
| `approved` | aprovada |
| `executed` | executada |
| `denied` | negada |

Regras:

- reembolso é administrativo, integral e em parcela única;
- valor parcial ou acima do pago é recusado com orientação;
- a execução é idempotente por solicitação e exige comprovante;
- aprovação e execução exigem aprovador distinto do solicitante;
- cada transição registra evento de auditoria.

---

## 27. Mudança de modalidade

Serviço:

```text
ModalityChangeService
```

Responsável por:

- validar permissão;
- validar estado atual;
- atualizar modalidade;
- atualizar status;
- recalcular taxas;
- registrar créditos;
- substituir cobranças ativas;
- gerar complementos;
- registrar eventos;
- notificar candidato quando aplicável.

---

## 27.1 Projeto → Consulta

Regra:

```text
Valor devido = Taxa de Consulta - valor já pago em taxa de inscrição
```

Casos:

| Situação | Ação |
|---|---|
| Projeto não pago | gerar taxa de Consulta de R$ 140,00 |
| Projeto pago R$ 80,00 | gerar complemento de R$ 60,00 |
| Complemento ativo existente | reutilizar |
| Pago R$ 140,00 ou mais | nada a cobrar; excesso vai para análise |

---

## 27.2 Consulta → Projeto

Regra:

| Situação | Ação |
|---|---|
| Consulta não paga | substituir cobrança por taxa de Projeto de R$ 80,00 na conversão; inscrição aguarda pagamento antes da auditoria |
| Consulta paga R$ 140,00 | manter pagamento e registrar crédito de R$ 60,00 |
| Aprovado como Projeto | gerar taxa de projeto de R$ 190,00 se crédito de R$ 60,00 existir |

---

## 27.3 Auditoria após mudança para Projeto

Quando uma inscrição com usuário dono se torna Projeto:

- `dataset_audit_required` é habilitado;
- se a taxa de inscrição já estiver paga/isenta, a inscrição segue o fluxo
  sequencial e a auditoria continua manual, em levas: `awaiting_audit_selection`
  → `awaiting_dataset_submission`;
- se a taxa de inscrição ainda não estiver paga, a inscrição entra em
  `awaiting_payment` e só avança após pagamento/isentação;
- exceções podem ser definidas pela secretaria.

Quando uma inscrição importada sem dono se torna Projeto:

- auditoria não é exigida automaticamente;
- secretaria pode habilitar após resgate da conta.

---

## 28. Transferência de período

Serviço:

```text
TermTransferService
```

Situações:

1. próximo período existe:
   - transferência imediata;
2. próximo período não existe:
   - marca transferência pendente;
3. próximo período criado:
   - transferências pendentes são processadas.

Campos na inscrição:

| Campo | Descrição |
|---|---|
| `transfer_pending` | aguardando transferência |
| `transfer_reason` | motivo |

Regras:

- transferência preserva histórico;
- transferência preserva pagamentos;
- transferência preserva auditoria, se existente;
- inscrição importada sem dono permanece sem dono após transferência;
- inscrição com dono mantém dono após transferência.

Eventos:

```text
term_transfer_requested
term_transfer_completed
term_transfer_pending
term_transfer_automatic
```

---

## 29. Triagens e reuniões

## 29.1 Triagem de Projeto

Entidade:

```text
ProjectScreening
```

Campos:

| Campo | Descrição |
|---|---|
| `application` | inscrição |
| `scheduled_date` | data |
| `scheduled_time` | hora |
| `meeting_mode` | `online` ou `in_person` |
| `virtual_link` | link |
| `place` | local |
| `decision` | decisão |
| `decision_note` | observação |
| `teacher_feedback` | feedback |
| `state` | estado |

Estados:

| Estado | Descrição |
|---|---|
| `scheduled` | agendada |
| `rescheduled` | reagendada |
| `canceled` | cancelada |
| `completed` | concluída |

---

## 29.2 Reunião de Consulta

Entidade:

```text
ConsultationMeeting
```

Campos equivalentes aos da triagem.

---

## 29.3 Decisões possíveis

| Código | Rótulo |
|---|---|
| `approved_as_project` | Aprovado como projeto |
| `approved_as_consultation` | Aprovado como consulta |
| `not_approved` | Não aprovado |

---

## 29.4 Feedback docente

Para triagem:

| Código | Rótulo |
|---|---|
| `screening_completed` | Triagem realizada |
| `screening_not_completed` | Triagem não realizada |

Para consulta:

| Código | Rótulo |
|---|---|
| `consultation_completed` | Consulta realizada |
| `consultation_not_completed` | Consulta não realizada |

Regra:

- feedback só pode ser registrado após data/hora do evento.

---

## 30. Notificações

Entidades:

```text
NotificationTemplate
NotificationDispatch
```

---

## 30.1 Templates

Campos:

| Campo | Descrição |
|---|---|
| `code` | código do evento |
| `name` | nome |
| `description` | descrição |
| `audience` | `candidate`, `center`, `teacher`, `secretariat` |
| `subject` | assunto |
| `body` | corpo |
| `is_active` | ativo |
| `is_mandatory` | obrigatória (`True` = decisão/cobrança) |
| `catalog_version` | versão do catálogo explícito |

---

## 30.2 Catálogo de eventos (`apps/notifications/catalog.py`)

| Código | Obrigatória | Descrição |
|---|---|---|
| `account_created` | não | conta criada |
| `application_submitted_candidate` | não | inscrição enviada para candidato |
| `application_submitted_center` | não | inscrição enviada para CEA |
| `audit_selection_invitation` | não | convocação para envio de dados |
| `bank_slip_generation_failure` | não | falha ao gerar boleto |
| `consultation_canceled` | não | reunião cancelada |
| `consultation_scheduled` | não | reunião agendada |
| `dataset_correction_requested` | não | correção solicitada |
| `dataset_rejected_secretariat` | não | dados rejeitados (aviso à Secretaria) |
| `email_verification` | não | confirmação de e-mail |
| `legacy_claim_code` | não | código de resgate de inscrição |
| `screening_canceled` | não | triagem cancelada |
| `screening_scheduled` | não | triagem agendada |
| `dataset_approved` | sim | dados aprovados |
| `dataset_rejected` | sim | dados rejeitados |
| `final_decision_approved_consultation` | sim | Parecer Final aprovado como Consulta |
| `final_decision_approved_project` | sim | Parecer Final aprovado como Projeto |
| `final_decision_not_approved` | sim | Parecer Final não aprovado |
| `screening_decision` | sim | decisão de triagem |
| `consultation_decision` | sim | decisão de reunião |
| `payment_created` | sim | cobrança criada |
| `payment_confirmed` | sim | pagamento confirmado |
| `overdue_payment_reminder` | sim | lembrete de cobrança vencida |
| `payment_failure_regenerated` | sim | cobrança regenerada após falha |
| `payment_slip_regenerated` | sim | boleto regenerado |
| `service_modality_changed` | sim | mudança de modalidade |

---

## 30.3 Regras de envio

- envio por fila;
- retry em falha;
- log de despacho;
- templates ativos por evento;
- variáveis renderizadas com Django Templates;
- não enviar dados sensíveis desnecessários.

---

## 30.4 Pagamento manual

Pagamento manual confirmado:

- atualiza status;
- registra evento;
- aparece no painel;
- não envia e-mail automático ao candidato.

---

## 31. Geração de PDF

A geração de PDF usa:

```text
HTML/CSS + WeasyPrint
```

Serviço:

```text
DocumentRenderingService
```

Documentos:

| Documento | Descrição |
|---|---|
| `application_firstpage_pdf` | primeira página/resumo da inscrição |
| `application_full_pdf` | ficha completa |
| `payment_receipt_pdf` | comprovante |
| `screening_summary_pdf` | resumo de triagem |

Requisitos:

- suporte completo a UTF-8;
- campos livres com quebra de linha;
- paginação correta;
- cabeçalho e rodapé;
- escapamento automático via HTML;
- sem dependência de ferramentas frágeis de geração.

CSS essencial:

```css
.field-value {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
```

---

## 32. Relatórios

## 32.1 Relatório financeiro

Mostra:

- protocolo;
- modalidade;
- candidato;
- e-mail;
- tipo de taxa;
- método de pagamento;
- valor base;
- ajuste;
- valor final;
- estado;
- data de pagamento;
- pagamento manual;
- cobrança substituída;
- crédito de modalidade;
- solicitação de reembolso.

Ações:

- sincronizar Pix;
- sincronizar boletos;
- exportar CSV;
- exportar XLSX.

---

## 32.2 Relatório de auditoria

Mostra:

- protocolo;
- projeto;
- candidato;
- data de submissão;
- canal de envio;
- estado da análise;
- decisão docente;
- Parecer Final (decisão acadêmica);
- histórico de correções.

---

## 32.3 Exportações

Formatos:

- CSV com separador `;` e BOM UTF-8;
- XLSX;
- PDF, se necessário.

Serviço:

```text
ReportService
```

---

## 33. Eventos e auditoria

Entidade:

```text
ApplicationEvent
```

Campos:

| Campo | Descrição |
|---|---|
| `application` | inscrição |
| `event_code` | código |
| `description` | descrição |
| `actor` | usuário |
| `metadata` | dados adicionais |
| `occurred_at` | data/hora |

Eventos importantes:

- inscrição criada;
- reivindicação de inscrição;
- pagamento criado;
- pagamento confirmado;
- Pix expirado;
- boleto substituído;
- pagamento manual confirmado;
- dados enviados;
- correção solicitada;
- dados aprovados;
- dados rejeitados;
- decisão administrativa;
- mudança de modalidade;
- transferência de período;
- solicitação de reembolso;
- agendamento;
- reagendamento;
- cancelamento;
- decisão final.

---

## 34. Banco de dados

## 34.1 Convenções

| Item | Recomendação |
|---|---|
| Nomes | snake_case |
| Chaves primárias | `BIGINT` ou `UUID` |
| Chaves estrangeiras | `BIGINT` |
| Datas | `DATE` ou `DATETIME(6)` |
| Dinheiro | `DECIMAL(10,2)` |
| Booleanos | `TINYINT(1)` |
| Textos longos | `TEXT` ou `MEDIUMTEXT` |
| Charset | `utf8mb4` |
| Engine | InnoDB |

---

## 34.2 Tabelas principais

```text
users
email_verification_tokens
identity_provider_links
admin_codpes_approvals
security_access_logs
academic_terms
term_selection_logs
catalog_options
service_applications
application_catalog_selections
application_attachments
application_events
subject_pseudonyms
pseudonym_access_logs
data_access_logs
data_subject_requests
retention_execution_logs
dataset_audit_submissions
dataset_audit_reviews
dataset_audit_resolutions
file_assets
fee_requirements
fee_waivers
payment_instruments
manual_payment_confirmations
refund_requests
pix_payment_instruments
pix_webhook_events
bank_slip_payment_instruments
project_screenings
consultation_meetings
notification_templates
notification_dispatches
legacy_ownership_claims
financial_export_audit_logs
```

---

## 34.3 Índices importantes

- `idx_svc_applications_protocol` (`protocol` único);
- `idx_svc_applications_owner` (`owner`);
- `idx_svc_applications_term` (`term`);
- `idx_svc_apps_term_stat_created` (`term`, `lifecycle_status`, `created_at`);
- `idx_svc_apps_soft_deleted` (`soft_deleted_at`);
- `idx_app_events_app_occurred` (`application`, `occurred_at`);
- `idx_app_events_code_occurred` (`event_code`, `occurred_at`);
- `idx_audit_sub_state_submitted` (`state`, `submitted_at`);
- `idx_bank_slips_status_due` (`bank_status`, `due_date`);
- `idx_pix_webhooks_reference` (`pix_reference`);
- `idx_legacy_claims_application` (`application`);
- `idx_legacy_claims_status` (`status`).

---

## 35. Importação de dados existentes

A importação preserva dados históricos e permite auditoria.

---

## 35.1 Princípios

- preservar inscrições existentes;
- preservar anexos;
- preservar pagamentos;
- manter histórico visível internamente;
- permitir resgate seguro pelo candidato;
- não criar contas completas automaticamente sem validação.

---

## 35.2 Inscrições importadas

Ao importar:

```text
ServiceApplication.origin = imported
ServiceApplication.owner = NULL
ServiceApplication.lifecycle_status = mapeado
ServiceApplication.legacy_contact_email = e-mail original
ServiceApplication.legacy_contact_tax_id = documento original
```

Status existentes são mapeados para novos códigos.

---

## 35.3 Auditoria em inscrições importadas

Regra:

```text
Inscrições importadas sem dono não entram automaticamente em auditoria.
```

Motivo:

- auditoria depende de área logada;
- somente inscrições com usuário dono podem exigir envio de dados.

Após resgate:

- a secretaria pode habilitar auditoria caso a caso;
- se habilitada, a inscrição entra no fluxo de auditoria normal.

---

## 35.4 Transferência de inscrições importadas

Se uma inscrição importada precisar passar para o próximo período:

- transferência preserva origem importada;
- transferência preserva ausência de dono;
- transferência não habilita auditoria automaticamente;
- somente após resgate e decisão administrativa a auditoria pode ser exigida.

---

## 35.5 Usuários importados

Não criar senha automaticamente.

Estratégia:

1. importar dados de contato como referência;
2. manter inscrição sem dono;
3. permitir que usuário crie conta;
4. permitir resgate de inscrição;
5. validar por e-mail, protocolo ou documento;
6. vincular após confirmação.

---

## 35.6 Resgate de inscrição

Entidade:

```text
LegacyOwnershipClaim
```

Campos:

| Campo | Descrição |
|---|---|
| `user` | usuário logado |
| `application` | inscrição encontrada |
| `protocol` | protocolo informado |
| `contact_email` | e-mail informado |
| `contact_tax_id` | documento informado |
| `status` | estado |
| `verification_token_hash` | token |
| `verified_at` | confirmação |
| `reviewed_by` | revisão manual |
| `created_at` | criação |

Estados:

| Estado | Descrição |
|---|---|
| `pending` | pendente |
| `code_sent` | código enviado |
| `verified` | confirmada |
| `rejected` | rejeitada |
| `manually_approved` | aprovada manualmente |

Fluxo:

1. usuário logado acessa “Vincular inscrição existente”;
2. informa protocolo, e-mail ou documento;
3. sistema localiza candidato potencial;
4. envia código para e-mail registrado;
5. usuário confirma;
6. inscrição recebe `owner`.

Regras:

- nenhuma vinculação automática silenciosa;
- código expirável;
- rate limiting;
- log de tentativa;
- máscara de dados;
- aprovação manual para casos sensíveis.

---

## 35.7 Importação de anexos

Etapas:

1. inventariar arquivos existentes;
2. calcular checksum SHA-256;
3. associar arquivo à inscrição;
4. copiar para novo storage;
5. criar `FileAsset`;
6. criar `ApplicationAttachment`;
7. validar checksum após cópia;
8. gerar relatório de erros.

Metadados:

| Campo | Conteúdo |
|---|---|
| `original_filename` | nome original |
| `storage_key` | novo caminho |
| `legacy_path` | caminho antigo |
| `sha256_checksum` | checksum |
| `size_bytes` | tamanho |
| `content_type` | MIME |

---

## 35.8 Nova estrutura de storage

Sugestão:

```text
imported/applications/<application_id>/attachments/<uuid>/<sanitized_filename>
imported/applications/<application_id>/receipts/<uuid>/<sanitized_filename>
audits/applications/<application_id>/datasets/<uuid>/<sanitized_filename>
pix/<application_id>/<uuid>.png
bank_slips/<application_id>/<uuid>.pdf
```

Regras:

- não usar caminho original como identificador final;
- evitar nomes duplicados;
- usar UUID;
- preservar nome original no banco;
- storage privado.

---

## 35.9 Importação financeira

Para boletos existentes:

- pagos: importar como instrumentos pagos;
- cancelados: importar como cancelados;
- vencidos não pagos: importar como históricos;
- substituídos: importar como `superseded`;
- pagamentos manuais: importar como `manual_confirmed`.

Para cobranças novas:

- usar Pix ou boleto conforme escolha do candidato;
- evitar duplicidade;
- preservar histórico.

---

## 35.10 Retenção

Registros e arquivos importados são mantidos por prazo indeterminado.

Não há rotina automática de expurgo.

Acesso é controlado por permissões.

---

## 36. Fila e tarefas assíncronas

Tarefas recomendadas:

| Tarefa | Descrição |
|---|---|
| enviar notificações | e-mails |
| expirar Pix ativos | rotina periódica |
| consultar Pix ativos | verificação curta |
| reconciliar Pix | listar concluídos |
| sincronizar boletos | obter situação |
| sincronizar boletos em lote | relatório financeiro |
| processar resgates | e-mails e tokens |
| gerar relatórios pesados | exportações |
| importar arquivos | tarefa administrativa |

---

## 37. Configuração por ambiente

Variáveis recomendadas:

```text
DATABASE_URL
SECRET_KEY
DEBUG
ALLOWED_HOSTS
CSRF_TRUSTED_ORIGINS
SECURE_PROXY_SSL_HEADER
EMAIL_BACKEND
SMTP_HOST
SMTP_PORT
SMTP_USER
SMTP_PASSWORD
STORAGE_BACKEND
MEDIA_ROOT
QUEUE_BACKEND
```

Pix:

```text
PIX_BASE_URL
PIX_USERNAME
PIX_PASSWORD
PIX_WEBHOOK_TOKEN
PIX_FONTE_RECURSO
PIX_UNIDADE_DESPESA
PIX_ESTRUTURA_HIERARQUICA
PIX_EXPIRATION_SECONDS
```

Boleto:

```text
BANK_SLIP_WSDL_URL
BANK_SLIP_USERNAME
BANK_SLIP_PASSWORD
BANK_SLIP_TIMEOUT
```

Login USP:

```text
USP_OAUTH_CLIENT_ID
USP_OAUTH_CLIENT_SECRET
USP_OAUTH_REDIRECT_URI
USP_OAUTH_SCOPES
```

---

## 38. Segurança

## 38.1 Autenticação

- senhas com hash forte;
- recuperação de senha com token expirável;
- login social apenas com validação de e-mail;
- sessões seguras;
- logout explícito.

---

## 38.2 Autorização

- permissões verificadas no backend;
- candidato acessa apenas dados próprios;
- docente acessa apenas dados técnicos;
- secretaria acessa financeiro;
- admin acessa tudo.

---

## 38.3 Webhooks

- validar token;
- registrar payload;
- idempotência;
- alerta em divergência de valor;
- endpoint sem CSRF, mas com token.

---

## 38.4 Arquivos

- upload com limite de tamanho;
- validação de extensão;
- storage privado;
- download autorizado;
- checksum.

---

## 38.5 Links externos

- não baixar conteúdo automaticamente;
- validar formato da URL;
- exibir com `rel="noopener noreferrer"`;
- docente pode marcar link inacessível.

---

## 38.6 Dados pessoais

- minimizar exposição;
- CPF/CNPJ visíveis apenas quando necessário;
- logs sem dados sensíveis;
- trilha de auditoria;
- retenção integral com controle de acesso.

---

## 39. Observabilidade

Logs recomendados:

- falha de login;
- geração de Pix;
- pagamento confirmado;
- webhook inválido;
- falha SOAP;
- envio de e-mail;
- erro de importação;
- resgate de inscrição;
- geração de PDF;
- solicitação de reembolso.

Métricas úteis:

- inscrições por período;
- pagamentos por método;
- Pix expirados;
- webhook com falha;
- boletos vencidos;
- auditorias pendentes;
- tempo médio de análise;
- correções solicitadas;
- reembolsos solicitados.

Health checks:

- banco;
- storage;
- fila;
- e-mail;
- integração Pix;
- integração boleto.

---

## 40. Testes

## 40.1 Tipos

- unitários;
- integração;
- permissão;
- serviço;
- importação;
- fluxo completo;
- integrações externas com dublês.

---

## 40.2 Serviços com dublês

```text
PixGateway
BankSlipGateway
NotificationService
DocumentRenderingService
```

Os adaptadores de storage (`apps/files/services.py`) e de autenticação
(`apps/users/senhaunica.py`) são funções de módulo; os testes os substituem por
dublês/fakes.

---

## 40.3 Cenários essenciais

### Autenticação

- cadastro externo;
- login USP;
- recuperação de senha;
- vínculo de identidade;
- bloqueio de acesso não autorizado.

### Inscrição

- criar Projeto;
- criar Consulta;
- protocolo único;
- validação de campos;
- anexos dentro do limite;
- anexos acima do limite.

### Auditoria

- enviar arquivo;
- enviar link externo;
- docente aprovar;
- docente solicitar correção;
- candidato corrigir;
- docente rejeitar;
- secretaria converter;
- secretaria rejeitar;
- secretaria transferir.

### Pix

- gerar Pix;
- expirar Pix em 1 hora;
- webhook válido;
- webhook inválido;
- webhook duplicado;
- reconciliação sem webhook;
- regeneração após expiração.

### Boleto

- gerar boleto;
- consultar situação;
- baixar PDF;
- cancelar boleto;
- substituir boleto;
- pagamento manual sem envio de e-mail.

### Pagamentos

- escolha Pix;
- escolha boleto;
- apenas uma cobrança ativa;
- substituição de cobrança;
- complemento Projeto → Consulta;
- crédito Consulta → Projeto;
- taxa de projeto com desconto de R$ 60,00.

### Importação

- importar inscrições;
- importar anexos;
- validar checksum;
- resgate por código enviado ao e-mail;
- vínculo manual;
- boletos pagos preservados;
- inscrição importada sem auditoria automática.

---

## 41. Telas principais

## 41.1 Candidato

| Tela | Descrição |
|---|---|
| Login | acesso |
| Cadastro | nova conta |
| Recuperar senha | redefinição |
| Painel | inscrições do usuário |
| Nova inscrição | formulário |
| Detalhe da inscrição | acompanhamento |
| Pagamento | Pix/boleto |
| Envio de dados | auditoria |
| Correção de dados | auditoria |
| Anexos | arquivos |
| Perfil | dados do usuário |
| Vincular inscrição existente | resgate |

---

## 41.2 Equipe interna

| Tela | Descrição |
|---|---|
| Períodos | gestão de termos |
| Inscrições | lista e detalhe |
| Auditoria de dados | fila de análise |
| Reuniões | triagens e consultas |
| Cobranças | pagamentos e vencimentos |
| Reembolsos | solicitações |
| Relatório financeiro | conciliação e exportação |
| Notificações | templates e envios |
| Usuários | papéis |
| Resgates | suporte a vínculo |

---

## 42. Rotas principais

```text
# Público / autenticação
GET  /
GET  /privacidade/
GET  /auth/login/
GET  /auth/password_reset/
GET  /auth/reset/<uidb64>/<token>/
GET  /login/usp/
GET  /callback/
GET  /cadastro/
POST /cadastro/
GET  /verificar-email/<token>/
POST /logout/

# Candidato
GET  /painel/
GET  /inscricoes/nova/
POST /inscricoes/nova/
GET  /inscricoes/
GET  /inscricoes/<protocol>/
GET  /pagamento/inscricao/<protocol>/
POST /pagamento/inscricao/<protocol>/
POST /pagamento/inscricao/<protocol>/pix/gerar/
GET  /pagamento/inscricao/<protocol>/pix/
POST /pagamento/inscricao/<protocol>/pix/verificar/
GET  /pix/<pix_id>/qrcode/
POST /pagamento/inscricao/<protocol>/boleto/gerar/
GET  /pagamento/inscricao/<protocol>/boleto/
GET  /boleto/<slip_id>/pdf/
GET  /auditoria/inscricao/<protocol>/enviar/
POST /auditoria/inscricao/<protocol>/enviar/
GET  /inscricoes/<protocol>/cancelar/
POST /inscricoes/<protocol>/cancelar/
GET  /inscricoes/<protocol>/modalidade/
POST /inscricoes/<protocol>/modalidade/
GET  /vincular-inscricao/
POST /vincular-inscricao/
POST /vincular-inscricao/confirmar/

# Webhook (JSON; token + allowlist opcional)
POST /webhooks/pix/

# Equipe interna
GET  /semestres/
GET  /auditoria/selecao/
GET  /auditoria/fila/
GET  /parecer/
GET  /triagens/
GET  /reunioes/
GET  /agendamentos/
GET  /pagamentos/pendentes/
GET  /cobrancas/vencidos/
GET  /reembolsos/
GET  /gestao/relatorios/financeiro/
GET  /gestao/relatorios/auditoria/
GET  /gestao/resgates/
GET  /health/live/
GET  /health/ready/
GET  /admin/           (somente Administrador em homolog/prod)
```

> A lista canônica é a soma de `core/urls.py` e dos `apps/*/urls.py`. Telas de
> escrita usam `POST` + CSRF; ações destrutivas (logout, cancelamento,
> reembolso) nunca aceitam `GET`.

---

## 43. Serviços de domínio

| Serviço | Responsabilidade |
|---|---|
| `ProtocolGenerator` | gerar protocolo único |
| `ApplicationSubmissionService` | criar inscrição |
| `LegacyClaimService` | vincular inscrição existente |
| `FeeCalculationService` | calcular taxas e créditos |
| `PaymentOrchestrationService` | orquestrar cobranças |
| `PixPaymentService` | gerar/consultar Pix |
| `reconcile_completed_pix_task` | reconciliar Pix |
| `BankSlipPaymentService` | gerir boletos |
| `ManualPaymentService` | confirmar pagamento manual |
| `RefundRequestService` | gerir reembolsos |
| `DatasetAuditService` | gerir auditoria |
| `ModalityChangeService` | mudar modalidade |
| `TermTransferService` | transferir período |
| `ProjectScreeningService` | gerir triagens |
| `ConsultationMeetingService` | gerir reuniões |
| `NotificationService` | enviar e-mails |
| `DocumentRenderingService` | gerar PDFs |
| `create_file_asset` | armazenar arquivos |
| `LegacyImporter` | importar dados, anexos e comprovantes |

---

## 44. Integrações externas

## 44.1 Pix

- REST/JSON;
- cliente HTTP;
- autenticação por headers HTTP;
- webhook com token;
- expiração padrão de 1 hora;
- reconciliação periódica.

---

## 44.2 Boleto

- SOAP/WSDL;
- cliente especializado;
- autenticação por headers SOAP;
- operações em lote;
- PDF Base64;
- status `E`, `P`, `V`, `C`.

---

## 44.3 Login USP

- OAuth 1.0a (Senha Única USP);
- sincronização de usuário e promoção via `ADMIN_CODPES`;
- vinculação de identidade sem rebaixamento automático (`DEC-053`).

---

## 44.4 E-mail

- SMTP;
- envio assíncrono;
- log de despacho.

---

## 44.5 Storage

- local ou objeto storage;
- privado;
- URLs assinadas ou download via aplicação.

---

## 45. Critérios de aceite arquitetural

A arquitetura é considerada aderente quando:

1. somente usuários autenticados acessarem inscrições;
2. candidatos acessarem apenas inscrições próprias;
3. novas inscrições gerarem protocolo único;
4. Projetos com usuário dono pagarem a taxa de inscrição antes de passarem por auditoria (fluxo sequencial);
5. docentes conseguirem aprovar, rejeitar ou solicitar correção;
6. secretaria conseguir decidir auditorias rejeitadas;
7. candidatos conseguirem escolher Pix ou boleto;
8. Pix expirar em 1 hora e permitir regeneração;
9. webhook Pix for seguro e idempotente;
10. boletos puderem ser gerados e consultados;
11. apenas uma cobrança ativa existir por taxa;
12. pagamentos manuais forem registrados sem envio de e-mail ao candidato;
13. conversões de modalidade recalcularem taxas corretamente;
14. Consulta paga convertida em Projeto gerar crédito de R$ 60,00;
15. taxa de projeto com crédito passar a R$ 190,00;
16. reembolsos forem controlados administrativamente;
17. anexos existentes forem preservados com checksum;
18. inscrições importadas permanecerem auditáveis;
19. resgate de inscrição exigir confirmação por código;
20. inscrições importadas sem dono não entrarem automaticamente em auditoria;
21. registros e arquivos forem mantidos por prazo indeterminado;
22. PDFs forem gerados de forma estável;
23. relatórios financeiros refletirem Pix, boleto, manual, créditos e reembolsos;
24. eventos permitirem auditoria completa;
25. integrações externas puderem ser simuladas em teste.

---

## 46. Processamento assíncrono, Outbox e observabilidade (P1-1)

### 46.1 Topologia

- `web`: Gunicorn/runserver; não gera PDF de e-mail nem lê anexos para envio.
- `worker`: consome Celery; gera ficha do CEA e lê anexos do volume `media`
  compartilhado apenas por `file_asset_ids`.
- `beat`: único agendador, sem portas e sem rede `web`; usa locks no Redis por
  tarefa (`core.task_locks.task_lock`).
- `redis`: broker/cache interno com `maxmemory` e política LRU.

### 46.2 Outbox de notificações

1. O serviço cria `NotificationDispatch(PENDING)` com `payload` versionado
   (`schema_version=1`), contexto, destinatários e ids de `FileAsset`.
2. Tenta enfileirar; falha do broker é logada e o registro permanece PENDING.
3. `send_notification_task` renderiza assunto/corpo no worker, grava
   `rendered_subject`/`rendered_body`, resolve anexos e envia.
4. `retry_pending_notification_dispatches_task` recupera PENDING antigos.
5. `FileAsset` ausente no disco falha explicitamente; recusa por tamanho do SMTP
   reenvia sem anexos e orienta download autenticado.

### 46.3 Jobs periódicos

| Job | Frequência | Lock |
|---|---|---|
| `bank_slips.tasks.sync_pending_bank_slips_task` | 15 min | `bank_slips:sync` |
| `bank_slips.tasks.regenerate_overdue_bank_slips_task` | 1 h | `bank_slips:regenerate` |
| `pix.tasks.expire_stale_pix_task` | 15 min | `pix:expire` |
| `pix.tasks.reconcile_completed_pix_task` | diária | `pix:reconcile` |
| `notifications.tasks.retry_pending_notification_dispatches_task` | 10 min | `notifications:outbox` |
| `users.tasks.cleanup_expired_auth_data_task` | diária | `users:cleanup_auth` |

Cada item de boleto/Pix é isolado: falha em um não interrompe a leva. Nenhum
`select_for_update(skip_locked=True)` é usado (MariaDB 10.5).

### 46.4 Healthchecks e logs

- `/health/live/`: processo web vivo.
- `/health/ready/`: MariaDB (`SELECT 1`), cache Redis (set/get) e escrita/leitura
  em `MEDIA_ROOT`; retorna 503 e `degraded` se algo falhar.
- `RequestIDMiddleware` aceita/produz `X-Request-ID`; logs JSON incluem
  `request_id` e mascaram CPF/e-mail.
- Entrypoint registra `GIT_SHA`, aplica `migrate` sob `GET_LOCK` e configura
  timeouts/limites de Gunicorn/Celery.
- PDF inválido não tem fallback silencioso fora de `DEBUG`.

---

## 47. Relatórios, paginação, performance e privacidade (P1-3)

### 47.1 Relatórios financeiro e de auditoria (RN-036)

- Todas as listagens operacionais e relatórios usam paginação de servidor (25/50)
  com busca por protocolo/nome/e-mail e filtros de status/modalidade.
- `ReportService` seleciona, por taxa, o **instrumento efetivamente quitado**
  (`paid`/`manual_confirmed`). Em duplicidade, o mais recente por data efetiva de
  pagamento (`paid_at`/boleto/manual) é o principal, com indicador de
  duplicado/excedente e total efetivamente recebido.
- O relatório exibe status de reembolso, valor devolvido e saldo líquido
  (`total recebido − devoluções executadas`).
- A tabela HTML mascara CPF/conta; CSV/XLSX exportam integralmente e neutralizam
  fórmulas (`=`, `+`, `-`, `@`, tab, CR) em todas as células.
- `?term=all` exige confirmação explícita e aviso de sigilo/PII.
- Toda exportação CSV/XLSX grava `FinancialExportAuditLog` (usuário, formato,
  tipo de relatório, semestre, filtros e `row_count`).
- O relatório de auditoria conta submissões reais e correções em
  `needs_correction`, não revisões por submissão.

### 47.2 Performance e índices

- Índices compostos: `service_applications(term,lifecycle_status,created_at)` e
  `(soft_deleted_at)`; `bank_slip_payment_instruments(bank_status,due_date)`;
  `application_events(application,occurred_at)` e `(event_code,occurred_at)`;
  `dataset_audit_submissions(state,submitted_at)`; `pix_webhook_events(pix_reference)`.
- `select_related`/`prefetch_related` eliminam N+1 em triagens, ficha da
  inscrição, relatórios, `PendingPaymentService` e PDFs.
- `AcademicTerm.current()` e a lista de semestres usam cache Redis
  (`cea:academic_term:*`) invalidado por `post_save`/`post_delete`.
- Regressões de N+1 são cobertas por `assertNumQueries`.

### 47.3 Privacidade, transparência e DSAR (RN-040)

- `/privacidade/` é público (rodapé, cadastro e ficha), com finalidades,
  compartilhamentos institucionais (Senha Única, WSPIX, WS-Boleto, SMTP IME) e
  canal do titular (`cea@ime.usp.br`/Encarregado USP).
- Atendimento DSAR é mediado: a Secretaria corrige dados cadastrais/de contato
  com motivo obrigatório e `ApplicationEvent` (campos alterados + motivo).
- Administrador executa anonimização irreversível via ação na ficha ou
  `manage.py anonymize_subject`. É bloqueada com fluxo ativo, taxa em aberto,
  pagamento em revisão ou devolução pendente.
- A anonimização remove PII da inscrição/usuário (nome, CPF, e-mail, telefone,
  conta bancária) e arquivos pessoais, preservando protocolo, valores contábeis,
  instrumentos e trilha financeira/eventos.
