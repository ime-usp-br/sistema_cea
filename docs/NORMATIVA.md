# ESPECIFICAÇÃO NORMATIVA VIGENTE — Inscrições CEA

## Cabeçalho de Vigência

- **Último ciclo consolidado:** Ciclo 01
- **Data de consolidação:** 2026-11-29 14:06:53
- **Deliberação de origem deste ciclo:** `docs/auditoria/consolidado/deliberacao-ciclo-01.md`
- **Escopo da reforma deste ciclo:** 25 itens `DOS-xxx` — 15 deliberações de política e negócio e 10 correções técnicas unânimes.
- **Regras ativas:** 3 `INV`, 15 `RGN`, 10 `DTC` e 25 `CTN`.

## 1. Invariantes Canônicas Globais (`INV-001` a `INV-003`)

### INV-001 — Isenção de taxa sempre integral

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A isenção de taxa é sempre integral. Toda taxa isenta tem `amount = 0,00` e `is_waived = True`, sem saldo residual, e todos os consumidores tratam `is_waived` como quitação integral.
- **Gatilhos e pré-condições:** concessão de isenção sobre um `FeeRequirement` ainda não quitado; leitura de `is_waived` por qualquer serviço de cobrança, estado financeiro, agendamento ou relatório.
- **Comportamento obrigatório:** aceitar exclusivamente `amount = 0,00`; registrar motivo, autor e evento de auditoria; cancelar cobranças pendentes da taxa; recalcular o estado financeiro da inscrição após a concessão.
- **Vedações:** conceder isenção percentual; conceder isenção com valor absoluto residual; persistir `is_waived = True` com `amount > 0`; tratar `is_waived` como desconto.
- **DOS de origem:** `DOS-001`
- **Arquivos/componentes afetados:** `apps/payments/waiver.py`; `apps/payments/models.py`; `apps/payments/services.py`; `apps/payments/admin.py`; `apps/payments/urls.py`; restrições de banco sobre `fee_requirements`.

### INV-002 — Reembolso integral e idempotente

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** Todo reembolso é integral sobre o valor efetivamente pago, em parcela única, e a execução repetida da mesma solicitação não produz segunda devolução.
- **Gatilhos e pré-condições:** criação, aprovação, negativa e execução de `RefundRequest`; reprocessamento de solicitação já executada.
- **Comportamento obrigatório:** recusar valor parcial com orientação de integralidade; persistir o resultado da execução de forma idempotente por solicitação; exigir comprovante de devolução; registrar evento de auditoria em cada transição.
- **Vedações:** devolver valor parcial; devolver acima do valor pago; executar duas vezes a mesma solicitação; aprovar e executar a devolução pela mesma conta.
- **DOS de origem:** `DOS-017`
- **Arquivos/componentes afetados:** `apps/payments/models.py` (`RefundRequest`); `apps/payments/services.py` (`RefundRequestService`); `apps/payments/views.py`; `apps/payments/urls.py`.

### INV-003 — Unicidade de instrumento quitado por taxa

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** Cada `FeeRequirement` admite no máximo um `PaymentInstrument` em estado quitado (`paid` ou `manual_confirmed`). Todo valor recebido fora de condição ou em duplicidade é isolado em `requires_review`, com evento e devolução obrigatória.
- **Gatilhos e pré-condições:** confirmação de pagamento por Pix, boleto, confirmação manual ou importação; pagamento recebido após encerramento da inscrição ou cancelamento da taxa.
- **Comportamento obrigatório:** aplicar tratamento uniforme nos três meios de confirmação; detectar o excedente no momento da confirmação; bloquear nova cobrança da mesma taxa enquanto houver instrumento em `requires_review`; registrar evento e encaminhar a devolução.
- **Vedações:** somar múltiplos instrumentos quitados em `paid_amount`; aceitar boleto tardio como `paid`; aceitar pagamento de taxa cancelada; emitir nova cobrança durante revisão aberta.
- **DOS de origem:** `DOS-016`
- **Arquivos/componentes afetados:** `apps/pix/services.py`; `apps/bank_slips/services.py`; `apps/payments/services.py`; `apps/payments/models.py`; `apps/imports/importers.py`.

## 2. Regras Normativas Vigentes (`RGN-001` a `RGN-015`)

### RGN-001 — Autoridade e segregação do Parecer Final

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O Parecer Final soberano é registrado exclusivamente por Secretaria ou Administrador. O docente não registra o Parecer Final. O ator que revisou a submissão de auditoria não pode registrar a decisão da mesma inscrição, salvo exceção nominal registrada e aprovada por superior.
- **Gatilhos e pré-condições:** registro ou alteração do Parecer Final em `FinalDecisionService`.
- **Comportamento obrigatório:** validar papel `SECRETARIAT` ou `ADMIN`; verificar identidade do revisor e do decisor; na exceção, registrar aprovador superior nominal e emitir evento específico de exceção.
- **Vedações:** aceitar docente como autor do Parecer Final; permitir revisão e decisão pelo mesmo ator sem exceção registrada; conceder exceção genérica ou retroativa.
- **DOS de origem:** `DOS-014`
- **Arquivos/componentes afetados:** `apps/applications/final_decision.py`; `apps/audits/services.py`; `apps/users/permissions.py`; interface de decisão final.

### RGN-002 — Escopo de acesso docente sob monitoramento

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O docente mantém acesso global de leitura a inscrições, anexos, submissões, filas e PDFs, condicionado a registro de leitura e monitoramento contínuo. O risco remanescente é formalmente aceito em `RRS-001`.
- **Gatilhos e pré-condições:** qualquer leitura de dados de inscrição por conta com papel `TEACHER`.
- **Comportamento obrigatório:** registrar log de leitura com ator, objeto e instante; manter monitoramento de padrões de enumeração e agregação; preservar a aceitação formal de risco.
- **Vedações:** acesso docente sem registro de leitura; uso dos dados para finalidade distinta da revisão; revogar o monitoramento sem nova deliberação.
- **DOS de origem:** `DOS-015`
- **Arquivos/componentes afetados:** `apps/applications/views.py`; `apps/audits/views.py`; `apps/documents/views.py`; `apps/applications/services.py`; trilha de auditoria de leitura.

### RGN-003 — Operação de concessão de isenção

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A isenção é concedida por tela na ficha da inscrição, exclusiva de Secretaria ou Administrador, com motivo obrigatório, verificação de conflito de interesse e trilha de evento.
- **Gatilhos e pré-condições:** pedido de isenção de taxa por inscrição.
- **Comportamento obrigatório:** exigir motivo textual; impedir concessão por dono ou submissor da inscrição; emitir evento; cancelar cobranças pendentes; atualizar o estado financeiro.
- **Vedações:** conceder isenção por candidato ou docente; conceder sem motivo; operar isenção apenas por Admin Django sem trilha de autorização.
- **DOS de origem:** `DOS-001`
- **Arquivos/componentes afetados:** `apps/payments/waiver.py`; `apps/payments/urls.py`; `apps/payments/admin.py`; templates da ficha de inscrição; `apps/payments/services.py`.

### RGN-004 — Elegibilidade, negativa e segregação do reembolso

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O candidato pode solicitar reembolso somente em `not_approved`, `canceled` ou em excesso comprovado. A Secretaria aprova ou nega com registro e comprovante, e a execução exige segundo aprovador distinto do solicitante.
- **Gatilhos e pré-condições:** solicitação, aprovação, negativa ou execução de reembolso.
- **Comportamento obrigatório:** validar o estado da inscrição antes de aceitar a solicitação; registrar a negativa com fundamento; anexar comprovante de devolução; exigir aprovador distinto na execução.
- **Vedações:** aceitar solicitação em qualquer estado; negar sem registro; executar sem comprovante; aprovar e executar pela mesma conta.
- **DOS de origem:** `DOS-017`
- **Arquivos/componentes afetados:** `apps/payments/views.py`; `apps/payments/services.py`; `apps/payments/models.py`; `apps/payments/urls.py`; `apps/applications/cancellation.py`.

### RGN-005 — Tratamento de pagamentos tardios, cancelados e duplicados

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** Todo pagamento tardio, de taxa cancelada ou em duplicidade é classificado em `requires_review`, com evento e devolução obrigatória, e bloqueia nova cobrança da mesma taxa enquanto a revisão estiver aberta.
- **Gatilhos e pré-condições:** confirmação de pagamento após encerramento, após cancelamento da taxa ou sobre taxa com instrumento já quitado.
- **Comportamento obrigatório:** aplicar o mesmo tratamento a Pix, boleto e confirmação manual; detectar o excedente na confirmação; registrar evento de revisão; bloquear nova cobrança até a conclusão da revisão.
- **Vedações:** aceitar boleto tardio como `paid`; aceitar pagamento de taxa cancelada; permitir nova cobrança enquanto a revisão estiver aberta; absorver o excedente sem devolução.
- **DOS de origem:** `DOS-016`
- **Arquivos/componentes afetados:** `apps/pix/services.py`; `apps/bank_slips/services.py`; `apps/payments/services.py`; `apps/payments/models.py`.

### RGN-006 — Semântica de aprovação, Taxa de Projeto e conversão de modalidade

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A decisão acadêmica é registrada em campo próprio, separada de `lifecycle_status`. A aprovação como Projeto emite a Taxa de Projeto uma única vez. A cobrança inicial corresponde a uma única taxa no valor da modalidade atual, com complemento calculado apenas sobre o valor efetivamente pago.
- **Gatilhos e pré-condições:** registro de Parecer Final; aprovação como Projeto; conversão entre Projeto e Consulta.
- **Comportamento obrigatório:** persistir a decisão acadêmica de forma distinta do estado do ciclo de vida; emitir a Taxa de Projeto pendente sem bloquear a decisão acadêmica; impedir duplicidade da taxa inicial; cobrar complemento somente sobre a diferença devida.
- **Vedações:** usar `lifecycle_status` para representar quitação; cobrar duas taxas iniciais na mesma transição; cobrar complemento sobre valor não pago; reter candidato academicamente aprovado por inadimplência.
- **DOS de origem:** `DOS-018`
- **Arquivos/componentes afetados:** `apps/applications/final_decision.py`; `apps/payments/services.py`; `apps/payments/modality.py`; `apps/payments/models.py`.

### RGN-007 — Vigência de semestre, janelas, levas e prazos de auditoria

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O semestre vigente é o cronologicamente mais recente, salvo escolha manual registrada com alerta. A janela de inscrição é validada no serviço. A leva reinicia a cada semestre. O prazo de auditoria admite prorrogação manual registrada com alerta.
- **Gatilhos e pré-condições:** criação de inscrição; seleção em levas; convocação para envio de dados; expiração de prazo.
- **Comportamento obrigatório:** derivar o semestre vigente do mais recente; validar a janela no serviço de criação; calcular a leva como `Max(audit_selection_batch)` por semestre; registrar prorrogação com fundamento e alerta.
- **Vedações:** marcar como vigente semestre que não seja o mais recente sem registro; herdar leva entre semestres; prorrogar prazo de forma informal.
- **DOS de origem:** `DOS-022`
- **Arquivos/componentes afetados:** `apps/terms/models.py`; `apps/audits/services.py`; `apps/applications/services.py`; `apps/applications/forms.py`.

### RGN-008 — Fundamentação, retificação e relatório de auditoria

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** Toda decisão de auditoria exige justificativa, e toda divergência em relação à auditoria exige ciência registrada. Revisão equivocada é corrigida por revisão corretiva que preserva a anterior. O relatório apresenta decisão final e divergência sob controle de acesso com log de exportação.
- **Gatilhos e pré-condições:** revisão de submissão; registro de Parecer; geração ou exportação de relatório.
- **Comportamento obrigatório:** exigir justificativa na revisão e no Parecer; validar a ciência de divergência; criar revisão corretiva sem apagar a anterior; ler `final_decision` no relatório; aplicar controle de acesso e registrar exportação; marcar o fluxo legado como somente leitura.
- **Vedações:** registrar decisão sem justificativa; editar destrutivamente a revisão anterior; exportar relatório sem controle de acesso ou sem log; manter tela ou modelo legado em operação.
- **DOS de origem:** `DOS-023`
- **Arquivos/componentes afetados:** `apps/audits/forms.py`; `apps/audits/models.py`; `apps/audits/services.py`; `apps/applications/forms.py`; `apps/reports/services.py`.

### RGN-009 — Notificações obrigatórias e política de reenvio

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** Notificações de decisão e de cobrança são obrigatórias e sujeitas a retry com teto. As demais notificações são best-effort. O catálogo de eventos obrigatórios é explícito e versionado.
- **Gatilhos e pré-condições:** geração de notificação por evento de decisão, cobrança ou informação.
- **Comportamento obrigatório:** reenviar notificações obrigatórias com backoff e teto; emitir alerta operacional em falha definitiva; consultar o catálogo para classificar o evento.
- **Vedações:** falha silenciosa em notificação de decisão ou cobrança; classificação implícita de evento obrigatório; retry sem teto.
- **DOS de origem:** `DOS-024`
- **Arquivos/componentes afetados:** `apps/notifications/tasks.py`; `apps/notifications/services.py`; `apps/notifications/models.py`; catálogo de eventos.

### RGN-010 — Atomicidade e fidelidade da importação legada

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A importação legada é atômica por inscrição, falha explicitamente em taxa desconhecida e importa o histórico de auditoria e a decisão final.
- **Gatilhos e pré-condições:** execução de `import_legacy_data` ou `import_legacy_sql`.
- **Comportamento obrigatório:** abrir transação por inscrição; aplicar rollback integral em falha; interromper o registro em taxa desconhecida; importar `dataset_audit_*` e `final_decision`.
- **Vedações:** gravar registros parciais; mapear taxa desconhecida para `application_fee`; omitir o histórico acadêmico importado.
- **DOS de origem:** `DOS-021`
- **Arquivos/componentes afetados:** `apps/imports/importers.py`; `apps/imports/sql_dump.py`; `apps/imports/services.py`; `docs/IMPORTACAO_DADOS_LEGADOS.md`.

### RGN-011 — Postura de segurança institucional de ambientes e administradores

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** DEV e HOMOLOG podem ser publicados em domínio público somente com dados sintéticos. A sessão de 14 dias é mantida e compensada por monitoramento. Alterações de `ADMIN_CODPES` exigem segundo fator de aprovação.
- **Gatilhos e pré-condições:** publicação de ambiente; carga de dados em ambiente não produtivo; alteração de `ADMIN_CODPES`; login administrativo.
- **Comportamento obrigatório:** impedir dados reais em ambiente público; manter monitoramento de acesso e abuso; exigir segundo fator na alteração de administradores; registrar a aprovação.
- **Vedações:** inserir dados reais em ambiente público; promover superusuário por simples presença em `ADMIN_CODPES` sem segundo fator; manter sessão privilegiada sem monitoramento.
- **DOS de origem:** `DOS-025`
- **Arquivos/componentes afetados:** `docs/deploy/README.md`; `.env.example`; `core/settings.py`; `apps/users/backends.py`; `apps/users/factories.py`; NPM e Portainer.

### RGN-012 — Base legal e transparência do uso didático

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A autorização para uso didático e científico permanece obrigatória para concluir a inscrição, sustentada por base legal distinta do consentimento e acompanhada de transparência reforçada no formulário e no Aviso de Privacidade.
- **Gatilhos e pré-condições:** submissão de inscrição que exija a autorização de uso didático.
- **Comportamento obrigatório:** registrar versão e hash do texto aceito; declarar a base legal aplicada; descrever a finalidade e o compartilhamento no Aviso de Privacidade.
- **Vedações:** tratar a autorização obrigatória como consentimento livre; omitir a finalidade didática do Aviso; manter versão fixa sem registro de proveniência.
- **DOS de origem:** `DOS-026`
- **Arquivos/componentes afetados:** `apps/applications/forms.py`; `apps/applications/views.py`; `templates/base/privacy.html`; registro de consentimento.

### RGN-013 — Dados de pesquisa, subprocessadores e DPIA/ROPA

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O envio de dataset admite hosts externos somente de allowlist aprovada, com DPA vigente e varredura de conteúdo. O risco é formalmente aceito em `RRS-004` e sujeito a avaliação externa. Subprocessadores são inventariados com DPA e a avaliação DPIA/ROPA é mantida.
- **Gatilhos e pré-condições:** envio de dataset a host externo; contratação ou alteração de subprocessador.
- **Comportamento obrigatório:** validar o host contra a allowlist; manter DPA vigente; executar varredura; manter inventário de subprocessadores e DPIA/ROPA.
- **Vedações:** aceitar qualquer host HTTPS; enviar dados sem DPA; ampliar allowlist sem avaliação; operar sem inventário de subprocessadores.
- **DOS de origem:** `DOS-027`
- **Arquivos/componentes afetados:** `apps/audits/forms.py`; `apps/audits/services.py`; `apps/pix/services.py`; `apps/bank_slips/services.py`; `templates/base/privacy.html`; ROPA/DPIA.

### RGN-014 — Nível de acessibilidade, idioma e terminologia

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** O nível de conformidade exigido é WCAG 2.1/2.2 AA. O produto é pt-BR único documentado. Ações destrutivas usam vocabulário único definido em glossário.
- **Gatilhos e pré-condições:** desenvolvimento ou alteração de qualquer tela, formulário, tabela ou mensagem.
- **Comportamento obrigatório:** atender WCAG 2.1/2.2 AA; manter a interface em pt-BR; aplicar o glossário único a ações destrutivas.
- **Vedações:** publicar fluxo abaixo de AA; introduzir multilíngue sem deliberação; usar rótulos distintos para a mesma ação destrutiva.
- **DOS de origem:** `DOS-028`
- **Arquivos/componentes afetados:** `templates`; `apps/applications/forms.py`; `apps/base/static/base/css/base.css`; glossário de interface.

### RGN-015 — Retenção, pseudonimização e atendimento a direitos

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Enunciado normativo:** A retenção contábil é separada da retenção de PII. A pseudonimização é reversível somente sob custódia de chave. O atendimento a direitos do titular é mediado por pessoa designada, com registro. A retenção integral mantém acesso restrito.
- **Gatilhos e pré-condições:** expurgo por categoria; anonimização ou pseudonimização; solicitação de titular (DSAR); retenção de payload de webhook.
- **Comportamento obrigatório:** separar bases de retenção contábil e de PII; custodiar a chave de reidentificação; registrar a mediação humana do DSAR; restringir acesso aos dados retidos.
- **Vedações:** anonimização que elimine lastro contábil; reidentificação fora da custódia de chave; atendimento de DSAR sem registro; retenção de PII sem prazo ou base legal.
- **DOS de origem:** `DOS-010`
- **Arquivos/componentes afetados:** `apps/applications/privacy.py`; `apps/notifications/models.py`; `apps/pix/models.py`; `apps/imports/models.py`; `docs/ARCHITECTURE.md`; `docs/DATABASE_SCHEMA.md`.

## 3. Diretrizes Técnicas e Arquiteturais Invariantes (`DTC-001` a `DTC-010`)

### DTC-001 — Execução de reembolso com confirmação e tratamento de erro na interface

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** A execução de reembolso exige confirmação explícita com resumo de valor e protocolo; o valor é integral, fixo e somente leitura na interface; a chamada a `execute` é envolvida em `try/except PaymentDomainError` com mensagem no local da ação.
- **Justificativa:** a ação é financeira e irreversível; o fluxo atual executa por clique único, aceita valor livre e propaga `PaymentDomainError` como erro 500 (`DOS-012`, `IUX-001`, `DVU-001`, `IUX-010`).
- **Vedações:** executar sem confirmação; permitir valor editável; propagar exceção de domínio sem mensagem ao operador.
- **DOS de origem:** `DOS-012`
- **Arquivos/componentes afetados:** `templates/payments/refund_request_list.html`; `apps/payments/views.py`; `apps/payments/forms.py`; `RefundRequestService`.

### DTC-002 — Eliminação de PII real do diretório de trabalho `tmp/`

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Remover os artefatos de `tmp/` que contenham PII real, limpar backups e cópias locais e registrar a eliminação. Os artefatos não podem ser versionados.
- **Justificativa:** `tmp/legacy_converted.json`, `tmp/cea_20260925_1000.sql` e `tmp/ficha-real-teste.pdf` contêm dados pessoais reais fora de ambiente produtivo (`DOS-013`, `PRV-009`).
- **Vedações:** manter, copiar ou versionar os artefatos; tratar o `.gitignore` como controle suficiente de eliminação.
- **DOS de origem:** `DOS-013`
- **Arquivos/componentes afetados:** `tmp/legacy_converted.json`; `tmp/cea_20260925_1000.sql`; `tmp/ficha-real-teste.pdf`; registro de eliminação.

### DTC-003 — Semântica de formulários, associação de erros e nomes acessíveis

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Adotar partial único de campo com erros associados por `aria-invalid` e `aria-describedby` e resumo de erros com foco; usar `<fieldset>` e `<legend>` em grupos de opções; nomear o filtro de semestre nas listagens; adicionar `autocomplete`; corrigir a hierarquia de títulos; remover códigos `RN-*` e `str(exc)` das mensagens.
- **Justificativa:** vinte templates usam `form.as_p` sem associação de erros; grupos de rádio usam `<label for="">`; o filtro de semestre não tem nome acessível (`DOS-032`, `IUX-002`, `IUX-003`, `IUX-006`, `IUX-007`, `IUX-009`, `IUX-013`, `IUX-017`, `DVU-002`).
- **Vedações:** renderizar formulário com `as_p` sem associação de erro; usar `<label for="">` em grupos; expor texto interno de exceção ao usuário.
- **DOS de origem:** `DOS-032`
- **Arquivos/componentes afetados:** `templates/applications/_form_field.html`; vinte templates com `form.as_p`; listagens operacionais; `templates/registration/login.html`.

### DTC-004 — Semântica de tabelas e rolagem focável

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Toda tabela deve ter `<caption>` e cabeçalhos com `scope="col"`. O contêiner `.table-responsive` deve ser focável com `tabindex="0"`, `role="region"` e rótulo acessível.
- **Justificativa:** vinte e oito tabelas em vinte templates não têm `caption` nem `scope`, e o contêiner de rolagem não recebe foco nem papel de região (`DOS-033`, `IUX-005`).
- **Vedações:** publicar tabela sem `caption`; usar rolagem horizontal sem elemento focável.
- **DOS de origem:** `DOS-033`
- **Arquivos/componentes afetados:** vinte templates de tabela; `apps/base/static/base/css/base.css`.

### DTC-005 — Formato canônico de `DateInput(type=date)`

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Todo `DateInput` com `type="date"` deve declarar `format="%Y-%m-%d"`, com teste de edição em pt-BR que preserve a data existente.
- **Justificativa:** em pt-BR, `DATE_INPUT_FORMATS[0]` é `%d/%m/%Y`, de modo que o navegador rejeita o valor e a data existente aparece vazia na edição (`DOS-034`, `IUX-004`, `IUX-015`).
- **Vedações:** usar `DateInput(type=date)` sem formato ISO; aceitar perda silenciosa de data na edição.
- **DOS de origem:** `DOS-034`
- **Arquivos/componentes afetados:** `apps/terms/forms.py`; `templates/terms/term_form.html`; `core/settings.py`.

### DTC-006 — Instrumentação de testes com descoberta Unicode e asserção real de isenção

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** O regex de descoberta de testes deve cobrir identificadores Unicode e incluir os testes não-ASCII no inventário. O teste de isenção deve chamar o serviço real e verificar `amount = 0,00`, o evento e o cancelamento das cobranças.
- **Justificativa:** o regex ASCII omite testes com acento no nome e a asserção atual grava `is_waived` diretamente, mantendo `amount = 140,00` (`DOS-035`, `QLD-002`, `QLD-013`, `TFR-003`).
- **Vedações:** manter descoberta restrita a ASCII; validar isenção por atribuição direta no teste; aceitar teste tautológico como cobertura.
- **DOS de origem:** `DOS-035`
- **Arquivos/componentes afetados:** `scripts/gen_test_traceability.py`; `scripts/gen_test_inventory.py`; `apps/base/tests.py`; `apps/payments/tests.py`.

### DTC-007 — Correção da deriva documental

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Os documentos normativos e de operação devem refletir apps, serviços, tabelas, índices, gates e URLs efetivamente existentes, e não podem descrever classes ou fluxos inexistentes.
- **Justificativa:** `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `README.md` e `COBERTURA_POR_RISCO.md` descrevem apps, classes, tabelas e índices ausentes, além do fluxo antigo (`DOS-036`, `ARQ-015`, `IDD-012`, `CTD-008`).
- **Vedações:** manter descrição de componente inexistente; documentar fluxo aposentado; declarar gate ou índice não implementado.
- **DOS de origem:** `DOS-036`
- **Arquivos/componentes afetados:** `docs/ARCHITECTURE.md`; `docs/DATABASE_SCHEMA.md`; `docs/COBERTURA_POR_RISCO.md`; `README.md`; `docs/deploy/README.md`.

### DTC-008 — Higiene de configuração, empacotamento e containers

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Propagar os parâmetros de runtime no Compose; corrigir `MEDIA_ROOT` do E2E; substituir `STATICFILES_STORAGE` por `STORAGES`; corrigir o README local; remover variáveis órfãs; declarar `mem_limit`, `pids_limit`, `cap_drop` e `no-new-privileges`; fixar revisão de imagem e adicionar scan e SBOM.
- **Justificativa:** parâmetros de runtime não chegam ao container, o E2E usa `MEDIA_ROOT` fixo, o setting de estáticos foi removido no Django 5.1 e não há limites de recurso nem proveniência fixada (`DOS-037`, `OPR-008`, `OPR-009`, `OPR-010`, `OPR-019`, `OPR-020`, `OPR-022`, `OPR-023`, `DEP-008`, `DEP-010`, `DEP-012`).
- **Vedações:** publicar container sem limites de recurso; usar `STATICFILES_STORAGE`; manter variável órfã; referenciar imagem por tag móvel.
- **DOS de origem:** `DOS-037`
- **Arquivos/componentes afetados:** `docker-compose.yml`; `docker/entrypoint.sh`; `.env.example`; `docker/Dockerfile`; `Makefile`.

### DTC-009 — Validação server-side da ciência de divergência

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** O formulário e a view devem validar `acknowledge_divergence` e impedir o registro do Parecer Final sem ciência quando houver divergência em relação à auditoria, mantendo o alerta e o evento.
- **Justificativa:** o checkbox de ciência não é validado, permitindo decisão divergente sem registro de ciência (`DOS-038`, `DVU-002`, `CTD-005` de interface).
- **Vedações:** aceitar Parecer divergente sem ciência; confiar apenas na validação do cliente; suprimir o alerta ou o evento.
- **DOS de origem:** `DOS-038`
- **Arquivos/componentes afetados:** `apps/payments/forms.py`; `apps/applications/views.py`; `apps/applications/final_decision.py`.

### DTC-010 — Validação de autenticação, webhook e segredos

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Diretriz:** Validar `next` com `url_has_allowed_host_and_scheme`, rejeitando `//`, `\` e URL absoluta; validar `X-Token` antes de ler e persistir o webhook, com limite de corpo e de campos; montar o link de redefinição com `APP_URL`; aplicar `chmod 600` ao `.env`; filtrar o esquema de links importados.
- **Justificativa:** `next` aceita redirecionamento externo, o webhook lê e persiste antes de autenticar, o reset usa `domain` e links importados aceitam esquema arbitrário (`DOS-039`, `SEG-004`, `SEG-005`, `SEG-010`, `SEG-014`, `ABU-005`, `CTR-012`).
- **Vedações:** redirecionar para host externo a partir de `next`; persistir payload de webhook antes da autenticação; montar link absoluto por `domain`; aceitar link importado com esquema não permitido.
- **DOS de origem:** `DOS-039`
- **Arquivos/componentes afetados:** `apps/users/senhaunica.py`; `apps/pix/views.py`; `templates/registration/password_reset_email.html`; `templates/applications/application_detail.html`; permissões do `.env`.

## 4. Casos de Teste Normativos Obrigatórios (`CTN-001` a `CTN-025`)

### CTN-001 — Isenção parcial é recusada e a integral zera a taxa

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `INV-001`
- **Dado:** uma inscrição com `FeeRequirement` de R$ 140,00 em aberto.
- **Quando:** a Secretaria tenta conceder isenção de 50% e, em seguida, concede isenção integral com motivo.
- **Então:** a tentativa parcial é recusada; a isenção integral persiste `is_waived = True` e `amount = 0,00`, com evento e cobranças canceladas.

### CTN-002 — Reembolso parcial é recusado e a execução é idempotente

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `INV-002`
- **Dado:** uma solicitação de reembolso aprovada sobre pagamento de R$ 140,00.
- **Quando:** o operador tenta executar R$ 70,00 e, depois, executa a solicitação integral duas vezes.
- **Então:** o valor parcial é recusado; a primeira execução devolve R$ 140,00 e a segunda não produz nova devolução.

### CTN-003 — Segundo pagamento quitado é isolado em revisão

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `INV-003`
- **Dado:** uma `FeeRequirement` já quitada por um instrumento `paid`.
- **Quando:** chega a confirmação de um segundo instrumento para a mesma taxa.
- **Então:** o segundo instrumento é classificado em `requires_review`, com evento e devolução obrigatória, e `paid_amount` permanece igual ao valor da taxa.

### CTN-004 — Docente não registra Parecer e revisor não decide

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-001`
- **Dado:** uma inscrição com auditoria revisada por um usuário da Secretaria.
- **Quando:** uma conta `TEACHER` tenta registrar o Parecer Final e, depois, o mesmo revisor tenta registrá-lo.
- **Então:** ambas as tentativas são recusadas; o registro só ocorre por outro usuário da Secretaria ou Administrador, ou por exceção nominal aprovada e registrada.

### CTN-005 — Leitura docente é registrada

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-002`
- **Dado:** uma conta `TEACHER` e uma inscrição de outro candidato.
- **Quando:** o docente abre a inscrição e o PDF correspondente.
- **Então:** cada leitura é autorizada e gera registro com ator, objeto e instante, e o monitoramento permanece ativo.

### CTN-006 — Isenção exige autoridade, motivo e ausência de conflito

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-003`
- **Dado:** uma inscrição com taxa em aberto.
- **Quando:** o candidato tenta conceder isenção; a Secretaria tenta conceder sem motivo; a Secretaria concede com motivo e sem conflito.
- **Então:** as duas primeiras tentativas são recusadas; a terceira é aceita com evento, cancelamento das cobranças e atualização do estado financeiro.

### CTN-007 — Reembolso fora de estado elegível é recusado

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-004`
- **Dado:** uma inscrição em `awaiting_final_decision` com pagamento confirmado.
- **Quando:** o candidato solicita reembolso.
- **Então:** a solicitação é recusada; a negativa só pode ser registrada pela Secretaria com fundamento, e a execução exige comprovante e aprovador distinto.

### CTN-008 — Pagamento de taxa cancelada vai para revisão

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-005`
- **Dado:** uma taxa cancelada e sem instrumento quitado.
- **Quando:** chega confirmação de Pix, boleto ou confirmação manual para essa taxa.
- **Então:** o instrumento é classificado em `requires_review`, com evento e devolução obrigatória, e nova cobrança da mesma taxa é bloqueada.

### CTN-009 — Taxa de Projeto é emitida uma vez

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-006`
- **Dado:** uma inscrição de Consulta com taxa inicial paga.
- **Quando:** a Secretaria registra aprovação como Projeto.
- **Então:** a decisão acadêmica é registrada em campo próprio, uma única Taxa de Projeto é emitida e nenhuma segunda taxa inicial é criada.

### CTN-010 — Semestre vigente, janela e leva

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-007`
- **Dado:** dois semestres cadastrados e uma leva concluída no semestre anterior.
- **Quando:** cria-se inscrição fora da janela e, depois, dentro da janela do semestre mais recente.
- **Então:** a criação fora da janela é recusada; a criação válida usa o semestre mais recente e a leva inicia em 1 no novo semestre.

### CTN-011 — Divergência sem ciência impede o Parecer

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-008`
- **Dado:** uma auditoria cujo resultado diverge do Parecer pretendido.
- **Quando:** a Secretaria tenta registrar o Parecer sem justificativa e sem ciência da divergência.
- **Então:** o registro é bloqueado, com erro associado ao campo e sem criação de `final_decision`.

### CTN-012 — Notificação obrigatória falha e é reenviada

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-009`
- **Dado:** um evento de decisão classificado como obrigatório no catálogo.
- **Quando:** o envio falha de forma transitória.
- **Então:** a notificação é reenviada com backoff e teto; falha definitiva gera alerta operacional e não encerra silenciosamente.

### CTN-013 — Importação legada atômica por inscrição

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-010`
- **Dado:** um registro legado com taxa desconhecida.
- **Quando:** a importação processa esse registro.
- **Então:** nenhuma entidade do registro é persistida, o erro é reportado e os registros seguintes permanecem íntegros; registros válidos importam auditoria e decisão final.

### CTN-014 — Ambiente público contém apenas dados sintéticos

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-011`
- **Dado:** um ambiente DEV ou HOMOLOG publicado em domínio público.
- **Quando:** verifica-se a origem dos dados e a alteração de `ADMIN_CODPES`.
- **Então:** não há dados reais; a alteração de administradores exige segundo fator de aprovação e fica registrada; o monitoramento de acesso está ativo.

### CTN-015 — Uso didático com base legal distinta e transparência

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-012`
- **Dado:** o formulário de inscrição e o Aviso de Privacidade.
- **Quando:** o candidato conclui a inscrição.
- **Então:** a autorização de uso didático é exigida, a versão e o hash do texto ficam registrados e o Aviso declara a finalidade e a base legal distinta do consentimento.

### CTN-016 — Host de dataset fora da allowlist é recusado

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-013`
- **Dado:** uma submissão de dataset com URL de host não listado.
- **Quando:** o candidato envia os dados.
- **Então:** o envio é recusado; host da allowlist exige DPA vigente e passa por varredura; o inventário de subprocessadores e a DPIA/ROPA permanecem registrados.

### CTN-017 — Ação destrutiva usa o glossário único

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-014`
- **Dado:** uma tela com ação de exclusão lógica, cancelamento formal e envio à Lixeira.
- **Quando:** a tela é auditada contra o glossário.
- **Então:** cada ação usa o rótulo único do glossário, a interface está em pt-BR e o fluxo atende WCAG 2.1/2.2 AA.

### CTN-018 — Retenção contábil separada da PII

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `RGN-015`
- **Dado:** uma inscrição com dados contábeis e PII associada.
- **Quando:** executa-se o expurgo por categoria e uma reidentificação autorizada.
- **Então:** o lastro contábil é preservado, a PII é pseudonimizada sob custódia de chave, o DSAR é mediado com registro e o acesso permanece restrito.

### CTN-019 — Reembolso exige confirmação e trata erro de domínio

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-001`
- **Dado:** uma solicitação de reembolso pendente de execução na interface.
- **Quando:** o operador aciona “Executar” e o serviço lança `PaymentDomainError`.
- **Então:** a confirmação exibe valor e protocolo, o valor é somente leitura e a mensagem de erro é exibida no local, sem erro 500.

### CTN-020 — Data existente permanece na edição

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-005`
- **Dado:** um período letivo com datas cadastradas.
- **Quando:** o formulário de edição é aberto em pt-BR.
- **Então:** os campos renderizam `aaaa-mm-dd` e as datas existentes permanecem preenchidas sem redigitação.

### CTN-021 — Parecer divergente sem ciência é bloqueado no servidor

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-009`
- **Dado:** uma submissão com divergência em relação ao Parecer pretendido.
- **Quando:** a requisição envia o Parecer sem `acknowledge_divergence`.
- **Então:** o servidor recusa o registro, mantém o alerta e não cria `final_decision`.

### CTN-022 — Inventário cobre testes Unicode e isenção real

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-006`
- **Dado:** a suíte com testes de nome não-ASCII e o teste de isenção.
- **Quando:** o inventário e a rastreabilidade são gerados e o teste de isenção é executado.
- **Então:** os testes não-ASCII constam do inventário e o teste chama `FeeWaiverService`, verificando `amount = 0,00`, evento e cancelamento de cobranças.

### CTN-023 — Erros de formulário são associados ao campo

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-003`
- **Dado:** um formulário com erro de validação e um grupo de opções.
- **Quando:** a página é renderizada após submissão inválida.
- **Então:** o campo recebe `aria-invalid` e `aria-describedby`, o resumo de erros recebe foco e o grupo usa `<fieldset>` com `<legend>`.

### CTN-024 — Tabela tem caption, scope e rolagem focável

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-004`
- **Dado:** uma listagem operacional com tabela em tela estreita.
- **Quando:** a página é renderizada e percorrida por teclado.
- **Então:** a tabela tem `<caption>` e `scope="col"`, e o contêiner de rolagem é focável com `role="region"` e rótulo.

### CTN-025 — Redirecionamento e webhook são rejeitados antes do efeito

- **Vigência:** Ativa (Criada no Ciclo 01)
- **Vinculação:** `DTC-010`
- **Dado:** uma requisição de login com `next=//host-externo` e uma requisição de webhook sem `X-Token`.
- **Quando:** ambas são processadas.
- **Então:** o redirecionamento externo é rejeitado e o webhook é recusado antes de ler ou persistir o payload.

## 5. Riscos Residuais Ativos (`RRS-001` a `RRS-005`)

### RRS-001 — Exposição global de PII e dados de pesquisa a docentes

- **Vigência:** Ativa (Aceito no Ciclo 01)
- **Risco:** contas `TEACHER` mantêm leitura global de inscrições, anexos, submissões, filas e PDFs, incluindo PII e dados de pesquisa, sem designação por atribuição.
- **Motivo da aceitação:** decisão `[C]` de `DOS-015` — acesso global com monitoramento e aceitação formal de risco, tomada em 2026-11-29 13:26:13 pelo Decisor do Ciclo 01.
- **Mitigação remanescente:** registro de leitura, monitoramento de enumeração e agregação, e revisão do risco no próximo ciclo.
- **DOS de origem:** `DOS-015`

### RRS-002 — Ambientes públicos com sessão longa e sem MFA

- **Vigência:** Ativa (Aceito no Ciclo 01)
- **Risco:** DEV e HOMOLOG permanecem publicados em domínio público, com sessão de 14 dias e sem MFA ou step-up local para exportação de PII e reembolso.
- **Motivo da aceitação:** decisão `[C]` de `DOS-025` — ambiente público sem dados reais, sessão mantida e compensada por monitoramento, com segundo fator na configuração de administradores; tomada em 2026-11-29 13:38:58.
- **Mitigação remanescente:** proibição de dados reais, monitoramento de acesso e abuso, e segundo fator de aprovação para `ADMIN_CODPES`.
- **DOS de origem:** `DOS-025`

### RRS-003 — Consentimento didático obrigatório com base legal distinta

- **Vigência:** Ativa (Aceito no Ciclo 01)
- **Risco:** a autorização para uso didático permanece condição para concluir a inscrição, sem opt-in separado nem revogação pelo titular.
- **Motivo da aceitação:** decisão `[C]` de `DOS-026` — manter obrigatório com base legal distinta e transparência reforçada; tomada em 2026-11-29 13:39:35.
- **Mitigação remanescente:** declaração expressa da base legal, registro de versão e hash do texto e transparência reforçada no Aviso.
- **DOS de origem:** `DOS-026`

### RRS-004 — Dados de pesquisa em hosts externos aprovados

- **Vigência:** Ativa (Aceito no Ciclo 01)
- **Risco:** datasets podem ser enviados a hosts externos da allowlist, mantendo superfície de exposição e dependência de terceiros.
- **Motivo da aceitação:** decisão `[C]` de `DOS-027` — manter links externos com allowlist, DPA e varredura, registrar risco aceito e realizar avaliação externa; tomada em 2026-11-29 13:40:42.
- **Mitigação remanescente:** allowlist aprovada, DPA vigente, varredura de conteúdo, inventário de subprocessadores e avaliação externa.
- **DOS de origem:** `DOS-027`

### RRS-005 — Retenção de PII com pseudonimização reversível

- **Vigência:** Ativa (Aceito no Ciclo 01)
- **Risco:** a PII permanece retida com pseudonimização reversível sob custódia de chave, em vez de anonimização ou expurgo por prazo.
- **Motivo da aceitação:** decisão `[B]` de `DOS-010` — separar retenção contábil de PII, pseudonimização reversível sob custódia, mediação humana documentada e retenção integral com acesso restrito; tomada em 2026-11-29 13:43:55.
- **Mitigação remanescente:** custódia de chave, acesso restrito, registro da mediação humana e separação entre lastro contábil e PII.
- **DOS de origem:** `DOS-010`
