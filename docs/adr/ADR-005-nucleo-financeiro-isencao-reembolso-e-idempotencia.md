# ADR-005 — Núcleo financeiro: isenção do CEA, reembolso integral e idempotência

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-4
- **Rastreabilidade:** `RN-028`, `RN-031`, `RN-036`, `DEC-021`, `DEC-024`,
  `AUD-SPEC-076`, `AUD-SPEC-082`

## Contexto

O financeiro permitia reembolso parcial, confirmação manual sem registrar o
valor efetivamente recebido, isenção sem autoridade/justificativa e criação de
instrumento sujeita a duplicidade em retries. A apresentação de situação da
taxa estava duplicada entre telas e relatórios.

## Decisão

1. **Isenção exclusiva do CEA** (`FeeWaiverService`/`FeeWaiver`): autoridade
   `cea`, justificativa obrigatória, percentual (0–100) **ou** valor absoluto
   limitado ao valor base. Incide sobre `base_amount`, preserva
   `adjustment_amount` e atualiza o mesmo registro em reaplicações
   (idempotente). Evento `fee.waiver_applied`.
2. **Reembolso integral (RN-028):** `create_refund_request` exige
   `amount == available`; parcial é recusado. `execute` usa
   `select_for_update`, revalida o status/valor, marca `REFUNDED`, é idempotente
   para reexecução e registra `refund.executed`.
3. **Confirmação manual com valor efetivo:** `received_amount` é registrado em
   `ManualPaymentConfirmation`; valor diferente do total da taxa é recusado
   (menor: cobrança parcial não permitida; maior: exige reembolso integral).
4. **Idempotência de instrumento:** `create_payment_instrument` aceita
   `idempotency_key`; retries com a mesma chave devolvem o mesmo instrumento.
5. **Constante de apresentação única:** `payments.billing.fee_status_label` é a
   fonte do rótulo de situação usado por telas, encontros e relatórios.
6. **Constraint de valor:** `amount = base_amount + adjustment_amount` passa a
   admitir divergência apenas quando `is_waived=True`.

## Consequências

- Reembolsos parciais deixam de existir; a UI/relatórios exibem apenas o valor
  integral disponível.
- O valor isento fica rastreável (autoridade, percentual/valor, justificativa,
  responsável e timestamp) e não quebra a constraint de composição da taxa.
- Testes legados de reembolso parcial foram atualizados (`TS-REF-005b`).
- A cisão em módulos `fees/instruments/manual/refunds/modality` permanece
  incremental; `billing` e `waiver` já são módulos próprios e as APIs públicas
  de `payments.services` foram preservadas.
