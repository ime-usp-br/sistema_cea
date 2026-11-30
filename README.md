# Inscrições CEA — Sistema de Inscrições do CEA/IME-USP

Aplicação web para o processo de inscrições, pagamentos, auditoria de dados e
seleção de projetos do Centro de Estatística Aplicada (CEA) do IME-USP.

- **Stack:** Python 3.14 · Django 5.2 LTS · MariaDB 10.5.21 · Redis · Celery
- **Autenticação:** Senha Única USP (OAuth 1.0a) + login local para candidatos
  externos com e-mail verificado.
- **Pagamentos:** Pix (WSPIX/REST) e boleto (WS-Boleto/SOAP), com gateways
  simuláveis nas stacks de teste e E2E.
- **Documentação fundacional:** [`ARCHITECTURE.md`](docs/ARCHITECTURE.md),
  [`DATABASE_SCHEMA.md`](docs/DATABASE_SCHEMA.md),
  [`TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md) e
  [`AGENTS.md`](AGENTS.md).
- **Decisões de arquitetura:** [`docs/adr/`](docs/adr/README.md).

## 1. Princípios

- **Views finas, serviços gordos:** regra de negócio vive na camada de serviço.
- **Dono único de estado:** `ApplicationStateService` centraliza as transições de
  `lifecycle_status`, `payment_state` e `dataset_audit_state`.
- **Nada é apagado fisicamente:** exclusão lógica via `soft_deleted_at` e
  retenção total da trilha de auditoria.
- **Dinheiro em `DECIMAL`:** valores monetários usam `decimal.Decimal`, nunca
  `float`.
- **Idempotência:** webhooks e gateways são idempotentes por chave de
  intenção/tentativa.
- **Segurança por padrão:** CSRF, rate limiting, autorização por objeto,
  blindagem do Django Admin e segregação de conflito de interesse.

## 2. Instalação local (Docker)

Pré-requisitos: Docker e Docker Compose.

```bash
cp .env.example .env
# Preencha SECRET_KEY, DB_* (MariaDB), SENHAUNICA_* e demais segredos.
# A stack de deploy não compila imagem: para desenvolvimento com hot reload use
# o overlay local, que é o único com `build:` (OPR-019/DTC-008).
make up-local
```

O banco é **externo** e acessado por domínio (`DB_HOST`); a stack da aplicação
não contém serviço de banco. O `entrypoint` espera o banco, aplica migrações e
roda `collectstatic` no serviço `web`. O padrão completo de deploy (Portainer,
NPM, backups, variáveis por ambiente) está em
[`docs/deploy/README.md`](docs/deploy/README.md).

Para hot reload local, use `make up-local` (`docker-compose.local.yml` faz bind
mount do código e **não** é usado em produção).

## 3. Banco de dados

O SGBD oficial é **MariaDB 10.5.21** em dev, testes, E2E, CI, homologação e
produção (ver [`ADR-001`](docs/adr/ADR-001-mariadb-10-5-e-django-5-2-lts.md)).

| Variável | Descrição |
|---|---|
| `DB_CONNECTION` | `mysql` (MariaDB; padrão). PostgreSQL não é mais suportado em homolog/prod. |
| `DB_HOST` | Domínio do banco externo do ambiente (nunca um serviço Compose). |
| `DB_PORT` | `3306` para MariaDB. |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` | Credenciais do ambiente. |
| `DATABASE_URL` | Opcional; tem precedência sobre `DB_*`. |

Em `APP_ENV=homolog|prod` e na suíte de testes, o boot falha com
`ImproperlyConfigured` se não houver MariaDB configurado — o fallback para
SQLite é proibido.

A imagem de runtime inclui `mariadb-client` para `scripts/backup-db.sh` e
`scripts/restore-db.sh` (ver `make backup-db` / `make restore-db`).

## 4. Comandos operacionais

```bash
make up            # sobe a stack de aplicação
make up-local      # hot reload local (bind mount)
make migrate       # aplica migrações no serviço web
make test          # pytest na stack isolada de testes (MariaDB efêmero)
make test-e2e      # suíte E2E Playwright em stack descartável
make health        # valida o healthcheck da aplicação
make prod-check    # valida ausência de banco/portas/bind mounts na stack
```

Comandos de simulação em DEV (exigem `APP_ENV` de dev/test) estão descritos em
[`AGENTS.md`](AGENTS.md): `simulate_journey`, `seed_demo`, `seed_e2e`,
`inspect_application`, `import_legacy_sql` e `import_legacy_data`.

## 5. Testes e qualidade

```bash
# Stack isolada: MariaDB 10.5.21 efêmero + Redis próprios, sem tocar no banco
# externo.
make test

# Lint e tipos
docker compose -p sistema_cea_test -f docker-compose.test.yml run --rm app ruff check .
docker compose -p sistema_cea_test -f docker-compose.test.yml run --rm app mypy .
```

**Testes E2E de navegador (Playwright em stack isolada):**

`docker-compose.e2e.yml` sobe uma stack descartável (MariaDB 10.5.21 próprio,
app Django e container Playwright). A suíte não depende da stack de DEV nem de
rede externa:

- Pix e Boleto usam **gateways simulados em memória** (`PAYMENT_GATEWAY_FAKE=True`);
- o webhook Pix é exercitado por POST na própria aplicação;
- a Senha Única usa o **`uspdev/senhaunica-faker`** (OAuth1 fake, sem USP real);
- Celery roda em modo eager e os e-mails vão para uma **caixa em arquivo**, lida
  pelos testes (cadastro/confirmação e recuperação de senha);
- ao final, a stack e o banco são removidos (`down -v`).

```bash
./scripts/run_e2e.sh
./scripts/run_e2e.sh -q e2e/test_full_journeys_e2e.py
./scripts/run_e2e.sh -k reembolso
./scripts/run_e2e.sh -m p0
E2E_KEEP_STACK=1 ./scripts/run_e2e.sh
```

**Rate limiting**

| Perfil | Limite padrão |
|---|---|
| Login local | 5/min por IP + username |
| Webhook Pix | 60/min por IP |
| Downloads/PDF | 30/min por usuário |
| Demais POSTs | 20/min por usuário |

Os contadores ficam no Redis (`CACHE_URL`, DB 1 por padrão) e a resposta de
bloqueio é `429` com `Retry-After` e headers `X-RateLimit-*`. Atrás de um proxy
confiável, defina `RATE_LIMIT_TRUST_X_FORWARDED_FOR=True`.

**Isolamento dos testes**

Cada teste cria seu próprio candidato e período no namespace `9000–9999`. Ao
final, inscrições são soft-deletadas, usuários criados são desativados e o
namespace E2E é limpo com `e2e_cleanup --purge-e2e-terms` (exclusivo da stack
descartável).

**CI**

- `ci.yml`: Ruff (`S`/`DJ`), MyPy, suíte completa sobre MariaDB 10.5.21,
  gate de cobertura por risco (módulos críticos + diff), `pip-audit` e
  `manage.py check --deploy` com variáveis de produção.
- `e2e.yml`: job `P0` em PR **e em push para `main`** (modo host, sem socket
  Docker no runner) e suíte completa (shards `core`/`flows`) em
  nightly/manual; artefatos em `e2e-artifacts/` e `test-results/`.
- Actions e imagens base são pinadas por SHA/tag exata; `docs/`, `e2e/` e
  testes ficam fora da imagem `runtime` (ver `docker/Dockerfile.test`).
- Ensaio de cutover/DR e auditoria de cobertura por risco:
  [`docs/CUTOVER_DR.md`](docs/CUTOVER_DR.md) e
  [`docs/COBERTURA_POR_RISCO.md`](docs/COBERTURA_POR_RISCO.md).

## 6. Segurança

- Usuário não-root (`appuser`) na imagem de runtime.
- CSRF obrigatório em ações de escrita; logout e reembolso só via `POST`.
- Autorização por objeto em downloads (boleto, Pix, comprovante, anexos).
- Admin blindado: sem exclusão física e sem edição de campos de negócio.
- Conflito de interesse bloqueado em decisões (auditoria, parecer, triagem).
- Segredos nunca versionados; no deploy vêm do Portainer.
- Política de privacidade e anonimização mediada (LGPD) na etapa P1-3.
