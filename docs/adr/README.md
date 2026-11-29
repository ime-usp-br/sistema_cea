# Architecture Decision Records (ADRs)

Registro das decisões arquiteturais da Reformulação Normativa do Sistema
Inscrições CEA. Cada ADR é imutável após aprovação; mudanças de rumo geram um
novo ADR que referencia e, quando aplicável, substitui o anterior.

| ADR | Título | Etapa | Status |
|---|---|---|---|
| [ADR-001](ADR-001-mariadb-10-5-e-django-5-2-lts.md) | MariaDB 10.5.21 e Django 5.2 LTS como plataforma oficial | P0-1 | Aceito |
| [ADR-002](ADR-002-monolito-modular-e-dono-unico-de-estado.md) | Monolito modular e dono único de estado | P0-1 | Aceito |
| [ADR-003](ADR-003-auth-usp-admin-blindado-e-sigilo-docente.md) | Autenticação USP, Admin blindado e sigilo do Docente | P0-2 | Aceito |
| [ADR-004](ADR-004-schema-canonico-e-dono-unico-de-estado.md) | Schema canônico, constraints e dono único de estado | P0-3 | Aceito |
| [ADR-005](ADR-005-nucleo-financeiro-isencao-reembolso-e-idempotencia.md) | Núcleo financeiro: isenção, reembolso integral e idempotência | P0-4 | Aceito |
| [ADR-006](ADR-006-fluxo-academico-09-11-parecer-final-e-lixeira.md) | Fluxo acadêmico 09/11, Parecer Final e Lixeira | P0-5 | Aceito |
| [ADR-007](ADR-007-celery-beat-outbox-e-observabilidade.md) | Celery beat, Outbox de notificações e observabilidade | P1-1 | Aceito |
| [ADR-008](ADR-008-relatorios-performance-e-privacidade-lgpd.md) | Relatórios, paginação, performance e privacidade/LGPD | P1-3 | Aceito |
| [ADR-009](ADR-009-deploy-imutavel-ghcr-e-paridade-homologacao.md) | Deploy imutável via GHCR e paridade de homologação | P1-4 | Aceito |
| [ADR-010](ADR-010-padrao-pt-br-e-wcag-aa.md) | Padrão pt-BR, WCAG 2.1/2.2 AA e páginas de erro próprias | P2-1 | Aceito |

## Convenções

- **Status:** Proposto, Aceito, Substituído, Rejeitado.
- **Contexto:** forças e restrições que motivaram a decisão.
- **Decisão:** o que foi decidido, em termos verificáveis.
- **Consequências:** impactos positivos, negativos e mitigações.
- **Rastreabilidade:** regras/decisões normativas associadas (`RN-*`, `DEC-*`,
  `AUD-SPEC-*`).

A documentação versionada do projeto é a fonte de verdade operacional. Os ADRs
explicam o **porquê**; os guias (`docs/deploy/`, `docs/DATABASE_SCHEMA.md`,
`docs/ARCHITECTURE.md`) explicam o **como**.
