# Deploy — Inscrições CEA

Padrão único de deploy para **dev**, **homologação** e **produção** com
Docker Compose v2 + Portainer + Nginx Proxy Manager (NPM).

A aplicação é a mesma nos três ambientes. Só mudam as variáveis configuradas
na stack do Portainer.

O deploy usa **imagem imutável** publicada no GHCR
(`ghcr.io/ime-usp-br/sistema_cea:<git-sha>`). O compose de deploy não compila
código: `APP_IMAGE` é obrigatória, e o rollback é feito por SHA/digest. O
`beszel-agent` vive em um overlay opcional e não faz parte da stack principal.

---

## 1. Arquitetura

```
Internet
  │  HTTPS (TLS no NPM)
  ▼
Nginx Proxy Manager (rede Docker externa `web`)
  │  http://sistema-cea-<APP_ENV>-web:${WEB_PORT}
  ▼
Stack `sistema-cea-<env>` (Portainer)
  ├─ web    (imagem APP_IMAGE do GHCR; rede default + web)
  ├─ worker (mesma imagem; Celery; rede default)
  ├─ beat   (mesma imagem; Celery beat único; rede default)
  └─ redis  (broker/cache interno, rede default)
       │
       └── DB_HOST: db-<env>.<dominio>:<DB_PORT>  (banco EXTERNO, fora do Docker da app)
```

O `beszel-agent`, quando usado, entra por overlay explícito
(`docker-compose.monitoring.yml`) e não altera a stack principal.

- O banco **não pertence** a esta stack nem a este repositório.
- O banco é acessado por **domínio** (`DB_HOST`), nunca por serviço Compose.
- A aplicação **não publica portas**. O NPM alcança o container pelo alias
  estável `sistema-cea-<APP_ENV>-web` na rede `web`.
- O Redis é broker/cache interno da stack (não é banco de dados) e não é exposto.
- Logs vão para stdout/stderr (rotação 10 MB × 3) **e** para arquivos
  persistentes no volume `logs` (`/app/logs`): `web.log` (inclui acesso/erro
  do Gunicorn), `worker.log` e `beat.log` (Celery), e, no Redis,
  `/data/redis.log` (volume `redis_data`). A rotação dos arquivos da aplicação
  é controlada por `LOG_FILE_MAX_BYTES`/`LOG_FILE_BACKUP_COUNT` (10 MB × 5 por
  padrão). Healthcheck em `/health/live/`.

### Por que `web` também está na rede `default`

O serviço `web` participa da rede `default` do projeto apenas para falar com o
`redis` interno, e da rede externa `web` para o NPM. Não há rede `db`, alias de
banco nem acesso do banco à rede `web`.

---

## 2. Ambientes

| Ambiente | Branch alvo | Stack Portainer | Banco (domínio) | Proxy Host NPM | Domínio público |
|---|---|---|---|---|---|
| dev | `main` (branch atual) | `sistema-cea-dev` | `db-dev.<dominio>` | `dev.<dominio>` | `https://dev.<dominio>` |
| homologação | `main` (branch atual) | `sistema-cea-homolog` | `db-homolog.<dominio>` | `homolog.<dominio>` | `https://homolog.<dominio>` |
| produção | `main` (branch atual) | `sistema-cea-prod` | `db.<dominio>` | `cea.sistemas.ime.usp.br` | `https://cea.sistemas.ime.usp.br` |

- Branch alvo: **`main`** (branch estável do repositório).
- Não existe documento de mapeamento de branches; branches diferentes de
  `main` são temporárias.
- Domínios reais de banco/NPM/produção: **não identificados** neste repositório.
  Substitua `<dominio>` pelo domínio institucional do ambiente.
- Produção atual: **não identificada** neste repositório. Se houver uma
  produção temporária em outra branch/infra, ela **não** é alterada por este
  padrão; o cutover é planejado no relatório da execução.

### Valores esperados por ambiente

| Variável | dev | homologação | produção |
|---|---|---|---|
| `APP_ENV` | `dev` | `homolog` | `prod` |
| `DJANGO_ENV` | `development` | `production` | `production` |
| `DEBUG` | `true` | `false` | `false` |
| `DB_HOST` | `db-dev.<dominio>` | `db-homolog.<dominio>` | `db.<dominio>` |
| `APP_URL` | `https://dev.<dominio>` | `https://homolog.<dominio>` | `https://cea.sistemas.ime.usp.br` |
| `APP_IMAGE` | tag SHA local/GHCR | tag SHA do GHCR | tag SHA do GHCR |
| `RUN_MIGRATIONS` | `true` | `true` | `true` |
| `RUN_SEEDERS` | `true` | `false` | `false` |
| `WARM_CACHE` | `false` | `true` | `true` |
| `ALLOW_PAYMENT_SIMULATION` | `true` | `true` (com `DEBUG=False`) | `false` (proibido) |
| `PAYMENT_GATEWAY_FAKE` | `false` | `false` | `false` |

Mapeamento da variável nativa do Django:

- `APP_ENV=dev` → `DJANGO_ENV=development`, `DEBUG=true`;
- `APP_ENV=homolog` → `DJANGO_ENV=production`, `DEBUG=false` (o app recusa
  subir com `DEBUG=true`, `ALLOWED_HOSTS=*` ou fallback SQLite);
- `APP_ENV=prod` → `DJANGO_ENV=production`, `DEBUG=false` (o app recusa subir
  com `DEBUG=true`, `DJANGO_ENV≠production` ou `ALLOW_PAYMENT_SIMULATION=true`).

### Postura de segurança institucional (`RGN-011` / `RRS-002`)

O entrypoint executa `verify_institutional_security` após `migrate`. O boot
falha quando:

- um `codpes` de `ADMIN_CODPES` não possui `AdminCodpesApproval` ativa, com
  aprovador distinto e segundo fator verificável e não expirado;
- `APP_ENV=dev|homolog` (domínio público) contém usuário fora da allowlist
  sintética (`SYNTHETIC_USER_EMAIL_ALLOWLIST` / `SYNTHETIC_USER_CODPES`) sem
  `ALLOW_REAL_DATA_IN_PUBLIC_ENV=True`.

A promoção no login pela Senha Única só ocorre com aprovação ativa; adicionar o
`codpes` à env sem aprovação **não** promove a conta e gera
`SecurityAccessLog` + alerta ao `NOTIFICATION_CENTER_EMAIL`. Remover um `codpes`
da env não rebaixa automaticamente (DEC-053).

Aprovação com segundo fator (uma das formas abaixo):

```bash
# 1) out_of_band: hash do token em ADMIN_CODPES_APPROVAL_TOKEN_HASH
python manage.py approve_admin_codpes_change \
  --codpes 123456 --approver admin@dominio \
  --second-factor-kind out_of_band --second-factor-token "<token>"

# 2) admin_signature: registro assinado por outro Administrador (SHA-256)
python manage.py approve_admin_codpes_change \
  --codpes 123456 --approver <codpes-ou-email-do-administrador> \
  --second-factor-kind admin_signature --second-factor-token "<payload-assinado>"

# 3) admin_token: token administrativo de uso único (hash persistido)
python manage.py approve_admin_codpes_change \
  --codpes 123456 --approver <codpes-ou-email-do-administrador> \
  --second-factor-kind admin_token --second-factor-token "<token-unico>"
```

Cada aprovação registra aprovador, tipo e hash do segundo fator, instante e
validade (`ADMIN_CODPES_APPROVAL_TTL_HOURS`). Para criar a primeira aprovação em
um banco sem Administrador, use `manage.py createsuperuser` e marque o usuário
como `role=administrator`.

`SecurityAccessLog` registra promoções negadas/concedidas, aprovações, acessos
privilegiados e anomalias; a retenção de 365 dias
(`SECURITY_ACCESS_LOG_RETENTION_DAYS`) é aplicada pela task
`purge_security_access_logs_task` no beat, e a consulta é restrita ao perfil
Administrador no Django Admin. Os alertas não carregam nome nem e-mail completo.

Saneamento de ambiente público: remova/substitua os dados reais, ajuste a
allowlist sintética e rode `python manage.py verify_institutional_security`.
Durante o saneamento, `RUN_SECURITY_VERIFICATION=false` pula a checagem no
entrypoint; reative logo depois.

### Entrega imutável (GHCR)

O workflow `.github/workflows/ci.yml` possui o job `build-and-push`, que só roda
após `test` (ruff, mypy, pytest, cobertura) e apenas em `main` ou tags `v*`:

- publica `ghcr.io/ime-usp-br/sistema_cea:<git-sha>`;
- grava `LABEL org.opencontainers.image.revision=<git-sha>`;
- usa cache do GitHub Actions e não roda em pull requests.

No Portainer (`homolog`/`prod`), configure `APP_IMAGE` com a tag SHA publicada e
**não** use `build:`. O compose principal exige `APP_IMAGE`; o único arquivo com
`build:` é `docker-compose.local.yml`.

O CI (`ci.yml`) publica apenas depois de Ruff (`S`/`DJ`), MyPy, pytest,
gate de cobertura por risco (`scripts/check_coverage_gate.py`), `pip-audit` e
`manage.py check --deploy`. A imagem `runtime` usa `docker/Dockerfile` e o
`.dockerignore` exclui `docs/`, `e2e/` e testes; a suíte usa
`docker/Dockerfile.test`. Actions e imagens base são pinadas por SHA/tag exata.

```bash
# pull/deploy da tag imutável
APP_IMAGE=ghcr.io/ime-usp-br/sistema_cea:<sha> make pull
APP_IMAGE=ghcr.io/ime-usp-br/sistema_cea:<sha> make up

# rollback: informe o SHA (ou digest) anterior e faça novo pull/up
APP_IMAGE=ghcr.io/ime-usp-br/sistema_cea:<sha-anterior> make pull
APP_IMAGE=ghcr.io/ime-usp-br/sistema_cea:<sha-anterior> make up
```

O `GIT_SHA` também é enviado ao container e aparece no log de boot
(`[entrypoint] ... GIT_SHA=...`). Para confirmar o digest efetivamente em
execução:

```bash
docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' \
  sistema-cea-prod-web
```

Rollback de código é o redeploy de um SHA anterior. Rollback de migração não é
automático: restaure o banco/backup compatível se a migração for incompatível.

---

## 3. Variáveis

Contrato completo e copiável: [`.env.example`](../../.env.example).
Todas as chaves existem em todos os ambientes; apenas os valores mudam.

| Variável | Obrigatória | dev | homologação | produção | Secreta | Observações |
|---|---|---|---|---|---|---|
| `APP_ENV` | sim | `dev` | `homolog` | `prod` | não | Rótulo de ambiente/scripts |
| `DJANGO_ENV` | não | `development` | `production` | `production` | não | Nativo do Django |
| `DEBUG` | sim | `true` | `false` | `false` | não | Proibido `true` em prod |
| `SECRET_KEY` | sim | valor local | valor do ambiente | valor do ambiente | **sim** | Gerar por ambiente |
| `ALLOWED_HOSTS` | sim | `dev.<dominio>` | `homolog.<dominio>` | `cea.sistemas.ime.usp.br` | não | Sem esquema |
| `APP_URL` | não | `https://dev.<dominio>` | `https://homolog.<dominio>` | `https://cea.sistemas.ime.usp.br` | não | URL pública canônica |
| `APP_IMAGE` | sim | build local | `ghcr.io/ime-usp-br/sistema_cea:<sha>` | `ghcr.io/ime-usp-br/sistema_cea:<sha>` | não | Imagem imutável; sem `build:` |
| `GIT_SHA` | não | `unknown` | SHA publicado | SHA publicado | não | Log de boot/rastreabilidade |
| `TZ` | não | `America/Sao_Paulo` | idem | idem | não | Fuso |
| `WEB_PORT` | não | `8000` | `8000` | `8000` | não | Porta interna |
| `DB_CONNECTION` | não | `mysql` | `mysql` | `mysql` | não | MariaDB (PyMySQL); PostgreSQL não suportado em homolog/prod |
| `DB_HOST` | sim | `db-dev.<dominio>` | `db-homolog.<dominio>` | `db.<dominio>` | não | **Domínio**, não serviço |
| `DB_PORT` | não | `3306` | `3306` | `3306` | não | Porta do MariaDB 10.5.21 |
| `DB_NAME` | sim | nome do projeto | idem | idem | não | Específico do projeto |
| `DB_USER` | sim | usuário do projeto | idem | idem | não | Solicitar à infra |
| `DB_PASSWORD` | sim | senha do ambiente | senha do ambiente | senha do ambiente | **sim** | Portainer |
| `DATABASE_URL` | não | vazio | vazio | vazio | **sim** | Opcional; prefira `DB_*` |
| `RUN_MIGRATIONS` | não | `true` | `true` | `true` | não | Só no serviço web |
| `RUN_SEEDERS` | não | `true` | `false` | `false` | não | Proibido em prod |
| `WARM_CACHE` | não | `false` | `true` | `true` | não | Aquece cache/estáticos |
| `CONTAINER_ROLE` | não | `web` | `web` | `web` | não | `worker` é definido pelo compose |
| `REDIS_URL` | não | `redis://redis:6379/0` | idem | idem | não | Redis interno |
| `BACKUP_DIR` | não | `/app/backups` | idem | idem | não | Volume persistente |
| `BACKUP_RETENTION_DAYS` | não | `7` | `7` | `7` | não | Retenção local |
| `CSRF_TRUSTED_ORIGINS` | não | `https://dev.<dominio>` | `https://homolog.<dominio>` | `https://cea.sistemas.ime.usp.br` | não | Obrigatório atrás de HTTPS |
| `SECURE_PROXY_SSL_HEADER` | não | `HTTP_X_FORWARDED_PROTO,https` | idem | idem | não | Confia no NPM |
| `RATE_LIMIT_TRUST_X_FORWARDED_FOR` | não | `true` | `true` | `true` | não | IP real atrás do NPM; evita 429 M2M (`API-006`) |
| `PIX_WEBHOOK_ALLOWED_IPS` | não | vazio | vazio/IP fixo | vazio/IP fixo | não | Allowlist opcional do webhook |
| `ADMIN_CODPES` | não | conforme dev | conforme homolog | números USP | não | Promoção a Administrador |
| `ALLOW_PAYMENT_SIMULATION` | não | `true` | `true` | `false` | não | Proibida em prod |
| `SENHAUNICA_*` | depende | credenciais dev | credenciais homolog | credenciais prod | **sim** | OAuth USP |
| `PIX_*` / `BANK_SLIP_*` | depende | dev | homolog | prod | **sim** | Gateways |
| `PAYMENT_FOREIGNER_CNPJ` / `PAYMENT_FOREIGNER_NAME` | não | CNPJ IME-USP | CNPJ IME-USP | CNPJ IME-USP | não | Pagador institucional de estrangeiro sem CPF |
| `MAIL_*` | depende | `MAIL_DRIVER=log` | SMTP real | SMTP real | **sim** | Notificações |
| `PSEUDONYMIZATION_KEYS` | sim (homolog/prod) | vazio (chave derivada) | mapa JSON | mapa JSON | **sim** | Custódia de chave; ver abaixo |
| `PSEUDONYMIZATION_ACTIVE_VERSION` | sim (homolog/prod) | `dev`/vazio | versão ativa | versão ativa | não | Deve existir em `PSEUDONYMIZATION_KEYS` |
| `PAYMENT_GATEWAY_FAKE` | não | `false` | `false` | `false` | não | Só teste |

### Custódia de chave de pseudonimização

A pseudonimização (`RGN-015`/`RRS-005`) é reversível somente sob custódia de
chave. O payload original é cifrado com AES-256-GCM em `SubjectPseudonym`; o
banco guarda apenas a `key_version`, **nunca a chave**.

- **Formato de `PSEUDONYMIZATION_KEYS`:** JSON
  `{"1":"base64:<32 bytes>","2":"base64:<32 bytes>"}`. Cada chave deve ter
  exatamente 32 bytes (base64, hex ou texto; prefixo `base64:` é aceito).
- **Fail-closed:** em `homolog`/`prod`, o boot aborta com `ImproperlyConfigured`
  se `PSEUDONYMIZATION_ACTIVE_VERSION` estiver ausente ou não existir no mapa.
  Em dev, sem chave configurada, é derivada uma chave local determinística.
- **Custódia separada:** a chave é mantida fora do banco, com acesso restrito e
  separado entre a equipe de segurança e o DBA (dois cofres/segredos
  independentes). Não anexe as chaves ao backup do banco.
- **Backup cifrado independente:** mantenha uma cópia cifrada das chaves em
  cofre separado do backup do MariaDB; a retenção da PII pseudonimizada depende
  da chave, então a perda da chave equivale à perda do lastro recuperável.
- **Rotação:** use `manage.py rotate_pseudonymization_key --actor <admin>
  --reason <motivo> --to-version <nova> --confirm`. A versão antiga não deve ser
  removida do mapa até todos os payloads serem re-cifrados.
- **Acesso auditado:** cada reidentificação/rotação grava `PseudonymAccessLog`
  e `ApplicationEvent`; reidentificação exige `--actor` Administrador,
  `--reason`, `--dsar-id` e `--approval-id`.


### MariaDB 10.5.21

- **SGBD oficial:** MariaDB 10.5.21 em dev, testes, E2E, CI, homologação e
  produção (ver `docs/adr/ADR-001-mariadb-10-5-e-django-5-2-lts.md`).
- `DB_CONNECTION=mysql` (ou `mariadb`) usa **PyMySQL**, driver puro-Python já
  incluído na imagem de runtime; não é preciso instalar `mysqlclient`.
- A imagem de runtime inclui `mariadb-client` para `mysqldump`/`mysql`
  (backup e restore). PostgreSQL foi removido das stacks, do CI e das
  dependências.
- Ajuste `DB_PORT` (padrão `3306`) e informe `DB_NAME`/`DB_USER`/`DB_PASSWORD`
  do schema do projeto.
- **Risco aceito (EOL):** o MariaDB 10.5 está em fim de vida upstream; a
  permanência é uma restrição institucional do IME-USP. O upgrade de major exige
  novo ADR, ensaio de cutover e revalidação de todas as constraints.

Segredos ficam no Portainer por enquanto. A estrutura permite migrar para um
secret manager no futuro sem renomear variáveis.

### Como trocar segredos no futuro

1. Gere o novo valor fora do repositório (ex.: `python -c "import secrets;
   print(secrets.token_urlsafe(64))"`).
2. Atualize a variável no campo *Environment variables* da stack no Portainer.
3. Faça redeploy da stack (o Portainer recria os containers com o novo valor).
4. Valide login, e-mails e integrações afetadas; acompanhe os logs.
5. Revogue o segredo antigo no provedor (SMTP, WSSPIX, Senha Única etc.).
6. Para migrar a um secret manager: crie os secrets com os **mesmos nomes** e
   troque a origem no deploy, sem alterar o restante do contrato.

---

## 4. Checklist do Portainer

1. Criar a rede externa `web` (se ainda não existir):
   `docker network create web`
2. Criar a stack da aplicação apontando para `docker-compose.yml` deste
   repositório (branch `main`).
3. Configurar **todas** as variáveis no campo *Environment variables* da stack
   (não usar `.env` no servidor). Base: `.env.example`.
4. Definir `APP_IMAGE` com a tag imutável `ghcr.io/ime-usp-br/sistema_cea:<sha>`
   publicada pelo CI (o compose falha cedo se faltar; não há `build:`).
5. Definir `DB_HOST` com o domínio do banco **daquele ambiente**.
6. Em homolog/prod, usar `APP_URL`, `ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS`
   do domínio canônico (`https://cea.sistemas.ime.usp.br` em produção).
7. Configurar o Proxy Host no NPM (seção 5).
8. Fazer `pull` da imagem, subir a stack e validar o healthcheck
   (`make health` ou `docker inspect --format '{{.State.Health.Status}}' <container>`).
9. Rodar/confirmar migrações (`RUN_MIGRATIONS=true` no boot ou `make migrate`).
10. Smoke test: abrir a URL pública, login e uma rota autenticada.
11. Registrar: nome da stack, ambiente, domínio, SHA/digest da imagem
    (`APP_IMAGE`), `GIT_SHA` do log de boot e data.

Observações:

- O compose não tem `name` hardcoded; o nome da stack no Portainer é a
  identidade do projeto.
- A stack não contém banco, não publica portas, não usa bind mount de código,
  não tem `build:` e não inclui segredos/serviços do `beszel-agent`.

---

## 5. Checklist do NPM

Para cada ambiente, criar um **Proxy Host**:

| Campo | dev | homologação | produção |
|---|---|---|---|
| Domain Names | `dev.<dominio>` | `homolog.<dominio>` | `cea.sistemas.ime.usp.br` |
| Scheme | `http` | `http` | `http` |
| Forward Hostname | `sistema-cea-dev-web` | `sistema-cea-homolog-web` | `sistema-cea-prod-web` |
| Forward Port | `${WEB_PORT}` (8000) | `${WEB_PORT}` | `${WEB_PORT}` |
| Block Common Exploits | sim | sim | sim |
| Websockets Support | conforme necessidade | conforme necessidade | conforme necessidade |

- TLS: certificado do ambiente, redirecionar HTTP→HTTPS, HSTS em homolog/prod.
  Produção usa `https://cea.sistemas.ime.usp.br`.
- `client_max_body_size`: compatível com uploads de anexos/PDF (ex.: `20m`,
  ajuste conforme o maior upload aceito).
- Timeouts de proxy compatíveis com geração de PDF/relatórios.
- Headers: o NPM deve enviar/sobrescrever `X-Forwarded-Proto` e
  `X-Forwarded-For`. A aplicação confia no proxy via
  `SECURE_PROXY_SSL_HEADER`, `CSRF_TRUSTED_ORIGINS` e
  `RATE_LIMIT_TRUST_X_FORWARDED_FOR=True`. Sem essa confiança, o webhook M2M
  do Pix pode sofrer 429 artificial por compartilhar o IP do proxy (`API-006`).
- Se a USP informar o IP fixo do WSPIX, preencha `PIX_WEBHOOK_ALLOWED_IPS`
  como defesa em profundidade. Vazio = aceita qualquer origem com token válido.
- O NPM **não** expõe banco. O banco tem domínio e porta próprios.
- Não aponte o Proxy Host para nome de container instável: use o alias
  `sistema-cea-<env>-web`.
- O NPM não é alterado automaticamente por este repositório; configure pela UI.

---

## 6. Banco externo (responsabilidade da infraestrutura)

Em cada ambiente existe uma stack de banco dedicada, compartilhada por todos os
projetos daquele ambiente, gerenciada pela infraestrutura, com domínio próprio
(`db-dev.<dominio>`, `db-homolog.<dominio>`, `db.<dominio>`).

O projeto **não** cria, sobe ou gerencia essa stack. Ele conhece apenas host,
porta, nome do banco, usuário e senha.

### Como solicitar banco/usuário à infra

1. Informe projeto (`sistema-cea`), ambiente e nome desejado do banco/usuário.
2. Peça permissões de leitura/escrita no schema do projeto e permissão para
   `CREATE`/`ALTER` (necessário para migrações).
3. Peça o **domínio DNS** do banco acessível a partir dos containers da
   aplicação, com a porta liberada.
4. Peça que o backup central da infra contemple este banco.
5. Registre o domínio na tabela de ambientes (sem credenciais).

### Validar o DNS do banco dentro do container

```bash
docker compose exec web getent hosts "$DB_HOST"
docker compose exec web /app/scripts/wait-for-db.sh
```

Se o domínio não resolver dentro do container, a infra deve fornecer DNS
interno ou endereço acessível. **Não use `extra_hosts` em produção.**

### Regras

- `DB_HOST` não pode ser `db`, `mysql`, `postgres`, `mariadb`, `localhost` ou
  nome de serviço Compose (o entrypoint recusa em deploy).
- Sem `depends_on` de banco; sem rede `db`; sem alias de banco.
- O banco não usa a rede `web`.

---

## 7. Migrações

- `RUN_MIGRATIONS=true` (padrão) faz o entrypoint do serviço **web** rodar
  `migrate` no boot, protegido por `GET_LOCK("cea-migrations")` no MariaDB
  para evitar corrida entre réplicas.
- O **worker** nunca roda migrações.
- Em produção, garanta **uma réplica web** durante o boot ou dispare as
  migrações manualmente antes de escalar:

```bash
make migrate
```

- Rollback de migração é responsabilidade do deploy; mantenha backup antes de
  migrações destrutivas.

---

## 8. Healthcheck

O healthcheck consulta `/health/live/` dentro do container,
enviando `Host` igual ao primeiro item de `ALLOWED_HOSTS` (para funcionar com
`ALLOWED_HOSTS` restritivo). Use `HEALTHCHECK_HOST` para sobrescrever.

```bash
make health
docker inspect --format '{{json .State.Health}}' sistema-cea-prod-web
```

O entrypoint só inicia o servidor após o banco externo responder em
`DB_HOST:DB_PORT` (retry/timeout configuráveis em `DB_WAIT_TIMEOUT` e
`DB_WAIT_INTERVAL`). Em timeout, o container falha com mensagem clara.

---

## 9. Backup e restore

Scripts: [`scripts/backup-db.sh`](../../scripts/backup-db.sh) e
[`scripts/restore-db.sh`](../../scripts/restore-db.sh).

- Funcionam contra o banco externo por domínio, no host ou dentro do container
  (desde que `mysqldump`/`mysql` estejam disponíveis; a imagem de runtime inclui
  `mariadb-client`).
- Senha por `MYSQL_PWD`, nunca em argumento de linha de comando.
- Backup: `<PROJECT_NAME>-<APP_ENV>-<DB_NAME>-YYYYmmdd-HHMMSS.sql.gz` +
  `.sha256`, em `BACKUP_DIR` (volume `backups`), com retenção por
  `BACKUP_RETENTION_DAYS`.

```bash
# dentro do container web (volume /app/backups)
make backup-db

# restore (destrutivo; pede confirmação)
make restore-db FILE=backups/sistema-cea-dev-sistema_cea-20260101-030000.sql.gz

# em produção, além da confirmação interativa:
make restore-db FILE=backups/... RESTORE_ARGS=--confirm-prod
# ou RESTORE_CONFIRM=yes scripts/restore-db.sh arquivo.sql.gz --confirm-prod
```

Política e continuidade (`DEC-048`):

- **Escopo oficial:** a TI do IME-USP mantém backup diário/offsite do MariaDB
  externo, do volume `media/` do host Docker (anexos, submissões, PDFs) e uma
  cópia cifrada das variáveis do Portainer. Os scripts deste repositório
  **complementam** (não substituem) o backup central.
- **Retenção local:** `BACKUP_RETENTION_DAYS` (padrão 7 dias).
- **RPO alvo:** até 24 h (último backup diário offsite). **RTO alvo:** até 4 h
  para restaurar banco + `media/` + envs e validar o serviço, condicionado à
  infraestrutura. Os valores são alvo do projeto; a confirmação formal é da TI.
- **Ensaio de DR:** trimestralmente, restaurar o MariaDB e uma amostra de
  `media/` em ambiente de homologação descartável; validar contagens, login,
  download de anexo/comprovante, emissão de Pix/boleto em modo fake e descartar
  o ambiente. Registrar data, duração, checksum e responsável. O roteiro
  completo (dry-run do legado, restore, smoke e checklist dos 7 critérios)
  está em [`../CUTOVER_DR.md`](../CUTOVER_DR.md).
- **Verificação de integridade:** o backup gera `.sha256`; confira antes de
  qualquer restore. O backup nunca é apagado pelo restore.
- **`media/`:** como o volume não está no dump SQL, o restore de banco e o
  restore do volume `media/` devem ser coordenados para o mesmo ponto no tempo.

> Aviso: `make restore-db` monta o arquivo do host em `/restore` e executa o
> script dentro do container. O arquivo precisa existir no host.

---

## 10. Operação local

```bash
cp .env.example .env          # apenas local; o deploy usa o Portainer
# edite DB_HOST/credenciais do ambiente de dev
chmod 600 .env                # o entrypoint reforça esta permissão no boot

make config                   # valida a stack
make config-monitoring        # valida stack + overlay do beszel-agent
make prod-check               # anti-padrões (banco/portas/bind/build/segredos)
make pull                     # puxa APP_IMAGE imutável
make up                       # sobe a stack sem build local
make health
make logs
make test                     # pytest em stack isolada (banco efêmero)
make test-e2e                 # Playwright em stack descartável
make down
```

O `.env` local contém segredos e deve ser legível apenas pelo dono. O
entrypoint aplica `chmod 600 /app/.env` no boot (quando o arquivo existe); o
deploy em Portainer não cria `.env` e recebe os valores por variáveis de
ambiente.

Hot reload local (opcional, fora do contrato de deploy):

```bash
make up-local                 # docker-compose.yml + docker-compose.local.yml
```

Monitoramento opcional (fora da stack principal):

```bash
BESZEL_KEY=... BESZEL_TOKEN=... \
  docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

O `beszel-agent` não está no `docker-compose.yml`; `KEY`/`TOKEN` são exigidos
como variáveis (`${BESZEL_KEY:?}` / `${BESZEL_TOKEN:?}`) e o estado fica em
volume nomeado. O `prod-check` valida apenas a stack principal, que deve passar
100% sem o overlay.

`docker-compose.local.yml` é o **único** overlay de desenvolvimento com bind
mount de código (porta em loopback). Não é usado no Portainer. O
`docker-compose.e2e.host.yml` também publica portas em loopback, mas apenas para
o CI executar o Playwright no host.

Stacks de teste:

- `docker-compose.test.yml`: pytest de unidade/integração, banco efêmero
  interno, rede isolada, sem portas.
- `docker-compose.e2e.yml` + `docker-compose.e2e.host.yml`: Playwright em stack
  descartável (também com banco efêmero). O override `.host.yml` publica portas
  apenas em loopback para o CI rodar o pytest no host.

---

## 11. Branch e produção

- Branch alvo: **`main`** (branch atual). `main`/`master` é a referência
  estável; demais branches são temporárias.
- Não há `docs/deploy/BRANCHES.md` nem documento vivo de mapeamento.
- Produção canônica = branch `main` nesta stack.
- Produção temporária em outra branch/infra (se existir): **não alterada** por
  este padrão. O cutover (dados, DNS, NPM, segredos, migrações, janela e
  rollback) é registrado apenas no relatório de execução.

---

## 12. Troubleshooting

| Sintoma | Causa provável | Ação |
|---|---|---|
| `DB_HOST não definido` / compose falha com `defina DB_HOST` | variável ausente no Portainer | Preencher no campo *Environment variables* |
| `DB_HOST='db' não é um domínio` | host de serviço Compose | Trocar pelo domínio `db-<env>.<dominio>` |
| `banco ... não respondeu em Ns` | DNS/porta/firewall | Validar `getent hosts`; pedir liberação à infra |
| `502 Bad Gateway` no NPM | alias/rede errados | Confirmar alias `sistema-cea-<env>-web` e rede `web` |
| Healthcheck `unhealthy` | app não iniciou (migração/erro) | `make logs`; verificar migrations/credenciais |
| `CSRF verification failed` | origem HTTPS fora de `CSRF_TRUSTED_ORIGINS` | Ajustar a variável |
| `DEBUG=true` recusado em homolog/prod | guard do settings | Definir `DEBUG=false` e `DJANGO_ENV=production` |
| `ALLOW_PAYMENT_SIMULATION` recusada em prod | guard `DEC-049` | Desligar a flag; simulação só em dev/homolog |
| `defina APP_IMAGE` no compose | imagem imutável obrigatória | Definir `APP_IMAGE=ghcr.io/...:<sha>` no Portainer |
| `defina BESZEL_KEY/TOKEN` | overlay de monitoramento sem segredos | Definir as variáveis ou não usar o overlay |
| Webhook Pix com 429 atrás do NPM | `RATE_LIMIT_TRUST_X_FORWARDED_FOR=False` | Definir `True` e garantir XFF do NPM (`API-006`) |
| Webhook Pix com 403 | IP fora de `PIX_WEBHOOK_ALLOWED_IPS` | Ajustar allowlist ou esvaziar (token continua obrigatório) |
| Backup falha com `mysqldump não encontrado` | rodando fora da imagem sem cliente | Rodar via `make backup-db` (container) |
| `prod-check` acusa bind/porta/build/segredo | overlay local ou beszel no compose principal | Usar apenas `docker-compose.yml`; beszel no overlay |
| `Error loading MySQLdb module` | imagem sem driver MySQL | Use a imagem deste repositório (inclui PyMySQL) |

---

## 13. Legado

O `docs/deploy/_legacy/` guarda o compose antigo que continha o serviço `db` e
o volume `postgres_data` (arquivado, não usado). Não havia
`docker-compose.db.yml` no repositório.

Não crie `docker-compose.db.yml`, serviço `db`, rede `db` nem alias de banco.

### 8.1 Endpoints de saúde

- `/health/live/`: processo web vivo (usado pelo Docker healthcheck).
- `/health/ready/`: MariaDB + Redis + escrita/leitura em `MEDIA_ROOT`; responde
  `503` e `{"status":"degraded"}` quando alguma dependência falha.

Use `/health/ready/` no monitoramento externo (Beszel/uptime) e mantenha o
`/health/live/` no healthcheck do container para não reiniciar por Redis lento.

### 8.2 Beat e limites

O serviço `beat` é obrigatório e deve ter **uma única réplica**. Ajuste com
`BEAT_MEM_LIMIT`/`BEAT_CPUS`, `WORKER_MEM_LIMIT`/`WORKER_CPUS`,
`WEB_MEM_LIMIT`/`WEB_CPUS`, `GUNICORN_TIMEOUT`, `CELERY_CONCURRENCY` e
`CELERY_MAX_TASKS_PER_CHILD`. O Redis opera com `maxmemory 256mb` e política
`allkeys-lru`.
