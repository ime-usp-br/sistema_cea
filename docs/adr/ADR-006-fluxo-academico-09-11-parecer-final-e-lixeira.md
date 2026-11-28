# ADR-006 — Fluxo acadêmico 09/11, Parecer Final Soberano e Lixeira isolada

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-5

## Contexto

A Reformulação Normativa (RN-025 a RN-033) alterou o processo acadêmico em
relação ao desenho anterior: a auditoria deixou de ser uma etapa sequencial
antes da triagem, a triagem deixou de emitir decisão final, a seleção para
auditoria passou a ser manual e em levas, e a decisão final passou a ser um ato
soberano da Secretaria/Administração. Também foram definidos cancelamento
formal, Lixeira (exclusão lógica sem pagamento confirmado) e transferência de
semestre baseada no estado alcançado.

## Decisão

1. **Novo fluxo do Projeto**
   - `awaiting_payment → awaiting_screening_scheduling` após taxa inicial
     paga/isenta.
   - `screening_completed` leva a `awaiting_audit_selection`.
   - Seleção manual grava `audit_selection_batch` (1..N por semestre) e leva a
     `awaiting_dataset_submission`.
   - Revisão aprovada/rejeitada leva a `awaiting_final_decision`.
2. **Parecer Final Soberano**
   - `FinalDecisionService` é a única porta para
     `approved_as_project`, `approved_as_consultation` e `not_approved`.
   - Exige Secretaria/Administrador, `select_for_update()`, conflito de
     interesse e é imutável.
   - Auditoria não bloqueia o parecer; divergência grava
     `final_decision_divergence_alert=True` e evento
     `application.final_decision_divergence_alert`.
   - A submissão vigente é encerrada em todos os resultados.
3. **Financeiro no parecer**
   - `approved_as_project`: Taxa de Projeto idempotente (R$ 250,00; R$ 190,00 se
     houver crédito válido de R$ 60,00).
   - `approved_as_consultation`: modalidade Consulta e complemento idempotente de
     R$ 60,00 quando a taxa inicial paga foi R$ 80,00, exceto isenção.
   - `not_approved`: cancela agendamentos e cobranças abertas, sem devolução
     automática.
4. **Triagem é feedback**
   - `ProjectScreening` e `ConsultationMeeting` registram apenas feedback e
     agendamento; a decisão de Projeto foi removida da triagem.
   - Consulta ainda decide `approved_as_project` (promoção sem emitir a taxa na
     hora), `approved_as_consultation` ou `not_approved`.
   - Reagendamento/cancelamento bloqueiam eventos concluídos e evitam deadlock
     (sem `skip_locked`, usando `transaction.atomic()` + `select_for_update()`).
5. **Auditoria**
   - `DatasetAuditResolution` e as rotas de resolução/toggle `enable_audit`
     foram aposentadas dos fluxos ativos, permanecendo somente como histórico.
   - Submissão exige desidentificação, extensões permitidas, HTTPS e proteção
     SSRF; fecha a submissão anterior antes de gravar a nova vigente.
6. **Cancelamento, Lixeira e transferência**
   - Cancelamento formal preserva o registro e fecha cobranças/agendamentos;
     candidato só cancela em `awaiting_payment` sem pagamento confirmado.
   - Lixeira usa `soft_deleted_at` e só aceita inscrições sem pagamento
     confirmado, `requires_review`, devolução ativa ou Pix válido.
   - `TermTransferService` é a porta única, bloqueia inscrições encerradas,
     preserva o estágio acadêmico e nunca usa `transferred` como novo destino.
7. **Modalidade**
   - `apps/payments/modality.py` é a porta única de conversão, com limpeza
     simétrica (agendamentos, taxa oposta `is_canceled`, instrumentos,
     submissões) e cálculo pelo total pago em todas as taxas.

## Consequências

- A máquina de estados foi atualizada e `transferred` ficou restrito ao legado.
- `FeeRequirement` ganhou `is_canceled`/`canceled_at`/`cancel_reason` para não
  apagar taxas.
- `ServiceApplication` ganhou os campos `final_decision*`.
- `simulate_journey`, testes, E2E e relatórios foram alinhados à sequência nova.
- Não houve exclusão física de registros; a Lixeira é reversível.

## Alternativas descartadas

- Manter decisão na triagem: viola a soberania do Parecer Final e a RN-030.
- Aprovar automaticamente após auditoria: elimina o controle da Secretaria.
- Excluir fisicamente inscrições da Lixeira: viola retenção e rastreabilidade.
- Usar `skip_locked` no MariaDB 10.5: não suportado de forma confiável.
