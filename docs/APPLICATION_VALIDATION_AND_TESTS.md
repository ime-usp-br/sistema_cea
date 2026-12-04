# ESPECIFICAÇÃO DE VALIDAÇÕES E MATRIZ DE TESTES DE INSCRIÇÃO

## 1. Regras de Validação do Formulário (`apps/applications/forms.py`)

O formulário de inscrição (`ApplicationForm`) deve aplicar estritamente as regras de negócio do CEA na sua etapa de validação (`clean()`):

### 1.1 Regras Gerais (Todas as Modalidades)
- `researcher_name`, `contact_email`, `contact_email_confirmation`, `contact_phone`, `tax_id`, `institution_name` e `term` são obrigatórios.
- **CPF/CNPJ:** obrigatório para candidato sem `codpes` (externo), salvo quando
  marcado `is_foreigner_without_cpf=True` ("Sou estrangeiro(a) e não possuo CPF
  brasileiro"). Candidato com `codpes` (USP) não precisa informar CPF.
  Nesse caso, Pix e boleto são emitidos com o CNPJ institucional do IME-USP
  (`PAYMENT_FOREIGNER_CNPJ`, somente dígitos) e `PAYMENT_FOREIGNER_NAME` como
  pagador PJ.
- **Semestre:** o `term` do POST é ignorado; o servidor usa sempre
  `AcademicTerm.current()` (semestre vigente explícito por `is_current`).
- **Janela de Projeto (fail-closed):** `submission_start_date` e
  `submission_end_date` do semestre vigente são obrigatórias e devem conter a
  data local; ausência de qualquer data bloqueia a inscrição de Projeto.
  Consulta é contínua.
- **Cláusula didática:** o texto da autorização de uso de dados é preservado
  exatamente como aprovado (RN-011) e sua versão é gravada em
  `data_use_authorization_version`.
- `data_use_authorization_accepted` (Autorização de uso de dados para fins didáticos/científicos) **deve ser obrigatoriamente Marcado (True)**.
- `contact_email` e `contact_email_confirmation` devem ser idênticos (o campo de repetição é obrigatório).
- `tax_id` (CPF/CNPJ) e `refund_account_holder_tax_id` devem passar na validação de dígitos verificadores (`validate_br_tax_id`).
- `researcher_name`, `mentor_name` e `refund_account_holder_name` não aceitam números ou símbolos estranhos; o nome do pesquisador deve ser completo (ao menos duas palavras).
- `contact_phone` aceita um ou mais telefones (separados por `,`, `;`, `/` ou ` e `), cada um com DDD + 8 dígitos (fixo) ou DDD + 9 dígitos iniciados por 9 (celular). Quando `has_whatsapp=True`, ao menos um número deve ser celular.

### 1.2 Regras Específicas da Modalidade "Projeto" (`modality == 'project'`)
- **Coleta de dados:** `data_already_collected` deve ser obrigatoriamente `True` ("Sim"). Se for `False` ou não informado, o formulário deve retornar erro: *"Para solicitar assessoria em Projeto é necessário já ter coletado os dados."*
- **Campos Descritivos do Projeto (Itens 1 a 9):** Todos os campos abaixo tornam-se **OBRIGATÓRIOS**:
  - `project_title`
  - `context_summary`
  - `general_objectives`
  - `variables_and_measurements`
  - `contextual_factors`
  - `sampling_and_limitations`
  - `data_management_plan`
  - `expected_results`
  - `expected_support`

### 1.3 Regras Condicionais de Orientador e Declaração
- Se nas seleções do catálogo (`catalog_options`) houver opções de finalidade do projeto (`project_purpose`) equivalentes a **Iniciação Científica** (`undergraduate_research`), **Mestrado** (`master`) ou **Doutorado** (`doctorate`):
  - `mentor_name` torna-se **OBRIGATÓRIO**.
  - `mentor_declaration_accepted` (Declaração de presença do orientador na entrevista) torna-se **OBRIGATÓRIO (True)**.

### 1.4 Regras de Recibo e Dados Bancários de Reembolso
- Se `wants_refund_receipt` for `True`:
  - `refund_receipt_details` é OBRIGATÓRIO.
  - `refund_account_holder_name` é OBRIGATÓRIO.
  - `refund_account_holder_tax_id` é OBRIGATÓRIO (e deve ser CPF/CNPJ válido).
  - `refund_bank_name` é OBRIGATÓRIO.
  - `refund_branch_number` é OBRIGATÓRIO.
  - `refund_bank_account_number` é OBRIGATÓRIO.
  - `refund_bank_account_type` é OBRIGATÓRIO (`checking` ou `savings`).
  - `refund_branch_number` e `refund_bank_account_number` aceitam apenas dígitos (a máscara é removida no servidor).
  - `refund_receipt_details` não pode conter apenas símbolos; `refund_bank_name` deve conter letras.

### 1.5 Regras do Catálogo de Opções (`catalog_options` e textos de "Outro")
- Máximo de 1 opção por categoria (`institutional_tie`, `project_purpose`, `knowledge_area`, `funding_agency`).
- Cada categoria que tiver código `other` selecionado exige seu próprio texto complementar (`catalog_other_text_<categoria>`).
- Se mais de uma categoria tiver "Outro" selecionado, cada uma exibe e exige um campo de texto independente.

### 1.6 Reembolso (serviço)
- O valor solicitado não pode exceder o saldo pago disponível: total efetivamente pago menos reembolsos já solicitados/aprovados/executados.
- Sem pagamento registrado, a solicitação é recusada com mensagem específica (não apenas "excede o valor pago").

---

## 2. Estratégia de Testes Massivos e Combinatórios

Crie/atualize a suíte em `apps/applications/tests/test_application_form.py` e adicione `test_massive_application_combinations.py` utilizando `@pytest.mark.parametrize` do `pytest` para cobrir as seguintes matrizes de teste:

### 2.1 Matriz de Teste da Modalidade e Validações Cruzadas
1. **Projeto Válido Completo:** Com coleta=True, orientador, declaração, autorização, todos os campos de 1 a 9 preenchidos e catálogo válido -> **DEVE PASSAR**.
2. **Projeto Inválido (Dados não coletados):** `modality='project'`, `data_already_collected=False` -> **DEVE FALHAR**.
3. **Projeto Inválido (Falta de campo do projeto):** `modality='project'`, omitindo `context_summary` ou qualquer item de 1 a 9 -> **DEVE FALHAR**.
4. **Projeto Inválido (Iniciação/Mestrado/Doutorado sem orientador/declaração):** Selecionar Doutorado sem `mentor_name` ou sem `mentor_declaration_accepted` -> **DEVE FALHAR**.
5. **Consulta Válida Completa:** `modality='consultation'`, sem exigir campos de projeto 1 a 9, sem exigir coleta=True -> **DEVE PASSAR**.
6. **Consulta sem Autorização de Dados:** `data_use_authorization_accepted=False` -> **DEVE FALHAR**.

### 2.2 Matriz de Dados Bancários / Reembolso
1. `wants_refund_receipt=True` com todos os dados bancários válidos -> **DEVE PASSAR**.
2. `wants_refund_receipt=True` omitindo cada um dos campos bancários individualmente (6 variações) -> **TODAS DEVEM FALHAR**.
3. `wants_refund_receipt=True` com CPF/CNPJ bancário inválido (`111.111.111-11`) -> **DEVE FALHAR**.
4. `wants_refund_receipt=False` com dados bancários vazios -> **DEVE PASSAR**.

### 2.3 Teste de Regressão com Amostragem Representativa
- Crie um teste de integração que simule a submissão de payloads contendo combinações representativas de inscrições para garantir compatibilidade com o histórico processado.

---

## 3. Regras Pós-Submissão (Reformulação 09/11)

Estas regras não pertencem ao formulário, mas à máquina de estados e aos
serviços de domínio; a suíte deve cobri-las explicitamente.

### 3.1 Fluxo acadêmico 09/11
- Projeto pago/isento entra em seleção por levas (`TS-ACAD-001`) e só então em
  `awaiting_dataset_submission`.
- O Parecer Final é soberano e exclusivo do docente (`TS-ACAD-002/003`):
  divergência da auditoria gera `final_decision_divergence_alert` e evento;
  segundo parecer é recusado.
- `approved_as_consultation` encerra submissões vigentes e gera complemento de
  R$ 60,00 de forma idempotente, salvo taxa isenta (`TS-FEE-005`, `DEC-051`).
- Transferência de semestre preserva `lifecycle_status`, `dataset_audit_state`
  e o histórico de auditoria; `transferred` não é destino novo (`TS-ACAD-008`).

### 3.2 Cancelamento e Lixeira
- Candidato só cancela `awaiting_payment` sem pagamento confirmado
  (`TS-ACAD-004`).
- Secretaria cancela inscrições em andamento/aprovadas, cancelando cobranças
  abertas e agendamentos; a inscrição permanece visível como `canceled`.
- Pix tardio em inscrição cancelada não reabre o fluxo: instrumento vira
  `requires_review` e evento `payment.late_in_canceled_or_deleted` é gravado
  (`TS-ACAD-009`).
- Lixeira exige ausência de pagamento confirmado, `requires_review`, devolução
  ativa e Pix válido (`TS-ACAD-005`).

### 3.3 Isenção e devolução
- Isenção é exclusiva da Secretaria/Administrador, com motivo obrigatório e
  sem conflito de interesse (`TS-FEE-010/011`): `amount = 0,00`, sem crédito de
  modalidade e sem saldo reembolsável; boleto aberto é cancelado.
- Reembolso é administrativo e **integral** (`TS-REF-010/011`): devolução
  parcial é recusada com orientação, sem criar `RefundRequest`.
- Pagamento manual registra `received_amount`; valor divergente é recusado
  (`TS-MAN-010`).

### 3.4 Verificação Ativa do Pix
- Webhook é idempotente e registra `processing_state`.
- Eventos pendentes são reprocessados com `?verificar=1` na rotina diária,
  sem duplicar pagamento (`TS-PIX-012`).
- Token inválido, valor divergente e Pix desconhecido são rejeitados ou
  marcados `requires_review` (`TS-PIX-005/007/008`).