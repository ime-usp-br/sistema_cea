# ADR-004 — Schema canônico, constraints físicas e dono único de estado

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-3
- **Rastreabilidade:** `RN-011`, `RN-015`, `RN-018`, `RN-028`, `RN-059`,
  `DEC-018`, `AUD-SPEC-054`, `AUD-SPEC-065`, `AUD-SPEC-068`

## Contexto

O schema acumulou estados legados (`submitted`,
`dataset_rejected_pending_resolution`, `rejected_pending_resolution`), campos
sem constraint, protocolo aleatório, semestre vigente implícito e criação de
inscrição sem transação única. A promoção de novo semestre reagendava dados por
signal, escondendo efeitos colaterais.

## Decisão

1. **Estados canônicos físicos:** `CHECK` em `lifecycle_status`,
   `payment_state` e `dataset_audit_state`; data migration saneia valores
   removidos antes das constraints.
2. **Semestre vigente explícito:** `academic_terms.is_current` +
   `current_unique_lock` (um único vigente), `AcademicTerm.current()` com
   fallback cronológico e `set_current()` atômico. O signal de migração
   automática foi removido; a migração é ação explícita em `/semestres/`
   (`RN-006/DEC-018`).
3. **Protocolo `AAMMDDXXX`:** gerado a partir da data local, com 1.000
   combinações por dia, esgotadas em ordem aleatória; criação de inscrição,
   catálogo, anexos, taxa e evento em **uma única transação**.
4. **Constraints financeiras:** `fee_requirements` única por
   `(application, fee_type)` e valores não negativos; `payment_instruments`
   exige `active_unique_fee_token = fee_requirement_id` para `created/active` e
   token nulo nos demais estados; `idempotency_key` única.
5. **Auditoria:** submissão vigente por inscrição (`is_current` +
   `current_unique_lock`), `desidentification_declared`, e `ApplicationEvent`
   com `on_delete=PROTECT` e sem `created_at` (usa `occurred_at`).
6. **Outros:** `pix_webhook_events.processing_state`,
   `bank_slip_payment_instruments.external_cancel_pending`,
   `file_assets.purpose` (7 valores), `notifications.rendered_subject/body` e
   `FinancialExportAuditLog` para exportações.
7. **Dono único de estado:** `ApplicationStateService` valida transições e grava
   a trilha via `record_application_event`; `application.created` também passa
   pela porta única.

## Consequências

- O fluxo legado de resolução de auditoria continua operando, agora sobre
  `awaiting_final_decision` + `dataset_audit_state=rejected`, até o Parecer
  Final Soberano (P0-5).
- A criação de Projeto nasce com auditoria `NULL`; Consulta nasce
  `not_required`. O pagamento da taxa de inscrição move o Projeto para
  `awaiting_dataset_submission` e `awaiting_submission`.
- A janela de Projeto é fail-closed: ausência de datas bloqueia o envio.
- O comando de limpeza E2E remove eventos antes da inscrição (PROTECT).
