# ADR-001 — MariaDB 10.5.21 e Django 5.2 LTS como plataforma oficial

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-1
- **Rastreabilidade:** `DEC-046`, `DEC-TEC-007`, `RN-041(a)`, `MIG-008`,
  `MIG-009`, `QA-010`, `AUD-SPEC-068`

## Contexto

O ambiente de produção do IME-USP oferece **MariaDB 10.5.21** como SGBD
institucional. O sistema nasceu com suporte duplo PostgreSQL/MariaDB, o que
gera divergências sutis de comportamento (constraints `CHECK`, locks, collation,
timezone, `SELECT ... FOR UPDATE SKIP LOCKED`) que só aparecem no motor real.

A disciplina de "verde contínuo" exige que toda constraint, lock e migration
seja validada **no mesmo motor da produção** desde o primeiro dia. Testar em
SQLite ou PostgreSQL e descobrir incompatibilidades em homologação é um risco
inaceitável para um sistema com retenção contábil e trilha de auditoria.

## Decisão

1. **MariaDB 10.5.21 é o único SGBD oficial** para dev, testes, E2E, CI,
   homologação e produção. PostgreSQL é removido das stacks, do CI e das
   dependências (`psycopg` sai do `pyproject.toml`).
2. **Django 5.2 LTS** é a versão de framework suportada, compatível com
   MariaDB 10.5 no ciclo de suporte vigente.
3. A conexão usa **PyMySQL** (driver puro-Python, sem `mysqlclient`), com
   `sql_mode='STRICT_TRANS_TABLES'`, `charset=utf8mb4`, timeouts explícitos de
   conexão/leitura/escrita, `CONN_MAX_AGE=60` e `CONN_HEALTH_CHECKS=True`.
4. Em `APP_ENV=homolog|prod` e na suíte de testes, **fallback silencioso para
   SQLite é proibido** e a ausência de configuração MariaDB falha no boot com
   `ImproperlyConfigured`.
5. Constraints transacionais e de unicidade são escritas e validadas contra o
   MariaDB 10.5 real, incluindo `TransactionTestCase` de concorrência.
6. **EOL documentado como risco aceito:** MariaDB 10.5 está em fim de vida
   upstream; a permanência é uma restrição institucional. O upgrade de major
   exige novo ADR, ensaio de cutover e validação de todas as constraints.

## Consequências

**Positivas**

- Paridade total entre testes/CI e produção, eliminando surpresas de motor.
- Menos superfície de dependências (sem `psycopg`, sem PGDG na imagem).
- Constraints físicas comprovadas no mesmo SGBD que as aplicará.

**Negativas / mitigações**

- Imagem de runtime usa `mariadb-client` para backup/restore (`mysqldump`).
- Recursos específicos de PostgreSQL (ex.: `skip_locked`) ficam proibidos; a
  concorrência usa `select_for_update()` simples, compatível com 10.5.
- O EOL exige acompanhamento: risco registrado em `docs/deploy/README.md` e
  reavaliado a cada ciclo de manutenção.
