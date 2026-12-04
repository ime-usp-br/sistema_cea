# Operações locais padronizadas da stack de aplicação.
#
# O compose lê o .env da raiz automaticamente. Em CI/Portainer as variáveis
# podem vir exportadas no shell; nenhum alvo exige .env quando elas existem.
SHELL := /bin/bash

COMPOSE_PROJECT_NAME ?= sistema_cea
COMPOSE ?= docker compose -p $(COMPOSE_PROJECT_NAME)
COMPOSE_FILE ?= docker-compose.yml
APP_SERVICE ?= web
# Somente validação local: no deploy, APP_IMAGE vem do Portainer com a tag SHA.
APP_IMAGE ?= sistema-cea-app:local
export APP_IMAGE
FILE ?=
RESTORE_ARGS ?=

.PHONY: help up up-local pull down migrate seed test test-e2e logs logs-files ps health config config-monitoring prod-check scan sbom shell db-check backup-db restore-db

help:
	@echo "Alvos disponíveis:"
	@echo "  up            Sobe a stack com a imagem APP_IMAGE (sem build local)"
	@echo "  up-local      Sobe com hot reload local (docker-compose.local.yml)"
	@echo "  pull          Puxa a imagem imutável APP_IMAGE do registry"
	@echo "  down          Derruba a stack de aplicação"
	@echo "  migrate       Roda as migrações no serviço web"
	@echo "  seed          Roda seed_demo (bloqueado em APP_ENV=prod)"
	@echo "  test          Roda pytest na stack isolada de testes"
	@echo "  test-e2e      Roda a suíte E2E de navegador (stack descartável)"
	@echo "  logs          Acompanha logs de web e worker"
	@echo "  logs-files    Lista os arquivos de log persistentes no volume logs"
	@echo "  ps            Status dos serviços"
	@echo "  health        Valida o healthcheck da aplicação"
	@echo "  config        Valida docker compose config"
	@echo "  config-monitoring  Valida a stack + overlay de monitoramento"
	@echo "  prod-check    Valida ausência de banco/portas/bind/build/segredos"
	@echo "  scan          Escaneia APP_IMAGE com Trivy (imagem já publicada)"
	@echo "  sbom          Gera SBOM CycloneDX da APP_IMAGE com Syft"
	@echo "  shell         Abre shell no container web"
	@echo "  db-check      Valida a conexão com o banco externo por domínio"
	@echo "  backup-db     Executa scripts/backup-db.sh dentro do container"
	@echo "  restore-db    Restaura um backup (FILE=... [--confirm-prod])"

up:
	$(COMPOSE) -f $(COMPOSE_FILE) up -d

up-local:
	$(COMPOSE) -f docker-compose.yml -f docker-compose.local.yml up -d --build

pull:
	$(COMPOSE) -f $(COMPOSE_FILE) pull

down:
	$(COMPOSE) -f $(COMPOSE_FILE) down

migrate:
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) python manage.py migrate

seed:
	@if [ "$${APP_ENV:-dev}" = "prod" ]; then \
		echo "seed bloqueado com APP_ENV=prod."; exit 1; \
	fi
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) python manage.py seed_demo

test:
	docker compose -p sistema_cea_test -f docker-compose.test.yml run --rm --build app python -m pytest

test-e2e:
	./scripts/run_e2e.sh

logs:
	$(COMPOSE) -f $(COMPOSE_FILE) logs -f --tail=200 web worker

logs-files:
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) sh -c 'ls -lh "$${LOG_DIR:-/app/logs}"'

ps:
	$(COMPOSE) -f $(COMPOSE_FILE) ps

health:
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) /app/scripts/healthcheck.sh

config:
	$(COMPOSE) -f $(COMPOSE_FILE) config

config-monitoring:
	$(COMPOSE) -f docker-compose.yml -f docker-compose.monitoring.yml config

prod-check:
	COMPOSE_FILE=$(COMPOSE_FILE) ./scripts/prod-check.sh

# Escaneamento e SBOM da imagem imutável já publicada. Não constrói imagem no
# host (a atribuição de build é exclusiva do CI).
scan:
	@command -v trivy >/dev/null 2>&1 || { echo "trivy não instalado (https://trivy.dev)."; exit 1; }
	trivy image --severity HIGH,CRITICAL --ignore-unfixed "$(APP_IMAGE)"

sbom:
	@command -v syft >/dev/null 2>&1 || { echo "syft não instalado (https://github.com/anchore/syft)."; exit 1; }
	syft "$(APP_IMAGE)" -o cyclonedx-json > sbom.cdx.json
	@echo "SBOM gerado em sbom.cdx.json"

shell:
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) bash

db-check:
	$(COMPOSE) -f $(COMPOSE_FILE) run --rm $(APP_SERVICE) /app/scripts/wait-for-db.sh

backup-db:
	$(COMPOSE) -f $(COMPOSE_FILE) exec $(APP_SERVICE) /app/scripts/backup-db.sh

restore-db:
	@test -n "$(FILE)" || { echo "uso: make restore-db FILE=backups/arquivo.sql.gz [--confirm-prod]"; exit 1; }
	$(COMPOSE) -f $(COMPOSE_FILE) run --rm \
		-v "$(abspath $(FILE)):/restore/$(notdir $(FILE)):ro" \
		$(APP_SERVICE) /app/scripts/restore-db.sh "/restore/$(notdir $(FILE))" $(RESTORE_ARGS)
