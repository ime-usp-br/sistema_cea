# ADR-007 — Celery beat, Outbox de notificações e observabilidade

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P1-1

## Contexto

Os jobs periódicos e o envio de e-mail dependiam de um worker sem `beat` e de
payloads com PDFs em base64 no Redis. Uma queda de Redis/SMTP podia causar erro
HTTP no fluxo do candidato ou perda silenciosa de e-mail. O deploy também não
tinha endpoints de saúde independentes nem correlação de logs.

## Decisão

1. **Celery beat único** (`CONTAINER_ROLE=beat`), sem portas e sem rede `web`,
   com limites de memória/CPU e logging rotativo. Todos os jobs periódicos usam
   lock distribuído no Redis (`core.task_locks.task_lock`):
   - `sync_pending_bank_slips_task` e `regenerate_overdue_bank_slips_task`
     processam item a item (uma falha não interrompe a leva) e ignoram a Lixeira;
   - `expire_stale_pix_task` (15 min), `reconcile_completed_pix_task` (diária) e
     `verify_pix_webhook_task` (retry com backoff/DLQ);
   - `cleanup_expired_auth_data_task` (tokens expirados + `clearsessions`);
   - `retry_pending_notification_dispatches_task` (varredura do Outbox).
2. **Outbox de notificações**
   - `NotificationService._enqueue` cria `NotificationDispatch(PENDING)` com
     `payload` versionado (`schema_version=1`, contexto, destinatários, ids de
     anexos) antes de enfileirar.
   - Falha do broker é logada e o dispatch permanece `PENDING`; a varredura
     periódica reenfileira.
   - `send_notification_task` renderiza e grava `rendered_subject`/`rendered_body`,
     resolve `file_asset_ids` no worker (sem base64 no Redis), gera a ficha do
     CEA no worker e falha explicitamente se um `FileAsset` estiver ausente.
   - Recusa de tamanho pelo SMTP faz fallback logado sem anexos, orientando o
     download autenticado.
3. **Observabilidade**
   - `RequestIDMiddleware` aceita/produz `X-Request-ID` e o injeta via
     `contextvars` nos logs JSON.
   - `JsonFormatter` mascara CPF e e-mail (LGPD) em mensagens/exceções.
   - `/health/live/` e `/health/ready/` (MariaDB + Redis + escrita/leitura em
     `MEDIA_ROOT`); `scripts/healthcheck.sh` usa o live.
4. **Runtime**
   - PDF inválido deixa de ter fallback silencioso fora de `DEBUG`.
   - Entrypoint registra `GIT_SHA`, aplica migrações sob `GET_LOCK` (MariaDB) e
     configura timeouts/limites de Gunicorn e Celery.

## Consequências

- Redis/SMTP fora do ar não derrubam o fluxo web; e-mails ficam no Outbox.
- Anexos grandes não trafegam pelo broker; o volume `media` é compartilhado.
- O serviço `beat` passa a ser obrigatório no deploy.
- Jobs são idempotentes por item e não disputam entre si.

## Alternativas descartadas

- Enviar e-mail direto no request: perda em falha de SMTP e latência.
- Manter base64 no Redis: payloads grandes, risco de OOM e vazamento.
- Vários `beat`: sobreposição de jobs e duplicidade de e-mails.
- `select_for_update(skip_locked=True)`: incompatível com MariaDB 10.5.
