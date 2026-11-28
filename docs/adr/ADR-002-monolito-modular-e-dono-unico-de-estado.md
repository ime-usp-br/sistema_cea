# ADR-002 — Monolito modular e dono único de estado

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-1 (fundação; implementação detalhada em P0-3/P0-5)
- **Rastreabilidade:** `DEC-001`, `DEC-002`, `DEC-017`–`DEC-019`,
  `DEC-TEC-001`, `T-01.2`, `T-01.4`

## Contexto

O código legado e a primeira versão Django acumularam lógica de transição de
estado espalhada por views, signals, admin e comandos. Cada ponto que grava
`lifecycle_status`, `payment_state` ou `dataset_audit_state` diretamente é uma
porta para inconsistência: estados inventados, transições indevidas e trilhas
de auditoria incompletas.

Ao mesmo tempo, o domínio tem módulos claramente separáveis (inscrições,
financeiro, Pix, boleto, auditoria de dados, encontros, notificações,
relatórios, importação). Microsserviços não são justificáveis: há transações
financeiras que cruzam taxa, instrumento e inscrição na mesma operação.

## Decisão

1. **Monolito modular Django**: um único deploy, com cada domínio em seu app
   (`apps/*`) e fronteiras explícitas. Comunicação entre domínios por serviços
   de aplicação, não por acesso cruzado a tabelas arbitrárias.
2. **Dono único de estado**: `ApplicationStateService`
   (`apps/applications/state_machine.py`) centraliza toda transição de
   `lifecycle_status`, `payment_state` e `dataset_audit_state`, com validação
   de arestas permitidas. Escritas ad-hoc nesses campos nos demais apps são
   proibidas.
3. **Evento único**: `record_application_event`
   (`apps/applications/events.py`) é a porta exclusiva para gravar
   `ApplicationEvent`, garantindo trilha uniforme com ator, timestamp e metadados.
4. **Serviços gordos, views finas**: views recebem a requisição, delegam ao
   serviço de domínio e devolvem a resposta. Lógica financeira, de gateway e de
   estado vive nos serviços.
5. **Módulos financeiros coesos**: `apps/payments/` é fatiado em `fees.py`,
   `instruments.py`, `manual.py`, `refunds.py`, `billing.py`, `modality.py` e
   `waiver.py`, com re-exports temporários para compatibilidade.
6. **Idempotência e locks explícitos**: operações críticas usam
   `transaction.atomic()` + `select_for_update()` (sem `skip_locked` no
   MariaDB 10.5) e chaves de idempotência por intenção/tentativa.

## Consequências

**Positivas**

- Uma única fonte de verdade para o ciclo de vida reduz estados órfãos.
- Trilha de auditoria homogênea e auditável ponta a ponta.
- Deploy simples (uma imagem, um banco) compatível com a infraestrutura do IME.

**Negativas / mitigações**

- O serviço central é ponto de atenção para concorrência: exige locks e testes
  `TransactionTestCase`.
- A refatoração dos módulos financeiros precisa preservar APIs internas durante
  a transição (re-exports controlados).
- Disciplina de revisão: qualquer PR que grave estado fora do serviço deve ser
  rejeitado.
