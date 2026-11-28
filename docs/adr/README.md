# Architecture Decision Records (ADRs)

Registro das decisões arquiteturais da Reformulação Normativa do Sistema
Inscrições CEA. Cada ADR é imutável após aprovação; mudanças de rumo geram um
novo ADR que referencia e, quando aplicável, substitui o anterior.

| ADR | Título | Etapa | Status |
|---|---|---|---|
| [ADR-001](ADR-001-mariadb-10-5-e-django-5-2-lts.md) | MariaDB 10.5.21 e Django 5.2 LTS como plataforma oficial | P0-1 | Aceito |
| [ADR-002](ADR-002-monolito-modular-e-dono-unico-de-estado.md) | Monolito modular e dono único de estado | P0-1 | Aceito |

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
