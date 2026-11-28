# Plano de Implementação — Reformulação Normativa do Sistema Inscrições CEA

| Campo | Valor |
|---|---|
| **Baseline de partida** | `main` @ `6651a0332120c79fa58fd37339c61d0006b61fea` |
| **Branch dedicada única** | `feat/reformulacao-normativa-cea` (criada a partir do `HEAD` da `main`, com commits atômicos por etapa) |
| **SGBD oficial (100%)** | **MariaDB 10.5.21** sobre **Django 5.2 LTS** (remoção de PostgreSQL do CI e das stacks de teste/E2E) |
| **Cenário de estreia** | Banco novo + importação do legado Laravel (sem base Django real em produção; migrations de transição mantidas para dev/homolog/reprodutibilidade) |
| **Fontes normativas** | `regras-normativas.md` (v1.2), `registro-de-decisoes.md` (`DEC-001`–`DEC-053`, `DEC-TEC-001`–`DEC-TEC-007`), `auditoria-especificacao-normativa.md` (`AUD-SPEC-049`–`AUD-SPEC-068`) e **Resoluções Finais de 28/11/2026** (Seção 1 abaixo) |
| **Política de documentação** | **Zero dívida documental:** toda etapa atualiza os documentos versionados impactados; arquivos em `docs/auditoria/**` (não commitados) permanecem **intocados** |

---

## 1. Contrato de Resoluções Finais (Fechamento da Auditoria v1.2)

Antes de codar, ficam consolidados os fechamentos aprovados que complementam a v1.2 e eliminam 100% das ambiguidades (`AUD-SPEC-049`–`AUD-SPEC-068`):

1. **Devolução (estorno) e crédito de R$ 60 (`1a=A`, `1b=A`, `1c=A`, `5=A`):**
   * **Diferença de R$ 60 na troca Consulta → Projeto:** não existe devolução em dinheiro enquanto a inscrição estiver ativa; o valor sempre amortiza a Taxa de Projeto (`R$ 250 − R$ 60 = R$ 190`). Só há devolução se a inscrição for cancelada, não aprovada ou se houver pagamento em dobro.
   * **Bloqueio em inscrição em andamento:** nenhuma devolução pode reduzir a taxa inicial abaixo do devido enquanto a inscrição estiver ativa/em andamento — devolução livre apenas para excedentes/pagamentos em dobro ou inscrições já encerradas (`canceled` / `not_approved`).
   * **Inscrição já aprovada (`approved_as_*`):** para devolver o valor principal de uma inscrição já aprovada, a Secretaria deve primeiro **cancelar** a inscrição (devolução de pagamento em dobro/excedente continua liberada sem alterar a aprovação).
   * **Base do crédito de R$ 60:** soma líquida efetivamente recebida em `application_fee + supplement_fee >= R$ 140,00` (cobrindo ida-e-volta Projeto R$ 80 → Consulta + R$ 60 → Projeto).
2. **Troca Boleto → Pix (`2=A`):** só libera Pix se `cancelarBoleto` confirmar `C` **ou** se o WS-Boleto estiver **totalmente indisponível** (ambos `cancelarBoleto` e `obterSituacao` falharem). Se `obterSituacao` confirmar `P`, baixa o boleto e bloqueia o Pix; se confirmar `E`/`V` (serviço online e boleto ainda ativo), **bloqueia** a geração do Pix e orienta revisão/atendimento.
3. **Auditoria em transições terminais (`3=A`):** em toda decisão final ou encerramento (`approved_as_project`, `approved_as_consultation`, `not_approved`, `canceled`), encerrar automaticamente qualquer `DatasetAuditSubmission` vigente (`is_current=False`, `current_unique_lock=NULL`), preservando histórico somente leitura e `dataset_audit_state` factual (exceto `approved_as_consultation` → `not_required`), usando `select_for_update()` na `ServiceApplication` para serializar Parecer Final × Revisão.
4. **Atendimento e transferência (`4a=A`, `4b=A`):**
   * Consulta em `awaiting_consultation_result` com feedback `consultation_completed` transferida de semestre **preserva** a reunião/feedback no novo semestre (aguardando apenas a decisão, simétrico ao Projeto com `screening_completed`).
   * Removida a aresta `awaiting_screening_scheduling --> not_approved`: "Não aprovado" exige encontro realizado ou falta registrada em encontro agendado (`*_not_completed`); desistência/abandono antes de agendar usa `canceled`.
5. **Resoluções técnicas em bloco (Bloco 3 aprovado):**
   * `idempotency_key` única por **tentativa/intenção** (UUID/sequência gerada antes do gateway), mantendo unicidade de intenção aberta (`created`/`active`) via `active_unique_fee_token` + `CheckConstraint` (`AUD-SPEC-049`);
   * Isenção (`RN-022`) reutiliza checagem de `RN-018` (aborta em boleto `P`, bloqueia em `requires_review`/parcial) (`AUD-SPEC-053`);
   * Default de `ServiceApplication.lifecycle_status` alterado para `awaiting_payment` e remoção de `submitted`/`dataset_rejected_pending_resolution` de importadores, fixtures e comandos (`AUD-SPEC-054`);
   * Deduplicação/guarda contra recursão no webhook Pix por `pix_reference` quando `?verificar=1` re-disparar webhook + tabela de ownership de `processing_state` (`AUD-SPEC-055`, `AUD-SPEC-063`);
   * Nomes reais de colunas (`AcademicTerm.teaching_start_date/teaching_end_date` e `submission_start_date/submission_end_date`, `FileAsset.size_bytes`, `NotificationDispatch.template`), SQL real (`AND`/`OR`) nas constraints, e proibição explícita de `select_for_update(skip_locked=True)` no MariaDB 10.5 (`AUD-SPEC-056`, `059`, `067`, `068`);
   * Cobertura explícita de `API-004`, `007`, `008`, `009`, `012`, `013`, `014`, `015` nos critérios de aceite (`AUD-SPEC-057`) e `DatasetAuditState` inicial padronizado (`not_required` para Consulta; `NULL` antes de seleção em Projeto) (`AUD-SPEC-065`).

---

## 2. Estratégia SOTA de Execução, Branching e Gates de Qualidade

### 2.1 Disciplina de Branch e Commits
```bash
git checkout main
git checkout -b feat/reformulacao-normativa-cea
```
* **Uma única branch dedicada** com **checkpoints imutáveis por etapa** (Conventional Commits: `feat(...)`, `fix(...)`, `refactor(...)`, `security(...)`, `docs(...)`, `ci(...)`, `test(...)`).
* **Regra de Verde Contínuo:** nenhuma etapa avança para a seguinte sem que **100% da suíte anterior + novos testes da etapa + lint + mypy + atualização documental** estejam passando.
* **Estratégia *Contract-First & Red-Green-Refactor*:** em cada etapa, os testes de regressão dos comportamentos novos e das bordas (inclusive reescrita de testes antigos que codificam defeitos) são escritos junto com a mudança de código, e validados sobre **MariaDB 10.5.21 real** (nunca SQLite).

### 2.2 Gate Padrão de Saída (*Definition of Done* de toda Etapa)
Executado dentro do container de testes com MariaDB 10.5.21:
1. `ruff check .` (incluindo regras `S`/`DJ` após Etapa P2-2) — 0 erros;
2. `mypy .` — 0 erros;
3. `pytest` completo (unidade + integração + `TransactionTestCase` de concorrência sobre MariaDB 10.5) — 100% verde;
4. Meta-testes de rastreabilidade (`apps/base/tests.py`) após rodar `python scripts/gen_test_inventory.py` e `python scripts/gen_test_traceability.py` — 100% sincronizado;
5. Suíte E2E Playwright (P0 ou arquivo da etapa) sobre MariaDB 10.5 quando a etapa alterar rotas, templates, auth ou fluxos de UI;
6. Documentação versionada da etapa atualizada no mesmo commit/checkpoint.

### 2.3 Mapa de Dependências (DAG das Ondas de Prioridade)

```text
[P0-1: Fundação MariaDB 10.5 + CI + ADRs]
        │
        ├──► [P0-2: Segurança Crítica, Auth USP, Admin Blindado & Conflito de Interesse]
        │           │
        └──► [P0-3: Schema, Constraints MariaDB 10.5, Protocolo, Semestres & Dono Único de Estado]
                    │
                    ├──► [P0-4: Núcleo Financeiro Modular, Valor Recebido, Gateways Pix/Boleto, Isenção & Devolução]
                    │           │
                    │           └──► [P0-5: Novo Fluxo Acadêmico 09/11 (Triagem → Levas → Auditoria → Parecer) + Modalidade/Transferência/Cancelamento/Lixeira]
                    │                       │
                    │                       ├──► [P1-1: Confiabilidade Assíncrona (Celery Beat, Outbox, Notificações, Anexos Worker & Observabilidade)]
                    │                       ├──► [P1-2: Importação Legada SQL/JSON Segura & Resgate 2 Fatores]
                    │                       ├──► [P1-3: Relatórios, Paginação, Busca, Performance N+1 & Privacidade/LGPD]
                    │                       └──► [P1-4: Entrega Imutável GHCR, Paridade Homolog/Prod, Domínio & Beszel]
                    │                                   │
                    └───────────────────────────────────┴──► [P2-1: Acessibilidade WCAG 2.1/2.2 AA, Higiene UI/JS & Erros Próprios]
                                                                    │
                                                                    └──► [P2-2: Limpeza Final, Hardening CI/Docker, Fechamento Documental & Ensaio de Cutover]
```

---

## 3. Fases de Implementação Priorizadas

---

### ONDA P0 — BLOQUEANTES (Fundações, Segurança Crítica, Integridade de Dados, Financeiro e Fluxo 09/11)

---

#### Etapa P0-1 — Fundação MariaDB 10.5.21, Stacks de Teste/E2E e Estrutura de ADRs
* **Prioridade:** Bloqueante (P0) | **Dependências:** Nenhuma
* **Cobre:** `DEC-046`, `DEC-TEC-007`, `RN-041(a)`, `MIG-008`, `MIG-009`, `QA-010`, `AUD-SPEC-068`
* **Objetivo:** Trocar 100% das stacks de teste, E2E, CI e empacotamento para **MariaDB 10.5.21** desde o dia 1, garantindo que toda constraint, lock e migration escrita nas próximas etapas seja validada no motor real de produção do IME-USP.

**Tarefas de Implementação:**
1. **Stacks e Container:**
   * `docker/Dockerfile`: remover repositório PGDG / `postgresql-client-17`; instalar `mariadb-client` (compatível com `scripts/backup-db.sh` e `restore-db.sh`).
   * `docker-compose.test.yml` e `docker-compose.e2e.yml`: trocar `postgres:17-alpine` por `mariadb:10.5.21` (com charset `utf8mb4` / collation `utf8mb4_unicode_ci`), ajustar `DB_CONNECTION=mysql`, `DB_PORT=3306`, `DATABASE_URL=mysql://...`, `healthcheck` com `mysqladmin ping` e definir `APP_ENV=test` explicitamente em `docker-compose.e2e.yml`.
   * `docker-compose.yml` e `.env.example`: mudar defaults para `DB_CONNECTION=mysql` e `DB_PORT=3306`.
   * `pyproject.toml`: fixar `django = "^5.2"` (LTS compatível com MariaDB 10.5), manter `pymysql` e remover `psycopg` (se não mais utilizado) e `replicado-python` (`T-04.5`).
2. **Settings (`core/settings.py`):**
   * Proibir fallback silencioso para SQLite quando `APP_ENV in {'homolog', 'prod'}` ou quando `PYTEST_CURRENT_TEST` estiver ativo sem banco MariaDB configurado.
   * Em `APP_ENV in {'homolog', 'prod'}`, falhar no boot (`ImproperlyConfigured`) se o engine não for `mysql`/MariaDB.
   * Configurar `OPTIONS` de MariaDB (`init_command: "SET sql_mode='STRICT_TRANS_TABLES'"`, `charset: "utf8mb4"`, `connect_timeout`, `read_timeout`), `CONN_MAX_AGE=60`, `CONN_HEALTH_CHECKS=True`.
3. **CI (`.github/workflows/ci.yml`):**
   * Substituir service `postgres:17-alpine` por `mariadb:10.5.21` (porta `3306`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, healthcheck `mysqladmin ping`).
   * Adicionar `concurrency`, `permissions: contents: read`, `timeout-minutes` e cache Poetry.
4. **Estrutura de ADRs:** criar `docs/adr/` e gravar `ADR-001-mariadb-10-5-e-django-5-2-lts.md` e `ADR-002-monolito-modular-e-dono-unico-de-estado.md`.

**Testes e Garantia Anti-Regressão (Etapa P0-1):**
* **Happy Path:** toda a suíte existente (`apps/**`) executando e passando 100% sobre MariaDB 10.5.21; `docker compose -f docker-compose.test.yml` e `./scripts/run_e2e.sh -m p0` verdes sobre MariaDB 10.5.21.
* **Bordas & Negativos (novos testes em `apps/base/test_settings_db.py`):**
  * Boot em `APP_ENV=prod` ou `homolog` sem `DB_HOST`/`DATABASE_URL` lança `ImproperlyConfigured` (sem cair em SQLite);
  * Boot em `APP_ENV=prod` ou `homolog` com `DB_CONNECTION=postgres` lança `ImproperlyConfigured`;
  * Verificar que `scripts/backup-db.sh` e `scripts/restore-db.sh` funcionam contra o container MariaDB 10.5 de teste.

**Documentação da Etapa (Zero Doc Debt):**
* Atualizar `README.md` (remover texto genérico "Python USP Starter Kit" e referências a Sybase/Replicado; refletir Inscrições CEA + MariaDB 10.5);
* Atualizar `docs/deploy/README.md` (defaults MariaDB 10.5, `mariadb-client`, EOL documentado como risco aceito);
* Criar `docs/adr/README.md`, `ADR-001` e `ADR-002`;
* Marcar `docs/LEVANTAMENTO_LEGADO_VS_NOVO.md` e `docs/LEVANTAMENTO_PROCESSOS_E2E.md` com banner explícito no topo indicando **Documento Histórico / Arquivado (substituído pela especificação normativa pós-auditoria)**;
* Atualizar `docs/TEST_INVENTORY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` 100% verdes em MariaDB 10.5.21; E2E P0 verde em MariaDB 10.5.21; `scripts/backup-db.sh` validado em teste.

---

#### Etapa P0-2 — Segurança Crítica, Autenticação USP, Blindagem do Admin e Conflito de Interesse
* **Prioridade:** Bloqueante (P0) | **Dependências:** `P0-1`
* **Cobre:** `RN-001`–`RN-005`, `DEC-014`, `DEC-027`–`DEC-032`, `DEC-053`, `DEC-TEC-003`, `SEC F-001..025`, `PRI-004`, `API-004`, `API-008`, `AUD-SPEC-059`
* **Objetivo:** Fechar todas as vulnerabilidades P0/P1 de autorização, IDOR, CSRF, autenticação privilegiada, bypass via Django Admin e auto-benefício antes de construir novos fluxos.

**Tarefas de Implementação:**
1. **IDORs e Controle por Objeto (`RN-003`, `RN-005`):**
   * `apps/bank_slips/views.py` (`BankSlipDownloadPdfView`): validar `owner == request.user` ou papel `SECRETARIAT`/`ADMINISTRATOR` (retornar 403/404 para outros candidatos e para `TEACHER`, com log de segurança).
   * `apps/pix/views.py` (`PixQrCodeImageView`): mesma restrição estrita por objeto/papel (bloquear `TEACHER` e terceiros).
   * `apps/documents/services.py` e `views.py`: adicionar parâmetro `can_view_financial: bool = False` a `render_application_full_pdf`; liberar `TEACHER` em `application_full_pdf` com `can_view_financial=False` (atualizar `templates/documents/application_full_pdf.html` para ocultar CPF, dados bancários, recibo e taxas); bloquear `TEACHER` (HTTP 403) em `payment_receipt_pdf`; usar streaming `FileResponse` em `application_attachment_download`.
2. **CSRF e Métodos Seguros (`T-03.2`):**
   * `apps/payments/views.py` (`RefundActionView`) e `templates/payments/refund_request_list.html`: converter ações para **`POST` obrigatório com CSRF** (`GET` → HTTP 405).
   * `apps/base/views.py` (`logout_view`) e `templates/base/base.html`: converter logout para **`POST` com CSRF** (`GET` → HTTP 405).
3. **Autenticação Híbrida e Hardening (`RN-001`, `RN-002`, `T-03.3`–`T-03.5`):**
   * `apps/users/backends.py`:
     * Em `EmailVerifiedModelBackend`: quando `APP_ENV in {'homolog', 'prod'}`, recusar login local para qualquer conta com `role != CANDIDATE`, `is_staff=True` ou `is_superuser=True` (gate por `APP_ENV`, nunca `DEBUG`); exigir `is_email_verified=True` sem bypass para staff.
     * Em `CustomSenhaUnicaBackend`: validar `user.is_active` (se `False`, retornar `None` sem criar sessão); ler `settings.ADMIN_CODPES` (lista de Números USP) e promover a `role=ADMINISTRATOR`, `is_staff=True`, `is_superuser=True` (sem rebaixamento automático quando removido da env — `DEC-053`); não engolir exceções silenciosamente (logar com contexto estruturado).
   * `apps/users/forms.py` e `services.py`: aplicar `django.contrib.auth.password_validation.validate_password` no cadastro; passar `email` via sessão em `SignupDoneView` (remover `?email=` da querystring).
   * `core/urls.py`: em `APP_ENV in {'homolog', 'prod'}`, sobrescrever `/admin/login/` redirecionando para `users:senhaunica_login` preservando `next` (sem formulário de senha local).
   * `core/middleware.py`: remover `/admin/` de `EXEMPT_PREFIXES` para aplicar rate limiting em `/admin/login/`.
4. **Remoção da Secretaria do Admin e Blindagem de `ModelAdmin` (`RN-002`, `RN-013`, §4.3, `AUD-SPEC-059`):**
   * `apps/users/permissions_sync.py` + nova migration em `users`: revogar `is_staff=False` e remover o grupo `"Secretaria (admin restrito)"` de todos os usuários `SECRETARIAT`; retirar permissões de admin da migration `0004` para `secretariat` (manter RBAC interno para views).
   * Atualizar todos os `admin.py` (`applications`, `payments`, `pix`, `bank_slips`, `audits`, `meetings`, `terms`, `notifications`, `files`, `imports`):
     * `has_delete_permission = False` e remoção da ação `delete_selected` em todos os modelos de negócio/financeiro/trilha;
     * `has_add_permission = False` em `ServiceApplication`, `FeeRequirement`, `PaymentInstrument`, `PixPaymentInstrument`, `BankSlipPaymentInstrument`, `ManualPaymentConfirmation`, `RefundRequest`, `ApplicationEvent`, `DatasetAudit*`, `ProjectScreening`, `ConsultationMeeting`, `NotificationDispatch`, `FileAsset`;
     * `readonly_fields` exatos conforme §4.3 corrigido (`AcademicTerm` usando `teaching_start_date`, `teaching_end_date`, `submission_start_date`, `submission_end_date`; `FileAsset` usando `size_bytes`; `NotificationDispatch` usando `template`).
5. **Segregação de Conflito de Interesse (`RN-004`):**
   * Criar guarda centralizada `apps/users/permissions.py` (`assert_no_conflict_of_interest(actor, application, submission=None, target_user=None)`).
   * Unificar `RoleRequiredMixin` em `apps/users/mixins.py`, removendo as 3 cópias duplicadas em `audits/views.py`, `bank_slips/views.py`, `imports/views.py` (`T-01.5`).
6. **Hardening de Startup, TLS e Links Canônicos (`T-03.4`, `T-03.5`, `T-03.8`):**
   * `core/settings.py`: ler `APP_URL`, `ADMIN_CODPES`, `ALLOW_PAYMENT_SIMULATION`; startup *fail-fast* em `APP_ENV in {'homolog', 'prod'}` para `DEBUG=True`, `DJANGO_ENV != 'production'`, `ALLOWED_HOSTS` com `*`, `SECRET_KEY` curta/placeholder, `PIX_WEBHOOK_TOKEN` vazio/default, `MAIL_DRIVER=log/console` em `prod`, URLs de gateway `dev` em `prod`, e `ALLOW_PAYMENT_SIMULATION=True` em `prod`.
   * Ativar `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS` em `DJANGO_ENV == 'production'`.
   * Gerar URLs absolutas (verificação de e-mail, reset de senha, links de e-mail) a partir de `settings.APP_URL` (anti-Host Header Poisoning).
   * Bloquear comandos `seed_e2e`, `seed_demo`, `simulate_journey`, `inspect_application`, `e2e_cleanup --purge*` fora de `APP_ENV in {'dev', 'test'}`.

**Testes e Garantia Anti-Regressão (Etapa P0-2):**
* **Happy Paths:** `CT-RN-001` (Admin via `ADMIN_CODPES` + Senha Única), `CT-RN-002` (Docente baixa 1ª página e Ficha Completa sem CPF/financeiro), `CT-RN-003` (conflito de interesse), `CT-RN-004` (dono e Secretaria baixam boleto/QR/comprovante), logout via POST, cadastro com senha forte.
* **Bordas & Negativos (suíte de segurança dedicada em `apps/users/test_security_hardening.py` e `apps/documents/tests.py`):**
  * Candidato B tenta `/boleto/<id>/pdf/`, `/pix/<id>/qrcode/`, `/comprovante/`, `/anexo/` de Candidato A → 403/404;
  * Docente tenta `/comprovante/`, `/boleto/<id>/pdf/`, `/pix/<id>/qrcode/` de terceiro → 403; Docente dono de própria inscrição vê seu financeiro, mas não consegue avaliá-la;
  * Secretaria tenta `/admin/` → bloqueada; Admin no `/admin/` não consegue editar `lifecycle_status`/`amount`/`state` nem deletar registros;
  * Login local de `TEACHER`/`SECRETARIAT`/`ADMINISTRATOR` em `APP_ENV=homolog`/`prod` → negado; `/admin/login/` em `prod` redireciona para Senha Única com `next` e sofre rate limit;
  * Usuário `is_active=False` completando callback Senha Única → 403 sem sessão;
  * Remoção de `codpes` de `ADMIN_CODPES` não rebaixa automaticamente no login seguinte (`DEC-053`);
  * `GET` em `RefundActionView` e `logout` → 405; `POST` sem CSRF → 403;
  * Comandos `seed_*`/`simulate_journey`/`e2e_cleanup --purge*` em `APP_ENV=prod`/`homolog` → `CommandError`;
  * *Testes antigos a atualizar:* `apps/users/test_admin_permissions.py` (Secretaria agora fora do `/admin/`), `apps/base/test_admin_screens.py` (`TST-BASE-015`/`016` refletindo `has_add_permission=False` e `has_delete_permission=False`), `apps/documents/tests.py` (`TST-DOC-009` — Docente agora baixa Ficha Completa sem dados financeiros) e `apps/users/tests.py` (`TST-USER-015` — logout agora via POST).

**Documentação da Etapa:**
* Criar `docs/adr/ADR-003-auth-usp-admin-blindado-e-sigilo-docente.md`;
* Atualizar `docs/ARCHITECTURE.md` (matriz de papéis/permissões, Admin, PDFs), `docs/TEST_SCENARIOS.md` (`TS-SEC-*`, `TS-AUTH-*`), `.env.example` (`ADMIN_CODPES`, `ALLOW_PAYMENT_SIMULATION`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` (toda suíte + negativos de segurança) + `manage.py check --deploy` simulando `APP_ENV=prod` + E2E `test_security_e2e.py` e `test_auth_e2e.py` verdes.

---

#### Etapa P0-3 — Schema Canônico, Constraints MariaDB 10.5, Semestre Vigente, Protocolo e Dono Único de Estado
* **Prioridade:** Bloqueante (P0) | **Dependências:** `P0-1`, `P0-2`
* **Cobre:** `RN-006`–`RN-011`, `RN-014`, `RN-017` (schema), `DEC-002`, `DEC-017`–`DEC-019`, `DEC-038`, `DEC-TEC-001`, `DEC-TEC-002`, `AUD-SPEC-049`, `054`, `056`, `059`, `065`, `067`, `068`
* **Objetivo:** Estabelecer o schema definitivo com integridade física no MariaDB 10.5, protocolo `AAMMDDXXX`, semestre vigente explícito (`is_current`), regras de submissão (CPF externo + estrangeiro, janela *fail-closed*, aceite didático versionado, transação única) e o serviço central dono de estado (`ApplicationStateService`).

**Tarefas de Implementação:**
1. **Migrations de Esquema e Saneamento (ordem estrita para MariaDB 10.5):**
   * `terms`: adicionar `is_current` (default `False`) e `current_unique_lock` (`SmallIntegerField(null=True, unique=True)`), `CheckConstraint` `((is_current = True AND current_unique_lock = 1) OR (is_current = False AND current_unique_lock IS NULL))` e `CheckConstraint` de intervalos (`(teaching_start_date IS NULL OR teaching_end_date IS NULL OR teaching_end_date >= teaching_start_date)` e idem para `submission_*`). Data migration marca o semestre atual com `is_current=True`, `current_unique_lock=1`.
   * `applications`:
     * Atualizar enums `LifecycleStatus` (adicionar `awaiting_audit_selection`, `awaiting_final_decision`; alterar default para `AWAITING_PAYMENT`), `PaymentState` (adicionar `partially_refunded`), `DatasetAuditState` (adicionar `rejected`).
     * Adicionar campos `data_use_authorization_accepted_at`, `data_use_authorization_version`, `audit_selection_batch`, `selected_for_audit_at`, `is_foreigner_without_cpf` (exceção estrangeiro `RN-010`), `legacy_contact_email_norm`, `legacy_tax_id_norm` (indexados).
     * Alterar `ApplicationEvent.application` para `on_delete=models.PROTECT` e remover coluna redundante `ApplicationEvent.created_at` (mantendo `occurred_at`).
     * Data migration de transição (Seção 10.1): saneia `submitted` e `dataset_rejected_pending_resolution` / `rejected_pending_resolution` e aplica `CheckConstraint` final de `lifecycle_status`, `payment_state`, `dataset_audit_state` (SQL `AND`/`OR` puro, sem `submitted` nem `dataset_rejected_pending_resolution`).
     * Atualizar imediatamente `apps/imports/importers.py`, `apps/imports/management/commands/import_legacy_data.py`, `apps/imports/management/commands/e2e_create_imported_application.py` e fixtures para **não** gravar `submitted` (`AUD-SPEC-054`).
   * `payments`:
     * `FeeRequirement`: data migration de saneamento de eventuais duplicatas (Seção 10.1) + `UniqueConstraint(fields=["application", "fee_type"])` + `CheckConstraint(amount >= 0)` + `CheckConstraint(base_amount >= 0)`.
     * `PaymentInstrument`: remover índice único duplicado em `active_unique_fee_token` (manter apenas `UniqueConstraint`); data migration zerando `active_unique_fee_token` onde `state NOT IN ('created','active')`; `CheckConstraint` `((state IN ('created','active') AND active_unique_fee_token = fee_requirement_id) OR (state NOT IN ('created','active') AND active_unique_fee_token IS NULL))`; adicionar `idempotency_key = CharField(max_length=64, unique=True, null=True, blank=True)` (única **por intenção/tentativa**, `AUD-SPEC-049`).
     * `ManualPaymentConfirmation`: adicionar `received_amount = DecimalField(max_digits=10, decimal_places=2)` com data migration de backfill a partir de `payment_instrument.amount`.
   * `audits`: adicionar em `DatasetAuditSubmission` os campos `desidentification_declared` (`BooleanField(default=False)`), `is_current` (`BooleanField(default=False)`), `current_unique_lock` (`BigIntegerField(null=True, unique=True)`) + `CheckConstraint` de `state` e de unicidade de `is_current` por inscrição; data migration marcando a mais recente por inscrição.
   * `bank_slips`: adicionar `external_cancel_pending` (`BooleanField(default=False)`) e `CheckConstraint` de `bank_status IN ('E','P','V','C')`.
   * `pix`: adicionar `PixWebhookEvent.processing_state` (`received`, `verification_pending`, `confirmed`, `review`, `failed`) + `CheckConstraint` + backfill a partir de `processed`.
   * `files`: `CheckConstraint` de `purpose` fechado nos 7 valores canônicos.
   * `notifications`: adicionar `rendered_subject` e `rendered_body` em `NotificationDispatch`.
   * `reports`: criar modelo `FinancialExportAuditLog`.
2. **Semestre Vigente & Remoção do Signal Silencioso (`RN-006`, `DEC-018`):**
   * `apps/terms/models.py`: `AcademicTerm.current()` busca `filter(is_current=True).first()` (com cache Redis e fallback para último `(year, period)`).
   * `apps/terms/signals.py`: **remover** `migrate_pending_applications_on_new_term`; adicionar invalidação de cache Redis em `post_save`.
   * `apps/terms/views.py` e `templates/terms/term_list.html`: adicionar ação POST `"Definir como semestre vigente"` com confirmação e atualização atômica.
3. **Protocolo `AAMMDDXXX` e Criação Atômica (`RN-007`–`RN-011`, `T-02.4`):**
   * `apps/applications/services.py`:
     * `ProtocolGenerator.generate()`: prefixo `timezone.localdate().strftime("%y%m%d")` + 3 dígitos aleatórios via `secrets`, percorrendo e esgotando todas as **1.000 combinações diárias** (`000`–`999`) antes de lançar `ProtocolGenerationError`.
     * `ApplicationSubmissionService.create_application`: tudo em **uma única `transaction.atomic()`** (inscrição, catálogo, metadados de arquivo, taxa inicial, evento `application.created`), gravando `data_use_authorization_accepted_at`, `data_use_authorization_version`, `dataset_audit_state=NOT_REQUIRED` para Consulta e `NULL` para Projeto (`AUD-SPEC-065`), e disparando notificação exclusivamente via `transaction.on_commit()`.
   * `apps/applications/forms.py` e `views.py`:
     * Ignorar `term` manipulado no POST — usar sempre `AcademicTerm.current()` no servidor;
     * Janela de Projeto *fail-closed* (ambas `submission_start_date` e `submission_end_date` obrigatórias e contendo `localdate()`); Consulta contínua;
     * `tax_id` obrigatório para `owner.codpes is None`, salvo se marcar checkbox `"Sou estrangeiro sem CPF brasileiro"` (`is_foreigner_without_cpf=True`);
     * Exibir aviso amigável se candidato já possui inscrição `awaiting_payment` no semestre vigente (`RN-008`);
     * Preservar o texto original exato da cláusula didática CEA (`RN-011`).
4. **Dono Único de Estado (`T-01.2`):**
   * Criar `apps/applications/state_machine.py` (`ApplicationStateService`) centralizando transições validadas de `lifecycle_status`, `payment_state` e `dataset_audit_state` + `record_application_event` único em `apps/applications/events.py`, proibindo escrita ad-hoc nos demais apps.

**Testes e Garantia Anti-Regressão (Etapa P0-3):**
* **Happy Paths:** `CT-RN-005`, `CT-RN-006`, `CT-RN-007`, `CT-RN-008`, `CT-RN-009`.
* **Bordas & Concorrência (`TransactionTestCase` sobre MariaDB 10.5):**
  * Inserção direta violando cada `CheckConstraint` e `UniqueConstraint` (dois `is_current=True`, duas `application_fee`, instrumento `active` com token `NULL`, instrumento `paid` com token não-nulo, `lifecycle_status='submitted'`, `teaching_end_date < teaching_start_date`, `amount < 0`) → `IntegrityError`/`OperationalError` no MariaDB 10.5;
  * `ProtocolGenerator` simulando 999 protocolos ocupados no mesmo dia encontra o 1000º sem desistir em 100 tentativas; no 1001º lança `ProtocolGenerationError`;
  * Falha no meio de `create_application` (ex.: erro na criação da taxa) faz rollback completo sem deixar inscrição órfã;
  * Candidato externo sem CPF é rejeitado; externo marcando "Sou estrangeiro sem CPF" cria inscrição com cobrança automática bloqueada; USP com `codpes` cria sem CPF;
  * POST com `term` adulterado para período antigo ainda grava no semestre vigente;
  * Cadastrar semestre futuro não altera `AcademicTerm.current()` nem migra `transfer_pending`;
  * *Testes antigos a atualizar:* `apps/terms/test_current.py` (refletindo `is_current`), `apps/applications/tests/test_term_transfer_pending.py` (signal removido → migração explícita), `apps/applications/tests.py` (default `awaiting_payment`, `term` fixado no servidor, `tax_id` obrigatório para externo).

**Documentação da Etapa:**
* Atualizar `docs/DATABASE_SCHEMA.md` (remover `payment_events` inexistente; documentar `notification_dispatches`, `email_verification_tokens`, `financial_export_audit_logs`, todas as colunas e constraints MariaDB 10.5);
* Atualizar `docs/APPLICATION_VALIDATION_AND_TESTS.md` (CPF externo/USP/estrangeiro, janela *fail-closed*, cláusula versionada, aviso de múltiplas inscrições);
* Criar `docs/adr/ADR-004-constraints-mariadb-10-5-e-semestre-vigente.md`;
* Atualizar `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `migrate` limpo do zero e sobre banco populado em MariaDB 10.5.21; `ruff`, `mypy`, `pytest` + `TransactionTestCase` de constraints 100% verdes.

---

#### Etapa P0-4 — Núcleo Financeiro Modular, Valor Efetivo, Gateways Pix/Boleto, Isenção e Devolução
* **Prioridade:** Bloqueante (P0) | **Dependências:** `P0-2`, `P0-3`
* **Cobre:** `RN-014`–`RN-024`, `DEC-003`–`DEC-008`, `DEC-020`–`DEC-023`, `DEC-050`, `DEC-051`, `DEC-TEC-001(T-01.4)`, `API-001`–`003`, `API-006`, `API-007`, `API-009`–`011`, `API-013`, `API-014`, `AUD-SPEC-049`–`051`, `053`, `055`, `060`, `062`, `063`, `068`
* **Objetivo:** Refatorar `payments` em módulos coesos, implementar verdade financeira por valor efetivamente recebido, ordem segura banco→gateway, troca Boleto→Pix bloqueando boleto ativo, regeneração em 2 etapas, Verificação Ativa no webhook Pix com minimização de PII, isenção formal e devolução (parcial/total/negação/duplicidade) sem brechas contábeis.

**Tarefas de Implementação:**
1. **Modularização de `apps/payments/` (`T-01.4`):**
   * Fatiar `apps/payments/services.py` (952 linhas) em: `fees.py`, `instruments.py`, `manual.py`, `refunds.py`, `billing.py`, `modality.py`, `waiver.py`, mantendo re-exports temporários em `services.py` para compatibilidade controlada.
2. **Verdade Financeira por Saldo Líquido e Crédito com Lastro (`RN-015`, `RN-016`, `5=A`):**
   * `FeeRequirement.paid_amount` / `is_paid`: calcular saldo líquido da taxa (`soma efetivamente recebida nos instrumentos paid/manual_confirmed da taxa − devoluções executadas vinculadas a esses instrumentos`); `is_paid = True` apenas se `is_waived` ou `saldo_liquido >= amount`.
   * Crédito de R$ 60: exigir saldo líquido efetivamente recebido em `application_fee + supplement_fee >= R$ 140,00` (nunca sobre isenção ou pagamento menor).
   * `fee_status_label`: rotular `requires_review` como **`"Em revisão / Verificar"`** (nunca `"Cancelado"`).
3. **Ordem Canônica Banco → Gateway, Locks e Idempotência (`RN-017`, `API-001/002/010/011`):**
   * Definir interfaces ACL de domínio (`PixGatewayProtocol`, `BankSlipGatewayProtocol`) para desacoplar serviços centrais do vocabulário WSPIX/SOAP (`API-010`).
   * Em `instruments.py`: adquirir `select_for_update()` no registro pai (`FeeRequirement`/`ServiceApplication`) dentro de `atomic()` (sem `skip_locked`), persistir intenção `PaymentInstrument(state=CREATED, active_unique_fee_token=fee.pk, idempotency_key=uuid4().hex)`, **liberar lock**, chamar gateway, atualizar para `ACTIVE` (com `idfpix`/`codigoIDBoleto`) ou `FAILED` (zerando `active_unique_fee_token = NULL` na mesma operação). Tratar `IntegrityError` de forma idempotente.
   * Bloquear geração automática de Pix/Boleto para inscrições marcadas com `is_foreigner_without_cpf=True` (exibir orientação de atendimento pela Secretaria).
   * Enviar `codPesOrg` (WSPIX) e `numeroUspSacado` (WS-Boleto) quando `owner.codpes` existir e `tax_id` estiver vazio (`RN-010`).
   * Toda transição que sai de `created`/`active` (`paid`, `manual_confirmed`, `requires_review`, `canceled`, `expired`, `superseded`, `failed`) obrigatoriamente zera `active_unique_fee_token = NULL` na mesma atualização.
4. **WS-Boleto: Retorno Estruturado, Troca Boleto→Pix (`2=A`) e Regeneração em 2 Etapas (`RN-018`, `API-003/009/013`):**
   * `apps/bank_slips/gateways.py`: cachear cliente `zeep` (evitar baixar WSDL a cada chamada — `T-04.3`); alterar `obter_situacao` para retornar dict estruturado (`status`, `valorCobrado`, `valorEfetivamentePago`, `dataEfetivaPagamento`); implementar `obter_situacao_lote`; alterar `cancelar_boleto` para inspecionar e retornar o status efetivo (`C`, `E`, `P` ou lançar erro específico) — nunca `True` incondicional.
   * `apps/bank_slips/services.py`:
     * `_confirm_paid`: gravar `valorEfetivamentePago` real; se ausente/nulo ou `< fee.amount`, mover para `requires_review` com alerta (não quitar).
     * Troca Boleto → Pix (`2=A`): chamar `cancelar_boleto`; se `C`, seguir para Pix; se `P`, baixar boleto e bloquear Pix; se `E` ou fault, chamar `obter_situacao`: se `P` → baixar e bloquear Pix; se `E`/`V` (gateway online, boleto segue ativo) → **bloquear Pix** com mensagem clara; somente se **ambos** falharem (WS-Boleto totalmente indisponível) liberar Pix marcando `external_cancel_pending=True` e gravando alerta/evento para monitoramento de 35 dias.
     * `regenerate_slip`: separar cancelamento do antigo e emissão do novo em etapas seguras (nunca assumir rollback externo; se emissão do novo falhar após cancelamento confirmado no banco, manter antigo como `canceled` localmente para permitir nova tentativa limpa).
     * Não suprimir exceções silenciosamente em `GenerateBankSlipView` / `AdminGenerateBankSlipView` (exibir mensagem de produto amigável + log estruturado).
5. **WSPIX: Webhook com Verificação Ativa, Guarda contra Recursão e Minimização de PII (`RN-019`, `RN-021`, `AUD-SPEC-055`, `063`, `API-006`):**
   * `apps/pix/views.py`: validar `X-Token` com `secrets.compare_digest` **antes** de gravar `PixWebhookEvent`; validar `PIX_WEBHOOK_ALLOWED_IPS` (quando configurado); responder `200/202` rápido e enfileirar `verify_pix_webhook_task` via `on_commit()`.
   * `apps/pix/services.py`:
     * **Minimização PII (`RN-021`):** descartar/mascarar `nomePesOrgPag` e `docPesOrgPag` antes de salvar `raw_payload`; nunca gravar nome/CPF de terceiro em `PixPaymentInstrument`; gravar `bank_return_code` (`retornoBancario`) no `_confirm_payment`. Data migration de sanitização dos registros históricos (Seção 10.3).
     * **Verificação Ativa (`GET /pix/<idfpix>?verificar=1`) + Guarda anti-recursão:**
       * Fluxo explícito de `processing_state`: `received` (view após token válido) → `verification_pending` (task sob lock `select_for_update` no `PixPaymentInstrument` / `PixWebhookEvent`) → `confirmed` / `review` / `failed`.
       * Se já existe evento `verification_pending` recente ou instrumento já está `PAID`/`MANUAL_CONFIRMED`, deduplicar imediatamente por `pix_reference` (impedindo loop de webhook disparado por `?verificar=1`, `docs/PIX.md:69`).
   * **Idempotência Manual × Gateway (`RN-019`):**
     * No **mesmo instrumento** em `manual_confirmed`: complementar metadados bancários oficiais (`payment_date`/`paid_at`, `bank_return_code`, `valorEfetivamentePago`), sem somar `paid_amount` novamente e sem reenviar e-mail; se valor recebido < taxa, manter `manual_confirmed` (imutável) e gravar evento `payment.divergence_detected` + alerta.
     * Em **outro instrumento** da mesma taxa (duplicidade real): marcar o novo como `requires_review` com valor recebido armazenado (`received_amount`/`paid_amount`), sem reenviar e-mail de quitação, deixando-o elegível a devolução (`RefundRequest`).
6. **Confirmação Manual (`RN-015`):**
   * `apps/payments/forms.py` (`ManualPaymentConfirmationForm`) e `manual.py`: exigir `received_amount` (pré-preenchido com `fee.amount`, editável), conflito de interesse (`RN-004`) e `select_for_update()`.
7. **Isenção Formal (`RN-022`, `AUD-SPEC-053`):**
   * Criar `apps/payments/waiver.py` (`FeeWaiverService`) + view POST na ficha financeira para `SECRETARIAT`/`ADMINISTRATOR` (conflito de interesse `RN-004`, motivo obrigatório).
   * Pré-condições: `not fee.is_paid`, `paid_amount == 0`, sem `requires_review`.
   * Reutilizar checagem de boleto do `RN-018` (se boleto já `P` no gateway, abortar isenção e baixar pagamento); cancelar boleto ativo e Pix `active`/`created`; gravar `is_waived=True`, `waiver_reason`, `adjustment_amount = -base_amount`, `amount = 0.00`, evento `fee.waived`, recalcular `payment_state` e avançar `lifecycle_status` via `ApplicationStateService`.
8. **Devolução / Estorno pelo CEA (`RN-023`, `RN-024`, `1a=A`, `1b=A`, `1c=A`):**
   * Remover rota/botão de criação de `RefundRequest` do Candidato; criar tela/ação POST na ficha exclusiva para `SECRETARIAT`/`ADMINISTRATOR` (com `RN-004` e rótulo claro diferenciando de `wants_refund_receipt` — "Recibo para prestação de contas / fomento").
   * Vincular obrigatoriamente `payment_instrument` (quitado ou `requires_review` por duplicidade confirmada com valor recebido > 0).
   * **Regras de bloqueio aprovadas (`1a=A`, `1b=A`, `1c=A`):**
     * Se a devolução for sobre **pagamento em dobro/excedente** (`requires_review` duplicado ou soma recebida acima das taxas devidas da inscrição): **permitida** em qualquer estado sem alterar `lifecycle_status`; ao devolver o duplicado, encerra revisão e mantém `payment_state = paid`.
     * Se a devolução reduzir o saldo líquido abaixo das taxas devidas (incluindo tentativa de devolver os R$ 60 de crédito de Consulta→Projeto em Projeto ativo): **bloqueada** enquanto a inscrição estiver *em andamento* ou *aprovada* (`approved_as_*`), orientando cancelar formalmente a inscrição (`RN-012`) antes de devolver.
     * Em inscrições já encerradas (`canceled` ou `not_approved`): devolução parcial ou total liberada até o saldo líquido disponível no instrumento.
   * Implementar `deny()` (motivo obrigatório), `approve()`, `execute()` ("Registrar devolução efetuada" com referência bancária externa obrigatória), todos via `POST`+CSRF com `ApplicationEvent` (`refund.requested`, `refund.approved`, `refund.denied`, `refund.executed`) e recálculo de `payment_state` (`paid`, `partially_refunded`, `refunded`).

**Testes e Garantia Anti-Regressão (Etapa P0-4):**
* **Happy Paths:** `CT-RN-012`–`CT-RN-021`.
* **Bordas & Concorrência (`TransactionTestCase` em MariaDB 10.5):**
  * Dois threads simultâneos criando Pix/Boleto para a mesma taxa → 1 única cobrança aberta, 1 chamada ao gateway;
  * Troca Boleto→Pix com `cancelarBoleto` retornando `C`, `P`, `E` (seguido de `obterSituacao=P` e `obterSituacao=E`/`V`) e falha total de rede → exatamente o comportamento de `2=A`;
  * Regeneração de boleto com falha SOAP na emissão do novo → antigo permanece `canceled`, nova geração posterior funciona com nova `idempotency_key` (`AUD-SPEC-049`);
  * Webhook Pix duplo simultâneo + re-disparo simulado de `?verificar=1` → exatamente 1 confirmação, sem loop, sem `nomePesOrgPag`/`docPesOrgPag` salvos e com `bank_return_code` gravado;
  * Confirmação manual com valor parcial (`R$ 50` de `R$ 140`) → `is_paid=False`, `partially_paid`; retorno tardio do mesmo instrumento com valor integral → idempotente; retorno tardio com valor menor → mantém `manual_confirmed` + `payment.divergence_detected`; retorno tardio em outro instrumento → `requires_review` reembolsável;
  * Isenção sobre boleto já `P` no gateway → abortada; isenção sobre taxa com R$ 50 recebidos → bloqueada; isenção sobre taxa limpa → `amount=0.00`, boleto cancelado, fluxo avança;
  * Devolução: bloqueada para R$ 60 de crédito em Projeto ativo (`1a=A`), bloqueada abaixo do devido em inscrição em andamento (`1b=A`) e em `approved_as_*` (`1c=A`), liberada para duplicidade sem mexer em aprovação e liberada parcial/total em `canceled`/`not_approved` recalculando `partially_refunded`/`refunded`;
  * Crédito de R$ 60 com `80 + 60 = 140` via `supplement_fee` (`5=A`) → concedido; sobre isenção → negado;
  * *Testes antigos a atualizar:* `apps/payments/tests.py` (`TS-FEE-008` isenção zerando `amount`, `TS-REF-*` autoria Secretaria + `payment_instrument`), `apps/payments/test_fee_selection_ui.py` (`TS-REF-001` candidato sem criação de reembolso), `apps/bank_slips/tests.py` (`TST-BSL-004` regeneração em 2 etapas, `obter_situacao` estruturado), `apps/pix/tests.py` (Verificação Ativa no webhook + sanitização PII).

**Documentação da Etapa:**
* Criar `docs/adr/ADR-005-financeiro-valor-efetivo-idempotencia-e-gateways.md`;
* Atualizar `docs/ARCHITECTURE.md` (módulos financeiros, Pix verificação ativa, boleto em 2 etapas, isenção e devolução), `docs/TEST_SCENARIOS.md` (`TS-FEE-*`, `TS-PAY-*`, `TS-PIX-*`, `TS-BSL-*`, `TS-MAN-*`, `TS-REF-*`), `docs/BOLETO.md` (remover eventuais dados reais de exemplo — `T-03.8`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` (incluindo `TransactionTestCase` financeiros em MariaDB 10.5) + E2E `test_payments_e2e.py` atualizado e verde.

---

#### Etapa P0-5 — Novo Fluxo Acadêmico (09/11), Parecer Final Soberano, Modalidade, Transferência, Cancelamento e Lixeira
* **Prioridade:** Bloqueante (P0) | **Dependências:** `P0-3`, `P0-4`
* **Cobre:** `RN-012`, `RN-013`, `RN-025`–`RN-033`, `DEC-001`, `DEC-004`, `DEC-009`–`DEC-016`, `DEC-018`, `DEC-024`–`DEC-026`, `DEC-040`, `DEC-051`, `DEC-052`, `AUD-SPEC-052`, `058`, `061`, `064`
* **Objetivo:** Implementar o coração do novo processo acadêmico acordado com o CEA em 09/11/2026 (`Pagamento → Triagem (feedback) → Seleção em Levas → Auditoria → Parecer Final Soberano`), unificar conversão de modalidade e transferência de semestre, e implementar Cancelamento formal e isolamento absoluto da Lixeira.

**Tarefas de Implementação:**
1. **Lastro Financeiro Obrigatório (`RN-025`):**
   * Ao quitar ou isentar `application_fee`, `ApplicationStateService` avança Projeto → **`awaiting_screening_scheduling`** (não mais `awaiting_dataset_submission`) e Consulta → `awaiting_consultation_scheduling`.
   * Bloquear agendamento, seleção para auditoria e envio de auditoria se `not application_fee.is_paid` (exceto registros legados importados que já entraram nesse estado).
2. **Triagem (Feedback Apenas), Sem Deadlock e Imutabilidade (`RN-026`, `RN-027`):**
   * `apps/meetings/services.py`:
     * Remover deadlock de cancelamento: permitir novo agendamento quando existir registro `CANCELED` (reutilizando/reabrindo o registro com evento histórico do cancelamento anterior, preservando integridade 1:1 sem apagar histórico).
     * Bloquear `reschedule` e `cancel` em eventos `COMPLETED`; bloquear `record_feedback` após avanço para seleção/auditoria/parecer final.
     * Retirar decisão final da Triagem de Projeto (`ProjectScreening`): `screening_completed` avança a inscrição para **`awaiting_audit_selection`** e marca triagem `COMPLETED`; `screening_not_completed` bloqueia seleção/aprovação e permite apenas **Reagendar** (limpando feedback para novo ciclo com histórico) ou **Encerrar como `not_approved`** (evento `meeting.screening_not_completed_closed`).
     * Remover aresta `awaiting_screening_scheduling --> not_approved` (`4b=A`).
   * **Reunião de Consulta (`RN-031`):**
     * Mesmo tratamento de deadlock, `consultation_not_completed` e imutabilidade.
     * Decisão `approved_as_project` delega à porta única de conversão de modalidade (aplica crédito R$ 60 se `application_fee + supplement_fee >= R$ 140`) e move para **`awaiting_audit_selection`** (sem gerar Taxa de Projeto nem exigir nova triagem).
3. **Seleção Manual em Levas para Auditoria (`RN-028`):**
   * Criar serviço `DatasetAuditService.select_for_audit(applications, selected_by)` + tela/ação de seleção em lote pela Secretaria (filtrando elegíveis em `awaiting_audit_selection` — tanto pós-`screening_completed` quanto pós-`consultation_completed` promovida).
   * Atribuir `audit_selection_batch` sequencial (`1, 2, 3...` por `AcademicTerm` e operação), `selected_for_audit_at`, `dataset_audit_required=True`, `dataset_audit_state=awaiting_submission`, `lifecycle_status=awaiting_dataset_submission`, gravar `audit.selected_for_audit` e disparar e-mail de convocação (`audit_selection_invitation`).
4. **Auditoria de Dados Revisada (`RN-029`, `T-03.7`):**
   * `apps/audits/forms.py` e `services.py`:
     * Exigir `desidentification_declared=True` em ambos os canais; allowlist estrita de extensões/MIME de dados/documentos no upload (≤ 10 MB); link externo **exclusivamente HTTPS** + proteção SSRF.
     * `select_for_update()` na `ServiceApplication` ao submeter/corrigir (encerrando submissão anterior: `is_current=False`, `current_unique_lock=NULL`, e marcando nova como `is_current=True`, `current_unique_lock=application.pk`).
     * Revisão apenas sobre submissão `is_current=True`, com conflito de interesse `RN-004` e `select_for_update()` na inscrição (`3=A`).
     * `approved` → `dataset_audit_state=approved`, `lifecycle_status=awaiting_final_decision`; `rejected` → `dataset_audit_state=rejected`, `lifecycle_status=awaiting_final_decision`.
     * Desativar rotas e telas de `/auditoria/rejeitadas/` e `/resolver/` (`DatasetAuditResolution` preservada no banco em modo somente leitura para histórico).
5. **Parecer Final Soberano (`RN-030`, `3=A`, `DEC-051`):**
   * Criar `FinalDecisionService.record_final_decision(...)` + tela dedicada de Parecer Final para `SECRETARIAT`/`ADMINISTRATOR` (conflito de interesse `RN-004`, imutável pós-registro, `select_for_update()` na inscrição).
   * Calcular divergência (aprovar como Projeto sem auditoria `approved`, ou `not_approved` com auditoria `approved`): exibir alerta explícito na tela antes da confirmação e gravar `application.final_decision_divergence_alert`.
   * Em **todos** os resultados (`approved_as_project`, `approved_as_consultation`, `not_approved`), encerrar qualquer `DatasetAuditSubmission` vigente (`is_current=False`, `current_unique_lock=NULL`) (`3=A`).
   * Resultados:
     * `approved_as_project`: `lifecycle_status=approved_as_project`, preserva `dataset_audit_state` factual, emissão idempotente de `project_fee` (`R$ 250` ou `R$ 190` se crédito válido);
     * `approved_as_consultation`: `modality=consultation`, `dataset_audit_required=False`, `dataset_audit_state=not_required`, zera `modality_credit_amount=0`, cria `supplement_fee` R$ 60 de forma idempotente (salvo se `application_fee.is_waived=True` → permanece isento R$ 0, `DEC-051`), grava `lifecycle_status=approved_as_consultation`;
     * `not_approved`: cancela agendamentos abertos, cobranças futuras não pagas e Pix `active`/`created` (marcados `canceled`), sem devolução automática.
6. **Conversão Manual Unificada (`RN-032`, Tabela 7.1.1, `5=A`):**
   * Consolidar todas as conversões na porta única `apps/payments/modality.py` (removendo chamadas a `_replace_application_fee`).
   * Permitida somente em estados **em andamento** (bloqueada em `approved_as_*`, `not_approved`, `canceled`), com confirmação explícita mostrando resumo de impacto na UI.
   * Aplicar limpeza simétrica completa (agendamentos, taxas opostas não pagas, Pix `active`/`created`, encerramento de submissões `is_current=False`, crédito/complemento idempotente, alerta de excedente para devolução).
7. **Transferência de Semestre e Migração Explícita (`RN-033`, Tabela 7.1.2, `4a=A`):**
   * Unificar manual e pendente em `TermTransferService` (bloqueado em estados encerrados; aposenta `TRANSFERRED` como destino novo).
   * Aplicar tabela 7.1.2 + `4a=A`: preserva `awaiting_payment`, preserva `screening_completed` (→ `awaiting_audit_selection`), preserva `consultation_completed` (→ `awaiting_consultation_result`), preserva integralmente `awaiting_audit_selection`, `awaiting_dataset_*` e `awaiting_final_decision` (`approved` ou `rejected`).
   * Criar tela/ação POST em `/semestres/` para migração explícita com prévia e contagem das `transfer_pending=True` cujo sucessor cronológico imediato é o semestre escolhido.
8. **Cancelamento Formal (`RN-012`) e Lixeira Isolada (`RN-013`):**
   * Criar `ApplicationCancellationService` + ação POST na ficha (Secretaria/Admin em andamento com motivo; Candidato apenas em `awaiting_payment` sem pagamento confirmado e sem `requires_review`, com confirmação). Aplicar verificação de boleto `RN-018` (aborta se `P`/dúvida), marcar Pix `active`/`created` como `canceled`, encerrar `DatasetAuditSubmission.is_current=False` (`3=A`), gravar `application.canceled`.
   * Criar `ApplicationSoftDeleteService` (Lixeira): bloquear se houver pagamento confirmado, `requires_review`, devolução `requested`/`approved`/`executed`, ou Pix `active` na validade (`denied` sem pagamento não bloqueia); abortar se boleto `P`/dúvida; cancelar boleto/agendamento/Pix aberto; gravar `application.deleted` com ator/motivo.
   * Aplicar filtro `application__soft_deleted_at__isnull=True` em **todas** as queries de filas (`audits`, `meetings`, `payments`, `bank_slips`, `pix`, `reports`, `documents`) e em downloads.
   * Tratar webhook Pix tardio em inscrição `canceled` ou na Lixeira: não alterar `lifecycle_status`, gravar `requires_review` com alerta `"Pagamento tardio em inscrição cancelada/excluída — avaliar devolução"` e saldo reembolsável.

**Testes e Garantia Anti-Regressão (Etapa P0-5):**
* **Happy Paths:** `CT-RN-010`, `CT-RN-011`, `CT-RN-022`–`CT-RN-030`, `CT-RN-037` (jornada completa de Consulta promovida a Projeto até `approved_as_project` R$ 190).
* **Bordas & Concorrência (`TransactionTestCase` em MariaDB 10.5):**
  * Concorrência Parecer Final × Revisão de Auditoria (`3=A`) → serializado por lock, sem submissão órfã;
  * Submissão de auditoria com HTTP (sem S), sem checkbox de desidentificação, ou arquivo `.html`/`.exe` → bloqueada;
  * Parecer `approved_as_project` com auditoria `rejected` → exibe alerta, grava `application.final_decision_divergence_alert`, encerra `is_current=False` e mantém `dataset_audit_state=rejected`;
  * Projeto isento aprovado como Consulta → sem complemento (`DEC-051`);
  * Transferência de Consulta com `consultation_completed` → preserva feedback (`4a=A`); transferência de Projeto em `awaiting_final_decision` (`rejected`) → preserva rejeição;
  * Tentar `not_approved` em `awaiting_screening_scheduling` sem triagem → bloqueado (`4b=A`);
  * Lixeira: bloqueada em paga / `requires_review` / Pix ativo na validade; liberada com `RefundRequest.denied` sem pagamento; registro na Lixeira some de todas as filas, relatórios, jobs e retorna 404/403 em downloads;
  * Webhook Pix tardio em inscrição `canceled` ou na Lixeira → mantém estado e cria revisão reembolsável;
  * *Testes antigos a atualizar:* `apps/audits/tests.py` & `test_enable_audit.py` (`TS-AUD-016` agora exige pagamento/isenção; `DatasetAuditResolution` aposentada), `apps/meetings/tests.py` (`TS-MEET-010`/`014`, triagem sem decisão final), `apps/applications/tests/test_journey_pagamento_auditoria.py`, `apps/applications/tests/test_simulate_journey_command.py`, `apps/applications/management/commands/simulate_journey.py` (atualizar sequência canônica para o fluxo 09/11) e E2E (`test_full_journeys_e2e.py`, `test_audits_e2e.py`, `test_meetings_e2e.py`, `test_backoffice_e2e.py`).

**Documentação da Etapa:**
* Criar `docs/adr/ADR-006-fluxo-academico-09-11-parecer-soberano-e-lixeira.md`;
* Atualizar `docs/ARCHITECTURE.md` (nova máquina de estados Mermaid + tabelas 7.1.1/7.1.2, aposentadoria de `DatasetAuditResolution` e `TRANSFERRED`), `docs/TEST_SCENARIOS.md` (`TS-AUD-*`, `TS-MEET-*`, `TS-MOD-*`, `TS-TRM-*`, `TS-APP-010`), `docs/E2E_COVERAGE_MATRIX.md`, `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, toda a suíte unitária/integração/`TransactionTestCase` em MariaDB 10.5 + suíte E2E completa (core + flows) 100% verde.

---

### ONDA P1 — ALTAS (Confiabilidade Assíncrona, Migração Legada/Resgate, Relatórios/LGPD e Entrega GHCR)

---

#### Etapa P1-1 — Confiabilidade Assíncrona (`celery beat`, Outbox, Notificações, Anexos no Worker e Observabilidade)
* **Prioridade:** Alta (P1) | **Dependências:** `P0-4`, `P0-5`
* **Cobre:** `RN-020`, `RN-034`, `RN-035`, `DEC-007`, `DEC-036`, `DEC-037`, `DEC-039`, `DEC-TEC-004`, `API-005`, `API-012`, `API-015`, `SRE-001..029`
* **Objetivo:** Tornar o processamento assíncrono resiliente a falhas de Redis/SMTP/gateway, tirar geração de PDF e anexos do processo web, colocar `celery beat` operando todos os jobs periódicos e habilitar observabilidade completa.

**Tarefas de Implementação:**
1. **Celery Beat e Jobs Periódicos (`RN-020`, `T-04.1`):**
   * `docker-compose.yml`: adicionar serviço `beat` único (`CONTAINER_ROLE=beat`, sem portas, sem rede `web`), `mem_limit`/`cpus` e `logging` rotation em todos os serviços; configurar `maxmemory` no Redis.
   * Lock distribuído no Redis por tarefa periódica (evita sobreposição).
   * `apps/bank_slips/tasks.py`: atualizar `sync_pending_bank_slips_task` para usar `obter_situacao_lote` (ou isolamento `try/except` por item), cobrindo `E`, `V` (`requires_review`) e `SUPERSEDED` com `external_cancel_pending=True` até 35 dias pós-vencimento, filtrando `soft_deleted_at__isnull=True`.
   * `apps/pix/tasks.py`: criar `expire_stale_pix_task` (a cada 15 min, lock por item dentro de `atomic()`, sem `skip_locked`), `reconcile_completed_pix_task` (diária, reprocessando também eventos com `processing_state IN ('received','verification_pending','failed')` e intenções `created` presas há > 5 min) e `verify_pix_webhook_task` (com timeout, `autoretry_for`, backoff exponencial e DLQ).
   * `apps/users/tasks.py`: tarefa diária para limpar tokens de verificação expirados e `clearsessions` (`RN-040`).
2. **Notificações Outbox, Templates Canônicos e Anexos no Worker (`RN-034`, `T-04.2`):**
   * Migration de templates em `apps/notifications/migrations/` (sem sobrescrever customizações existentes em `prod`): criar `audit_selection_invitation`, `final_decision_approved_project`, `final_decision_approved_consultation`, `final_decision_not_approved`, `screening_canceled`, `consultation_canceled`; corrigir `dataset_approved` (removendo instrução falsa de pagamento).
   * `apps/notifications/services.py` e `tasks.py`:
     * Padrão Outbox / `transaction.on_commit()`: criar `NotificationDispatch(status=PENDING)` dentro da transação e enfileirar com `on_commit()`, + varredura periódica de `PENDING` antigos (queda do Redis não gera HTTP 500 nem perde e-mail);
     * Payloads Celery versionados (`schema_version = 1` — `API-005`), `autoretry_for` com backoff, `task_acks_late=True`, `task_reject_on_worker_lost=True`, `task_time_limit` / `soft_time_limit`;
     * **Anexos ao CEA no worker (`DEC-039`):** passar apenas `file_asset_ids` na fila (zero base64 no Redis); worker gera ficha PDF e lê anexos do volume `media` compartilhado (respeitando 8 MB + PDF; se SMTP recusar por tamanho, fallback logado para links autenticados; se `FileAsset` ausente, falha explícita + alerta técnico);
     * Gravar `rendered_subject` e `rendered_body` em `NotificationDispatch`; template inativo/ausente gera registro `FAILED` + alerta logado (sem silêncio);
     * Migrar e-mail de código de resgate (`apps/imports/services.py`) para `NotificationService`.
3. **Cobrança em Massa Validada (`RN-035`):**
   * `apps/payments/views.py`, `billing.py` e `templates/payments/overdue_list.html`: exigir ≥ 1 `slip_ids` selecionado (UI + backend), cruzar com `get_overdue_slips()` (`soft_deleted_at__isnull=True`), exibir contagem na confirmação e `messages.success`.
4. **Observabilidade, Healthchecks e Runtime (`T-04.3`, `T-04.4`):**
   * Middleware de `request_id` (`contextvars` + headers Celery) integrado ao `JsonFormatter` (`core/logging.py`), com mascaramento de CPF e e-mail em logs (`T-03.8`).
   * Endpoints `/health/live/` (processo web vivo) e `/health/ready/` (banco MariaDB + Redis + escrita/leitura em `MEDIA_ROOT`). Atualizar `scripts/healthcheck.sh`.
   * Remover fallback de PDF inválido em produção (`apps/documents/services.py`: falhar explicitamente se WeasyPrint faltar fora de testes).
   * `docker/entrypoint.sh`: emitir `GIT_SHA` no boot; proteger `migrate` com `GET_LOCK` do MariaDB para evitar corrida entre réplicas; configurar `--timeout`/`--max-requests` no Gunicorn e `--concurrency`/`--max-tasks-per-child` no Celery.

**Testes e Garantia Anti-Regressão (Etapa P1-1):**
* **Happy Paths:** `CT-RN-017`, `CT-RN-031`, `CT-RN-032`, `/health/live/` e `/health/ready/` retornando 200.
* **Bordas & Negativos:**
  * Redis indisponível no momento do `create_application` → inscrição salva (HTTP 302), `NotificationDispatch` fica `PENDING` e é recuperado pela varredura Outbox;
  * Payload enfileirado no Celery para `application_submitted_center` contém `schema_version` e `file_asset_ids`, sem bytes/base64;
  * `FileAsset` ausente no disco no worker → task falha explicitamente com log, não envia e-mail incompleto; recusa SMTP por tamanho → fallback para links;
  * `expire_stale_pix_task` e `reconcile_completed_pix_task` em `TransactionTestCase` no MariaDB 10.5 sem erro de lock;
  * `sync_pending_bank_slips_task`: erro no item 1 não impede processamento do item 2; boleto `V` → `P` baixa; `SUPERSEDED` pago gera `requires_review`;
  * POST em `/cobrancas/vencidos/lembrete/` vazio ou com ID de boleto pago/Lixeira → bloqueado, zero e-mails;
  * Logs JSON mascaram CPF/e-mail e incluem `request_id`.

**Documentação da Etapa:**
* Criar `docs/adr/ADR-007-celery-beat-outbox-e-observabilidade.md`;
* Atualizar `docs/ARCHITECTURE.md` (topologia single-host `media`, Outbox, jobs `beat`, healthchecks), `docs/deploy/README.md` (serviço `beat`, `/health/live/`, `/health/ready/`, limites de memória/logs), `docs/TEST_SCENARIOS.md` (`TS-NOT-*`, `TS-PAY-014`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` + E2E `test_notifications_e2e.py` verdes; `docker compose config` válido com serviço `beat`.

---

#### Etapa P1-2 — Importação Legada Segura (`import_legacy_sql`) e Resgate em 2 Fatores
* **Prioridade:** Alta (P1) | **Dependências:** `P0-3`, `P0-5`, `P1-1`
* **Cobre:** `RN-037`–`RN-039`, `DEC-026`, `DEC-033`–`DEC-035`, `T-03.3`, `T-03.7`, `T-05.1`, `API-012`, `MIG-002`, `MIG-015`
* **Objetivo:** Garantir carga fidedigna e não destrutiva da base real do legado Laravel e tornar o resgate de inscrições seguro contra enumeração, vínculo cruzado e concorrência.

**Tarefas de Implementação:**
1. **Resgate Automático em 2 Fatores (`RN-037`):**
   * `apps/imports/forms.py`: tornar `protocol` obrigatório (9 dígitos) + `contact_email_or_tax_id` obrigatório.
   * `apps/imports/services.py`:
     * Reescrever `_find_imported_application` usando query indexada nas colunas `legacy_contact_email_norm` / `legacy_tax_id_norm` exigindo **`protocol_match AND (email_match OR tax_match)`** na mesma inscrição (eliminando scan O(N) em memória e lógica `OR`);
     * Contador global de tentativas por IP + inscrição no cache Redis (novo pedido de código não reseta o limite global);
     * `confirm_claim` sob `select_for_update()` na inscrição e no claim;
     * Envio do código via `NotificationService`.
2. **Aprovação Manual e Vinculação Direta na Ficha (`RN-038`):**
   * `apps/imports/views.py` e templates: fila `/gestao/resgates/` filtrando apenas pendentes de revisão; tornar `review_note` obrigatório na aprovação manual; adicionar ação POST **Rejeitar** (com motivo).
   * Adicionar ação POST **"Vincular titular manualmente"** na ficha `/inscricoes/<protocolo>/` para inscrições `origin=imported` e `owner=None` (informando e-mail/Número USP + justificativa obrigatória), sob `select_for_update()`, com conflito de interesse `RN-004` e `ApplicationEvent`.
3. **Importador SQL/JSON Não Destrutivo e Estrito (`RN-039`, `T-03.7`):**
   * `apps/imports/sql_dump.py`: mapear `"aguardando pagamento" → awaiting_payment` e `"cancelada"/"cancelado" → canceled`; remover fallback silencioso para `submitted` (lançar erro de status desconhecido).
   * `apps/imports/importers.py`:
     * Validar caminhos de anexo contra `attachments_root` usando `Path.resolve().is_relative_to(...)` (anti-*path traversal*);
     * Reescrever `--update` para ***upsert* idempotente não destrutivo** (zero `.delete()` físico em `FeeRequirement`, `PaymentInstrument`, `ApplicationEvent`, `FileAsset`);
     * Proteger inscrições já resgatadas (`owner is not None`) ou com eventos/pagamentos criados no novo portal contra regressão pelo dump;
     * Popular `legacy_contact_email_norm` e `legacy_tax_id_norm` na carga.
   * `apps/imports/management/commands/import_legacy_sql.py`: adicionar flag `--dry-run` e retornar **`exit code != 0`** (`CommandError`) se houver qualquer erro no lote fora de `--dry-run`.

**Testes e Garantia Anti-Regressão (Etapa P1-2):**
* **Happy Paths:** `CT-RN-034`, `CT-RN-035`.
* **Bordas & Concorrência (`TransactionTestCase` em MariaDB 10.5):**
  * Protocolo P1 + e-mail da inscrição P2 → não encontra nem envia código;
  * Duas confirmações simultâneas do mesmo resgate → apenas 1 vinculação;
  * Solicitar novo código após 4 erros mantém contador global e bloqueia na 5ª tentativa;
  * Aprovação manual e vinculação direta sem `review_note` → rejeitadas; auto-vinculação → 403;
  * Dump com `"Status Inventado"` → erro + `exit code != 0`; `--dry-run` reporta sem gravar;
  * Anexo com `../../etc/passwd` → rejeitado;
  * `--update` sobre inscrição já resgatada ou com `RefundRequest` (`RESTRICT`) → não apaga dados nem falha com `IntegrityError`;
  * *Testes antigos a atualizar:* `apps/imports/tests.py` (`TS-CLAIM-001c` sem protocolo agora falha no automático e vai para vinculação manual) e `e2e/test_imports_e2e.py` / `e2e/test_remaining_processes_e2e.py`.

**Documentação da Etapa:**
* Atualizar `docs/IMPORTACAO_DADOS_LEGADOS.md` (novos status mapeados, `--dry-run`, `exit code != 0`, `--update` não destrutivo, anti-path traversal, proteção de inscrições resgatadas);
* Atualizar `docs/TEST_SCENARIOS.md` (`TS-IMP-*`, `TS-CLAIM-*`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` (`apps/imports/` + `TransactionTestCase`) + E2E `test_imports_e2e.py` e `test_remaining_processes_e2e.py` verdes.

---

#### Etapa P1-3 — Relatórios, Paginação/Busca, Performance (Índices/N+1) e Privacidade/LGPD (DSAR)
* **Prioridade:** Alta (P1) | **Dependências:** `P0-4`, `P0-5`, `P1-1`
* **Cobre:** `RN-036`, `RN-040`, `DEC-042`, `DEC-045`, `DEC-TEC-005`, `PERF-001`–`023`, `PRI-001`–`012`, `SEC F-016`
* **Objetivo:** Garantir escalabilidade das telas e relatórios (sem N+1 e com índices compostos), corrigir métricas financeiras/auditoria, proteger PII em tela/exportações e entregar transparência + ferramentas mediadas de LGPD.

**Tarefas de Implementação:**
1. **Índices Compostos de Performance (`T-05.1`):**
   * Migrations adicionando índices: `service_applications(term, lifecycle_status, created_at)` e `(soft_deleted_at)`, `bank_slip_payment_instruments(bank_status, due_date)`, `application_events(application, occurred_at)` e `(event_code, occurred_at)`, `dataset_audit_submissions(state, submitted_at)`, `pix_webhook_events(pix_reference)`.
2. **Paginação, Busca e Filtros em Todas as Listagens (`RN-036`, `PERF-001`):**
   * Adicionar paginação no servidor (25/50 por página) + busca (protocolo, nome, e-mail) + filtro de status/modalidade em: `/inscricoes/`, `/inscricoes/historico/`, `/inscricoes/excluidas/`, `/triagens/`, `/reunioes/`, `/gestao/relatorios/financeiro/`, `/gestao/relatorios/auditoria/`.
   * Eliminar queries N+1 com `select_related`/`prefetch_related` em `meetings`, `applications:detail`, `reports`, `PendingPaymentService` e PDFs.
   * Cachear `AcademicTerm.current()` e lista de termos no Redis com invalidação via `post_save`.
3. **Relatório Financeiro & Auditoria Corrigidos (`RN-036`, `T-04.5`, `T-03.7`):**
   * Declarar `openpyxl` no `pyproject.toml` (remover fallback TSV silencioso).
   * `apps/reports/services.py`:
     * Selecionar instrumento **efetivamente quitado** (em duplicidade, o mais recente por `paid_at` descendente + indicador visual de pagamento duplicado/excedente) em vez de `instruments[0]`;
     * Exibir colunas de devolução (`status`, `valor devolvido`, `saldo líquido`);
     * Mascarar CPF e conta bancária na tabela HTML (`***.456.789-**` / `****123-4`); manter integral nas exportações CSV/XLSX;
     * Escapar fórmulas (`=`, `+`, `-`, `@`, `\t`, `\r`) em todas as células exportadas;
     * Exigir confirmação em `?term=all` e aviso de sigilo/PII;
     * Gravar `FinancialExportAuditLog` em toda exportação CSV/XLSX;
     * Corrigir contagem de correções no Relatório de Auditoria (`submissions` / correções reais, não `submission.reviews.count()`).
4. **Privacidade / LGPD e DSAR Mediado (`RN-040`):**
   * Criar página pública `/privacidade/` (Aviso de Privacidade institucional CEA/IME-USP) com link no rodapé, cadastro e ficha de inscrição.
   * Criar ação de edição cadastral/de contato pela Secretaria na ficha (registrando `ApplicationEvent` com campos alterados e motivo).
   * Criar comando de gestão / ação restrita a Administrador para **anonimização irreversível de PII** de um titular (bloqueada se houver fluxo em andamento ou pendência financeira; substitui identificadores pessoais e remove arquivos pessoais, preservando protocolo, valores contábeis e trilha financeira).

**Testes e Garantia Anti-Regressão (Etapa P1-3):**
* **Happy Paths:** `CT-RN-033`, `CT-RN-036` (parte LGPD), paginação/busca nas 7 listagens, exportação XLSX real validada com `openpyxl.load_workbook`.
* **Bordas & Negativos:**
  * Taxa com boleto pago seguido de Pix cancelado → relatório exibe `Pago` + `Boleto`; taxa com 2 pagamentos quitados → exibe mais recente por `paid_at` + flag de duplicidade;
  * Pesquisador com nome `=CMD|' /C calc'!A0` → célula escapada no CSV e no XLSX;
  * Exportação grava `FinancialExportAuditLog` com usuário, formato, filtro e `row_count`;
  * Teste `assertNumQueries` garantindo ausência de regressão N+1 no detalhe, triagens e relatórios;
  * Anonimização bloqueada se houver inscrição ativa/pendente; executada em encerrada limpa PII mas mantém totais contábeis no relatório financeiro.

**Documentação da Etapa:**
* Criar `docs/adr/ADR-008-relatorios-performance-e-privacidade-lgpd.md`;
* Atualizar `docs/ARCHITECTURE.md` (relatórios, paginação, privacidade/DSAR), `docs/TEST_SCENARIOS.md` (`TS-REP-*`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` (incluindo `assertNumQueries` e `openpyxl`) + E2E `test_backoffice_e2e.py` verde.

---

#### Etapa P1-4 — Entrega Imutável (GHCR), Paridade Homolog/Prod, Domínio Canônico e `beszel-agent`
* **Prioridade:** Alta (P1) | **Dependências:** `P0-1`, `P0-2`, `P1-1`
* **Cobre:** `RN-041(b–e)`, `DEC-047`–`DEC-050`, `9b=Sim`, `OPS-001..024`, `SEC F-002/003/023`
* **Objetivo:** Fechar toda a esteira de publicação imutável via GHCR, paridade real de homologação, configuração canônica `https://cea.sistemas.ime.usp.br` e saneamento do `beszel-agent`.

**Tarefas de Implementação:**
1. **Build Único e GHCR (`.github/workflows/ci.yml` + `docker-compose.yml`):**
   * Adicionar job de build & push no CI (após testes/lint/mypy verdes em `main`/tags) publicando `ghcr.io/ime-usp-br/sistema_cea:<git-sha>` com `LABEL org.opencontainers.image.revision=<git-sha>`.
   * Em `docker-compose.yml`: remover `build:` da stack de deploy (usar apenas `image: "${APP_IMAGE:?defina APP_IMAGE}"`), mantendo `build:` apenas em `docker-compose.local.yml`.
2. **Saneamento de `beszel-agent` (`9b=Sim`):**
   * Remover `beszel-agent` com `KEY`/`TOKEN` em texto claro e *bind mounts* do `docker-compose.yml` principal — movê-lo para um overlay opcional dedicado (ex.: `docker-compose.monitoring.yml`) com `BESZEL_KEY` e `BESZEL_TOKEN` parametrizados via variáveis de ambiente (`${BESZEL_KEY:?}` / `${BESZEL_TOKEN:?}`) — garantindo que `scripts/prod-check.sh` volte a passar 100% na stack principal de deploy.
3. **Paridade Homologação + `ALLOW_PAYMENT_SIMULATION` (`RN-041(d)`):**
   * `core/context_processors.py` e `apps/payments/views.py` (`SimulatePaymentView`): trocar dependência de `settings.DEBUG` por `settings.ALLOW_PAYMENT_SIMULATION` (que é proibida em `APP_ENV=prod` com `ImproperlyConfigured`, permitindo `DEBUG=False` + Gunicorn + WhiteNoise em `homolog`).
4. **Domínio Canônico e Proxy NPM (`RN-041(e)`):**
   * Atualizar `.env.example` e `docs/deploy/README.md` com `APP_URL=https://cea.sistemas.ime.usp.br`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SECURE_PROXY_SSL_HEADER`, `RATE_LIMIT_TRUST_X_FORWARDED_FOR=True`, `PIX_WEBHOOK_ALLOWED_IPS`, `ADMIN_CODPES`, `ALLOW_PAYMENT_SIMULATION`.
   * Garantir que o rate limit do webhook Pix tenha perfil M2M dedicado e não sofra 429 artificial atrás do NPM (`API-006`).
   * Documentar protocolo de backup/restore (MariaDB + `media/` + envs Portainer) e ensaio periódico de DR (`DEC-048`).

**Testes e Garantia Anti-Regressão (Etapa P1-4):**
* **Happy Paths:** `scripts/prod-check.sh` passando 100% em `docker-compose.yml`; `docker compose config` válido com e sem `docker-compose.monitoring.yml`; `SimulatePaymentView` funcionando em `homolog` com `DEBUG=False` + `ALLOW_PAYMENT_SIMULATION=True`.
* **Bordas & Negativos:**
  * `APP_ENV=prod` + `ALLOW_PAYMENT_SIMULATION=True` → `ImproperlyConfigured`;
  * `APP_ENV=homolog` + `DEBUG=True` → `ImproperlyConfigured`;
  * Verificar que nenhum segredo hardcoded (`KEY`/`TOKEN` do Beszel) permanece em `docker-compose.yml`;
  * `manage.py check --deploy --fail-level WARNING` limpo com envs simuladas de produção.

**Documentação da Etapa:**
* Criar `docs/adr/ADR-009-deploy-imutavel-ghcr-e-paridade-homologacao.md`;
* Atualizar `docs/deploy/README.md` (GHCR, rollback por digest/SHA, `beszel-agent` em overlay, backup de `media/` + RTO/RPO, domínio `cea.sistemas.ime.usp.br`), `.env.example` e `Makefile`.

**Gate de Saída:** `prod-check.sh` OK, `manage.py check --deploy` OK, `pytest` e workflow CI validados.

---

### ONDA P2 — MÉDIAS (Acessibilidade WCAG AA, Higiene UI/JS, Hardening de CI e Encerramento Documental)

---

#### Etapa P2-1 — Acessibilidade WCAG 2.1/2.2 Nível AA, Coerência UI × Backend e Páginas de Erro Próprias
* **Prioridade:** Média (P2) | **Dependências:** `P0-5`, `P1-3`
* **Cobre:** `RN-041` (UI/WCAG/pt-BR), `DEC-043`, `DEC-044`, `DEC-TEC-006`, `UX-001..032`, `DIV-UI-001..026`
* **Objetivo:** Atingir conformidade WCAG 2.1/2.2 Nível AA em claro e escuro, alinhar 100% das validações JS ao backend, remover resíduos em inglês e criar templates de erro dedicados.

**Tarefas de Implementação:**
1. **WCAG 2.1/2.2 Nível AA (`T-06.1`):**
   * `templates/base/base.html`: mover `.skip-link` para **1º elemento do `<body>`**; self-host da fonte **Figtree** (remover chamada externa ao Google Fonts — `T-03.8`); adicionar `role="status"` / `aria-live="polite"` em `.messages`; remover `"Python USP Starter Kit"` de todos os fallbacks.
   * `apps/base/static/base/css/base.css`: restaurar contorno visível em `#content-main:focus`; ajustar tokens de contraste em modo claro e escuro (≥ 4,5:1 texto, ≥ 3:1 bordas de inputs e controles); definir classes faltantes (`.btn-success`, `.btn-outline-success`, `.btn-outline-info`, `.text-muted`); garantir alvo ≥ 24×24 px nos checkboxes de cobrança.
   * `apps/applications/templates/applications/widgets/grouped_catalog_select.html`: substituir `<span class="catalog-group-title">` por `<legend>` e dar `<label>` acessível ao campo "Outro".
   * Formulários e tabelas: adicionar `aria-invalid`, `aria-describedby` e foco no sumário de erros também no retorno do servidor; `<h1>` na página de login; dropdown operável por teclado (`Enter`/`Espaço`/`Esc`); `aria-label` com protocolo nas ações repetidas de tabelas; `<label>` nos checkboxes de `/cobrancas/vencidos/`; confirmação acessível (`aria-live`) no botão "Copiar Pix".
2. **Coerência UI × Backend e Higiene `pt-BR` (`T-06.2`):**
   * `apps/applications/static/applications/js/application_form.js`: alinhar regex de nomes para Unicode (`\p{L}`); sincronizar validação de `institution_name`, CPF obrigatório p/ externo (e checkbox estrangeiro), agência/conta (10/20 dígitos), extensões/tamanho de anexos e `formatSize` com vírgula decimal.
   * Separar painel operacional da equipe do painel de candidato (nunca exibir `"Você ainda não possui inscrições"` para Secretaria/Docente/Admin); só renderizar botões permitidos pelo estado atual; nunca exibir `str(exc)` bruto na UI.
   * Criar templates HTML próprios `templates/403.html`, `templates/404.html`, `templates/429.html` (HTML para navegador; JSON mantido apenas para `/webhooks/pix/`) e `templates/500.html`.
   * Padronizar todas as datas (`d/m/Y` e `d/m/Y H:i` com nota explícita de horário de Brasília) e moedas (`R$ X,XX`).

**Testes e Garantia Anti-Regressão (Etapa P2-1):**
* **Happy Paths:** `CT-RN-036` (parte WCAG/UI), navegação por teclado em login, menus dropdown e ficha de inscrição; renderização limpa de `403/404/429/500`.
* **Bordas & Negativos:**
  * Nomes com caracteres internacionais Unicode (ex.: `Łukasz Żółć`) aceitos no JS e no backend;
  * `429` devolve HTML no `/auth/login/` e JSON no `/webhooks/pix/`;
  * Sem referência a `fonts.googleapis.com` nem `"Python USP Starter Kit"` em nenhum template renderizado;
  * Expandir `e2e/test_nfr_e2e.py` para verificar skip link como 1º elemento focável, `<legend>` no catálogo, `<h1>` no login, abertura de dropdown via teclado e viewport móvel (375px) sem scroll horizontal nas telas principais.

**Documentação da Etapa:**
* Criar `docs/adr/ADR-010-padrao-pt-br-e-wcag-aa.md`;
* Atualizar `docs/TEST_SCENARIOS.md` (`TS-NFR-001`, `TS-NFR-002`, `TS-VAL-*`), `docs/TEST_INVENTORY.md` e `docs/TEST_TRACEABILITY.md`.

**Gate de Saída:** `ruff`, `mypy`, `pytest` + E2E `test_nfr_e2e.py` e `test_validations_e2e.py` verdes + execução manual do roteiro dinâmico WCAG (teclado + leitor de tela).

---

#### Etapa P2-2 — Hardening Final de CI/Docker, Cobertura por Risco, Fechamento Documental e Ensaio de Cutover
* **Prioridade:** Média (P2) | **Dependências:** Todas as anteriores (`P0-1`–`P2-1`)
* **Cobre:** `DEC-TEC-007`, `OPS-004`, `008`, `016..024`, `QA-015..028`, `C-01..C-20`, `AUD-SPEC-057`, §12 (Critérios de Aceite)
* **Objetivo:** Endurecer o pipeline CI/CD e o empacotamento final, auditar a cobertura de testes/E2E e eliminar qualquer resíduo documental antes do merge para `main`.

**Tarefas de Implementação:**
1. **Hardening de CI e Empacotamento (`T-07.2`):**
   * `pyproject.toml`: ativar regras Ruff de segurança/Django (`S`, `DJ`) e ajustar eventuais alertas legítimos.
   * `.github/workflows/ci.yml`: adicionar `pip-audit`, `manage.py check --deploy`, e gate de cobertura por diff/módulos críticos (`payments`, `pix`, `bank_slips`, `audits`, `meetings`, `users`, `applications`).
   * `.github/workflows/e2e.yml`: rodar E2E P0 ampliado também em `push` para `main`; pinar versões de actions (por SHA ou minor fixo) e de `e2e/requirements.txt`; remover uso de socket Docker no E2E de PR (modo host no runner).
   * `.dockerignore`: excluir `docs/`, `e2e/`, `*/tests/`, `*/test_*.py`, `*/factories.py` da imagem `runtime` final (mantendo no alvo `test` conforme necessário).
   * Pinar tags exatas das imagens base no `Dockerfile` e `docker-compose*.yml`.
2. **Revisão Global de Documentação Versionada (Zero Dívida Documental):**
   * Revisar e sincronizar ponta a ponta:
     * `README.md`
     * `AGENTS.md` (atualizar referências de MariaDB 10.5, novo fluxo 09/11, novos comandos/serviços e regras de ouro)
     * `docs/ARCHITECTURE.md` (alinhar 100% rotas reais, stack MariaDB/OAuth1, máquina de estados final e módulos fatiados)
     * `docs/DATABASE_SCHEMA.md`
     * `docs/APPLICATION_VALIDATION_AND_TESTS.md`
     * `docs/IMPORTACAO_DADOS_LEGADOS.md`
     * `docs/TEST_SCENARIOS.md` (remover contradições `C-04`, `C-05`, `C-06`, `C-07`, `C-18` e adicionar novos `TS-*` para 09/11, cancelamento, isenção, devolução parcial e Verificação Ativa)
     * `docs/IMPLEMENTATION_PLAN.md` (substituir/atualizar registrando a conclusão da Reformulação Normativa)
     * `docs/deploy/README.md`
     * `docs/E2E_COVERAGE_MATRIX.md` e `docs/e2e_route_coverage.csv` / `docs/e2e_scenario_catalog.csv`
     * Rodar `python scripts/gen_test_inventory.py` e `python scripts/gen_test_traceability.py` garantindo 100% de rastreabilidade.
   * Conferir explicitamente que **nenhum arquivo em `docs/auditoria/**`** foi alterado ou commitado.
3. **Ensaio Completo de Cutover em Homologação:**
   * Rodar `import_legacy_sql --dry-run` sobre o dump real do legado;
   * Executar restore de backup MariaDB + `media/` em banco descartável;
   * Validar checklist dos 7 Critérios de Aceite da Seção 12 de `regras-normativas.md`.

**Testes e Garantia Anti-Regressão (Etapa P2-2):**
* 2 execuções consecutivas da suíte E2E completa (core + flows + NFR) com `pytest-randomly` sobre o mesmo banco MariaDB 10.5 (provando idempotência);
* Suíte unitária + integração + `TransactionTestCase` 100% verde + `ruff` (`S`/`DJ`) + `mypy` + `pip-audit` + `prod-check.sh` + `check --deploy`.

**Gate de Saída Final (Pronto para Merge na `main`):** Todos os 7 critérios da Seção 12 verificados, zero achados P0/P1 abertos (incluindo `API-001`–`API-015`), documentação 100% sincronizada.

---

## 4. Mapa de Rastreabilidade Consolidada (Regras × Etapas × Documentos)

| Etapa | Prioridade | Regras Normativas (`RN-*`) | Casos de Teste (`CT-RN-*`) | Docs Versionados Atualizados |
|---|---|---|---|---|
| **P0-1** | Bloqueante | `RN-041(a)` | Base MariaDB 10.5 | `README.md`, `docs/deploy/README.md`, `ADR-001/002`, banners históricos |
| **P0-2** | Bloqueante | `RN-001`–`RN-005` | `CT-RN-001`–`CT-RN-004` | `ARCHITECTURE.md`, `TEST_SCENARIOS.md`, `.env.example`, `ADR-003` |
| **P0-3** | Bloqueante | `RN-006`–`RN-011`, `RN-014`, `RN-017`(schema) | `CT-RN-005`–`CT-RN-009`, `CT-RN-012` | `DATABASE_SCHEMA.md`, `APPLICATION_VALIDATION_AND_TESTS.md`, `ADR-004` |
| **P0-4** | Bloqueante | `RN-014`–`RN-024` | `CT-RN-012`–`CT-RN-021` | `ARCHITECTURE.md`, `TEST_SCENARIOS.md`, `BOLETO.md`, `ADR-005` |
| **P0-5** | Bloqueante | `RN-012`, `RN-013`, `RN-025`–`RN-033` | `CT-RN-010`, `011`, `022`–`030`, `037` | `ARCHITECTURE.md`, `TEST_SCENARIOS.md`, `E2E_COVERAGE_MATRIX.md`, `ADR-006` |
| **P1-1** | Alta | `RN-020`, `RN-034`, `RN-035` | `CT-RN-017`, `031`, `032` | `ARCHITECTURE.md`, `deploy/README.md`, `TEST_SCENARIOS.md`, `ADR-007` |
| **P1-2** | Alta | `RN-037`–`RN-039` | `CT-RN-034`, `035` | `IMPORTACAO_DADOS_LEGADOS.md`, `TEST_SCENARIOS.md` |
| **P1-3** | Alta | `RN-036`, `RN-040` | `CT-RN-033`, `036`(LGPD) | `ARCHITECTURE.md`, `TEST_SCENARIOS.md`, `ADR-008` |
| **P1-4** | Alta | `RN-041(b–e)` | `CT-RN-036`(Infra) | `deploy/README.md`, `.env.example`, `Makefile`, `ADR-009` |
| **P2-1** | Média | `RN-041`(UI/WCAG) | `CT-RN-036`(WCAG) | `TEST_SCENARIOS.md`, `ADR-010` |
| **P2-2** | Média | Todos + §12 | Suíte integral + 2x E2E randomizado | Revisão integral (`AGENTS.md`, `IMPLEMENTATION_PLAN.md`, rastreabilidade) |

---

## 5. Checkpoints de Dependências Externas (Não Bloqueiam a Engenharia, Mas Validam o Cutover)

| Checkpoint | Quando validar | Dependência externa | Ação no plano |
|---|---|---|---|
| **EXT-1 (CEA)** | Antes de congelar textos da `P0-5` / `P1-1` | `PEND-01`, `PEND-02`, `PEND-03` (ratificar comportamento de faltoso, Consulta→Projeto e redação dos novos templates/desidentificação) | Implementar regra padrão aprovada; textos parametrizados em `NotificationTemplate` para ajuste trivial pós-retorno |
| **EXT-2 (USP Sandbox)** | Ao concluir `P0-4` (em homologação) | `PEND-09`, `PEND-10` (retorno real de `cancelarBoleto` em boleto pago `P`, `obterSituacaoLote`, `numeroUspSacado`/`codPesOrg`, e ACK/re-disparo do webhook Pix com `?verificar=1`) | Executar smoke tests controlados contra sandbox dev da USP antes de fechar `P1-4` |
| **EXT-3 (TI IME-USP)** | Durante `P1-4` | `PEND-05`, `PEND-06`, `PEND-07`, `PEND-11` (`ADMIN_CODPES`, pull GHCR no Portainer, backup offsite de `media/` + RTO/RPO, eventual IP WSPIX) | Checklist formal em `docs/deploy/README.md` |
| **EXT-4 (Legado Real)** | Na `P2-2` (homologação) | `PEND-04` (dump SQL real do Laravel) | Rodar `import_legacy_sql --dry-run` e validar 100% dos status reais |
| **EXT-5 (DPO/Jurídico)** | Pós go-live (não bloqueia estreia) | `PEND-08` (prazos definitivos de guarda do acervo histórico e DPIA) | Retenção contábil preservada + anonimização mediada pronta em `P1-3` |
