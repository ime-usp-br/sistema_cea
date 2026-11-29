# ADR-009 — Deploy imutável via GHCR e paridade de homologação

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P1-4
- **Rastreabilidade:** `RN-041(b–e)`, `DEC-047`, `DEC-048`, `DEC-049`,
  `DEC-050`, `OPS-001`–`003`, `OPS-020`, `SEC F-002`, `SEC F-003`,
  `SEC F-023`, `API-006`

## Contexto

A stack de deploy ainda declarava `build:` no compose principal e usava
`APP_IMAGE:-sistema-cea-app:latest`. Cada deploy podia reconstruir a imagem no
host a partir da branch atual, sobrescrevendo a tag `latest`; não havia
artefato imutável, rastreabilidade de commit nem rollback confiável. O
`beszel-agent` estava no `docker-compose.yml` com `KEY`/`TOKEN` em texto claro
e bind mounts, o que quebrava `scripts/prod-check.sh` e expunha segredos.

Homologação aceitava `DEBUG=True` e `runserver`, divergindo da pilha de
produção. A simulação de pagamento dependia de `settings.DEBUG`, impedindo
testes manuais com `DEBUG=False` + Gunicorn + WhiteNoise. Também faltava
fixar o domínio canônico `https://cea.sistemas.ime.usp.br`, a confiança nos
cabeçalhos do NPM e a allowlist opcional `PIX_WEBHOOK_ALLOWED_IPS`.

## Decisão

1. **Imagem imutável (GHCR)**
   - O CI publica `ghcr.io/ime-usp-br/sistema_cea:<git-sha>` somente após
     `ruff`, `mypy`, `pytest` e a meta de cobertura passarem, apenas em `main`
     e tags `v*`.
   - A imagem recebe `LABEL org.opencontainers.image.revision=<git-sha>`, e o
     `GIT_SHA` também aparece no log de boot do entrypoint.
   - `docker-compose.yml` não tem `build:` e exige
     `image: "${APP_IMAGE:?...}"`. Apenas `docker-compose.local.yml` mantém
     `build:` para hot reload.
   - Rollback = redeploy de uma tag SHA anterior (ou digest imutável), sem
     reconstruir código no host.
2. **beszel-agent em overlay**
   - O agente sai da stack principal e vai para
     `docker-compose.monitoring.yml`, com `BESZEL_KEY`/`BESZEL_TOKEN`
     obrigatórios via ambiente e volume nomeado para estado.
   - `scripts/prod-check.sh` volta a validar 100% a stack principal, agora
     também rejeitando `build:` e segredos/`beszel-agent` hardcoded.
3. **Paridade homolog/prod e simulação explícita**
   - `APP_ENV=homolog` aplica as mesmas travas de `prod` (`DEBUG=False`,
     `DJANGO_ENV=production`, Gunicorn, WhiteNoise, `RUN_SEEDERS=false`).
   - `SimulatePaymentView` e o context processor dependem de
     `ALLOW_PAYMENT_SIMULATION`, nunca de `DEBUG`. A flag é proibida em
     `APP_ENV=prod` (`ImproperlyConfigured`) e permitida em dev/homolog/test.
4. **Domínio canônico e webhook M2M**
   - Produção usa `APP_URL=https://cea.sistemas.ime.usp.br`,
     `ALLOWED_HOSTS=cea.sistemas.ime.usp.br`,
     `CSRF_TRUSTED_ORIGINS=https://cea.sistemas.ime.usp.br` e
     `SECURE_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO,https`.
   - `RATE_LIMIT_TRUST_X_FORWARDED_FOR=True` faz o webhook M2M usar o IP real da
     origem (WSPIX) em vez do IP compartilhado do NPM, evitando 429 artificial
     (`API-006`). O perfil do webhook permanece dedicado e separado (`m2m:`).
   - `PIX_WEBHOOK_ALLOWED_IPS` é allowlist opcional; o `X-Token` continua
     obrigatório e é comparado em tempo constante (`secrets.compare_digest`).
5. **Backup e DR**
   - O backup oficial (MariaDB + volume `media/` + envs do Portainer) é
     delegado à TI do IME-USP (`DEC-048`).
   - `scripts/backup-db.sh`/`restore-db.sh` permanecem para snapshots manuais
     pré-deploy/migração. O guia de deploy documenta RTO/RPO alvo, verificação
     de checksum, inclusão de `media/` e ensaio periódico de restauração.

## Consequências

- O artefato testado é exatamente o implantado; deploy e rollback são rápidos e
  rastreáveis por SHA/digest.
- Homologação reproduz produção, com única diferença explícita e auditável na
  flag de simulação.
- Segredos do Beszel deixam o compose versionado e passam a vir do ambiente.
- O webhook Pix não sofre 429 por compartilhamento de IP do proxy, e a
  allowlist opcional adiciona defesa em profundidade sem quebrar o contrato.
- O host de produção não compila; depende de pull autenticado no GHCR (token
  de leitura a configurar no Portainer).

## Alternativas descartadas

- Build no host por tag Git ou manter `:latest` reconstruída: não garante
  imutabilidade nem rollback confiável (`DEC-047`).
- Homologação com `DEBUG=True`: mascara diferenças de WhiteNoise/Gunicorn e
  viola a paridade (`DEC-049`).
- Simulação controlada por `DEBUG`: impede homolog com `DEBUG=False` e mistura
  diagnóstico com regra de negócio.
- Manter `beszel-agent` no compose principal com segredos: vaza credenciais e
  invalida o `prod-check`.
- Allowlist obrigatória de IP: a USP/WSPIX pode não fornecer IP fixo; o token
  forte + verificação ativa permanecem a defesa primária.
