#!/bin/bash
# Entrypoint único da stack de aplicação (dev, homologação e produção).
#
# Responsabilidades:
#   - esperar o banco externo por DOMÍNIO (nunca por serviço Compose);
#   - aplicar migrações somente no papel web e quando RUN_MIGRATIONS=true;
#   - rodar seeders somente quando RUN_SEEDERS=true e nunca em produção;
#   - aquecer estáticos/cache quando WARM_CACHE=true (ou DEBUG=False);
#   - iniciar Gunicorn ou o servidor de desenvolvimento conforme DJANGO_ENV;
#   - iniciar Celery quando CONTAINER_ROLE=worker (sem migrações/seeders).
#
# Qualquer comando explícito passado ao container continua tendo prioridade
# (usado por `docker compose run ... -- <comando>` e pela suíte de testes).
set -euo pipefail

log() {
    echo "[entrypoint] $*"
}

die() {
    echo "[entrypoint] ERRO: $*" >&2
    exit 1
}

# Segredos do .env local não podem ser legíveis por outros usuários do host
# (DTC-010). O deploy usa variáveis do Portainer e não cria este arquivo.
if [ -f /app/.env ]; then
    chmod 600 /app/.env 2>/dev/null \
        || log "AVISO: não foi possível ajustar permissões de /app/.env."
fi

if [ "$#" -gt 0 ]; then
    log "Executando comando explícito: $*"
    exec "$@"
fi

CONTAINER_ROLE="${CONTAINER_ROLE:-web}"
APP_ENV="${APP_ENV:-dev}"
DJANGO_ENV="${DJANGO_ENV:-}"
if [ -z "$DJANGO_ENV" ]; then
    case "$APP_ENV" in
        homolog | prod) DJANGO_ENV="production" ;;
        *) DJANGO_ENV="development" ;;
    esac
fi
WEB_PORT="${WEB_PORT:-8000}"

# Logs persistentes em volume (LOG_DIR). Quando não gravável, cai para stdout.
LOG_DIR="${LOG_DIR:-}"
if [ -n "$LOG_DIR" ]; then
    if mkdir -p "$LOG_DIR" 2>/dev/null && [ -w "$LOG_DIR" ]; then
        log "Logs persistentes em ${LOG_DIR}."
    else
        log "AVISO: LOG_DIR '${LOG_DIR}' não é gravável; usando apenas stdout."
        LOG_DIR=""
    fi
fi

case "${CONTAINER_ROLE}" in
    web | worker | beat) ;;
    *) die "CONTAINER_ROLE inválido: '${CONTAINER_ROLE}' (use web, worker ou beat)." ;;
esac

log "Papel: ${CONTAINER_ROLE}; DJANGO_ENV=${DJANGO_ENV}; APP_ENV=${APP_ENV:-dev}; GIT_SHA=${GIT_SHA:-unknown}"

# Espera o banco externo por domínio. O script falha com mensagem clara em
# timeout e rejeita hosts que sejam nomes de serviço Compose.
/app/scripts/wait-for-db.sh

if [ "${CONTAINER_ROLE}" = "worker" ] || [ "${CONTAINER_ROLE}" = "beat" ]; then
    # O worker usa a mesma imagem e as mesmas variáveis, mas NÃO roda
    # migrações nem seeders (evita concorrência entre réplicas).
    if [ "${CONTAINER_ROLE}" = "beat" ]; then
        log "Iniciando Celery beat..."
        exec celery -A core beat -l "${CELERY_LOG_LEVEL:-info}"
    fi
    log "Iniciando Celery worker..."
    exec celery -A core worker -l "${CELERY_LOG_LEVEL:-info}" \
        --concurrency "${CELERY_CONCURRENCY:-4}" \
        --max-tasks-per-child "${CELERY_MAX_TASKS_PER_CHILD:-1000}"
fi

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    log "Aplicando migrações do banco (com GET_LOCK)..."
    python - <<'PY'
import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
import django

django.setup()
from django.core.management import call_command  # noqa: E402
from django.db import connection  # noqa: E402

with connection.cursor() as cursor:
    cursor.execute("SELECT GET_LOCK(%s, %s)", ["cea-migrations", int(os.environ.get("MIGRATION_LOCK_TIMEOUT", "120"))])
    acquired = cursor.fetchone()[0]
if acquired != 1:
    raise SystemExit("Não foi possível adquirir o lock de migração.")
try:
    call_command("migrate", interactive=False, verbosity=1)
finally:
    with connection.cursor() as cursor:
        cursor.execute("SELECT RELEASE_LOCK(%s)", ["cea-migrations"])
PY
else
    log "RUN_MIGRATIONS=false: migrações não serão aplicadas."
fi

# Postura de segurança institucional (RGN-011): falha o boot quando
# ADMIN_CODPES mudou sem aprovação ativa ou quando DEV/HOMOLOG público contém
# usuário fora da allowlist sintética. Desative apenas para saneamento.
if [ "${RUN_SECURITY_VERIFICATION:-true}" = "true" ]; then
    log "Verificando postura de segurança institucional..."
    python manage.py verify_institutional_security
else
    log "RUN_SECURITY_VERIFICATION=false: verificação de segurança ignorada."
fi

# collectstatic é idempotente e necessário em todos os modos (WhiteNoise serve
# o STATIC_ROOT mesmo em DEBUG, pois usamos whitenoise.runserver_nostatic).
log "Coletando arquivos estáticos..."
python manage.py collectstatic --noinput

if [ "${WARM_CACHE:-false}" = "true" ]; then
    log "Aquecendo cache (WARM_CACHE=true)..."
    if ! python manage.py shell -c "from django.core.cache import cache; cache.get_or_set('cea:boot-warmup', 1, 60)"; then
        log "AVISO: falha ao aquecer o cache; seguindo (rate limit é fail-open)."
    fi
fi

if [ "${RUN_SEEDERS:-false}" = "true" ]; then
    if [ "${APP_ENV:-dev}" = "prod" ]; then
        die "RUN_SEEDERS=true é proibido com APP_ENV=prod."
    fi
    log "Executando seed de demonstração (RUN_SEEDERS=true)..."
    python manage.py seed_demo
fi

if [ "${DJANGO_ENV}" = "production" ]; then
    log "Iniciando Gunicorn em 0.0.0.0:${WEB_PORT}..."
    # DjangoLogger mantém gunicorn.access/error no LOGGING do Django, que grava
    # no volume de logs com rotação e segurança multiprocesso.
    exec gunicorn core.wsgi:application \
        --bind "0.0.0.0:${WEB_PORT}" \
        --workers "${GUNICORN_WORKERS:-3}" \
        --timeout "${GUNICORN_TIMEOUT:-60}" \
        --max-requests "${GUNICORN_MAX_REQUESTS:-1000}" \
        --max-requests-jitter "${GUNICORN_MAX_REQUESTS_JITTER:-100}" \
        --logger-class core.gunicorn_logging.DjangoLogger \
        --access-logfile - \
        --error-logfile -
fi

log "Iniciando servidor de desenvolvimento Django (runserver)..."
exec python manage.py runserver "0.0.0.0:${WEB_PORT}"
