# Ensaio de cutover e DR — fechamento P2-2

> Ensaio documentado e repetível para homologação/produção. Não executa
> mudanças em produção; usa banco descartável e dump/storage reais fora do Git.

## 1. Pré-requisitos

- Dump SQL real do legado e archive do storage `local` fora do repositório
  (ver `docs/IMPORTACAO_DADOS_LEGADOS.md`).
- Acesso a um MariaDB 10.5.21 descartável (homologação ou container novo).
- Imagem imutável do GHCR publicada pelo CI (`APP_IMAGE=<sha>`).
- Backup recente de banco + volume `media/` do ambiente de origem, com
  `.sha256` conferido.
- Janela acordada com a TI do IME-USP e responsável registrado.

## 2. Sequência de ensaio

### 2.1 Validar o dump sem gravar (dry-run)

```bash
APP_IMAGE=ghcr.io/ime-usp-br/sistema_cea:<sha> \
docker compose run --rm \
  -v /home/<usuario>/cea-legacy-storage-local:/legacy-storage:ro \
  -v /home/<usuario>/cea-dump.sql:/app/tmp/cea-dump.sql:ro \
  web python manage.py import_legacy_sql \
    --dump /app/tmp/cea-dump.sql \
    --storage-root /legacy-storage/app \
    --dry-run
```

Conferir no relatório:

- contagem de inscrições, taxas, instrumentos, eventos e anexos;
- status legados mapeados (`TS-IMP-009`) e zero status desconhecido;
- `Arquivo ausente` apenas para órfãos reais do legado (`TS-IMP-008`);
- nenhuma escrita em banco/media no modo `--dry-run` (`TS-IMP-010`).

### 2.2 Restore em banco descartável

```bash
# banco: criar schema vazio descartável (nunca o de produção)
DB_HOST=<host-descartavel> DB_NAME=cea_cutover DB_USER=... DB_PASSWORD=... \
  APP_IMAGE=<sha> RUN_MIGRATIONS=true docker compose up -d web

# banco: restaurar o dump de backup do ambiente de origem
APP_IMAGE=<sha> \
  scripts/restore-db.sh /caminho/backup.sql.gz --confirm-prod

# media: restaurar o volume correspondente ao MESMO ponto no tempo
docker run --rm -v sistema_cea_media:/media -v /caminho/media.tar.gz:/src.tar.gz:ro \
  alpine sh -c 'tar -xzf /src.tar.gz -C /media'
```

Validar checksums antes e depois; não apagar o backup original.

### 2.3 Carga efetiva do legado (idempotente)

```bash
APP_IMAGE=<sha> \
docker compose run --rm \
  -v /home/<usuario>/cea-legacy-storage-local:/legacy-storage:ro \
  -v /home/<usuario>/cea-dump.sql:/app/tmp/cea-dump.sql:ro \
  web python manage.py import_legacy_sql \
    --dump /app/tmp/cea-dump.sql \
    --storage-root /legacy-storage/app \
    --update
```

Repetir uma vez para provar idempotência (`--update` não duplica nem apaga
histórico: `TS-IMP-007/012`).

### 2.4 Smoke funcional

- Login local e Senha Única (faker em homologação; sandbox USP quando houver).
- Ficha de inscrição, catálogo, anexos e PDFs.
- Pagamento Pix/boleto em modo fake (`PAYMENT_GATEWAY_FAKE=True`) e webhook
  Pix com `?verificar=1`.
- Painel da Secretaria, parecer docente, triagem/reunião e relatórios.
- `/health/live/` e `/health/ready/` (`200`; `503` apenas em falha real).
- Nenhum `DEBUG=True`, `ALLOWED_HOSTS=*`, SQLite ou
  `ALLOW_PAYMENT_SIMULATION=True` em homolog/prod.

## 3. Checklist dos 7 Critérios de Aceite (Seção 12)

| # | Critério | Evidência no ensaio | Status |
|---|---|---|---|
| 1 | Regras `RN-001..RN-041` e `CT-RN-001..037` na suíte MariaDB 10.5 | `pytest` completo + `TEST_TRACEABILITY.md` | [ ] |
| 2 | Integridade de dados/constraints MariaDB 10.5 + concorrência | migrações aplicadas, `makemigrations --check`, `TransactionTestCase` | [ ] |
| 3 | Blindagem de segurança e `API-001/002/003/005/006/010/011` | `check --deploy`, testes TS-SEC, webhook ativo, reconciliação | [ ] |
| 4 | Confiabilidade/performance/entrega (beat, outbox, health, GHCR, CI) | `beat` único, Outbox, `/health/*`, imagem por SHA | [ ] |
| 5 | Acessibilidade/privacidade (WCAG AA, aviso, minimização Pix) | E2E NFR, templates 403/404/429/500, data migration de PII | [ ] |
| 6 | Documentação alinhada (README/ARCH/DATABASE/TEST/ADRs) | revisão P2-2 | [ ] |
| 7 | Rastreabilidade de achados irmãos | `API-*`, `SEC F-023`, `PERF-001/004` nos critérios/testes | [ ] |

## 4. Rollback

- **Código:** redeploy da tag SHA anterior (`APP_IMAGE=<sha-anterior> make pull && make up`).
- **Banco:** manter backup pré-cutover; restore apenas se a migração for
  incompatível. Migrações não têm rollback automático.
- **Mídia:** restaurar o volume `media/` do mesmo ponto no tempo do banco.
- **DNS/NPM:** reverter o Proxy Host para o ambiente anterior se o smoke falhar.
- **Segredos:** manter o conjunto anterior no Portainer até o aceite.

## 5. Registro do ensaio

Preencher e anexar ao relatório de execução (não versionar dados pessoais):

| Campo | Valor |
|---|---|
| Data/hora (America/Sao_Paulo) | |
| Responsável | |
| SHA/digest da imagem | |
| Dump (checksum/tamanho) | |
| Storage (checksum/tamanho) | |
| Banco descartável | |
| Duração do dry-run | |
| Duração do restore | |
| Duração da carga | |
| Resultado do smoke | |
| RPO/RTO observados | |
| Riscos residuais | |

## 6. Dependências externas e pendências de aceite

Estes itens não bloqueiam a engenharia nem o merge, mas precisam ser
confirmados antes do cutover ou, no caso de LGPD, após o go-live. Registre a
evidência junto ao ensaio.

| Checkpoint | Dependência | O que validar | Evidência |
|---|---|---|---|
| CEA | Textos e comportamentos acadêmicos | Ratificar o tratamento de faltoso, a promoção Consulta→Projeto e a redação dos templates de notificação/desidentificação. As regras padrão já estão implementadas; ajustes de texto são feitos em `NotificationTemplate`. | Aceite formal do CEA |
| USP (sandbox) | Gateways Pix/Boleto | Smoke de `cancelarBoleto` em boleto pago (`P`), `obterSituacaoLote`, envio de `numeroUspSacado`/`codPesOrg` e ACK/re-disparo do webhook Pix com `?verificar=1`. | Evidência dos smoke tests |
| TI IME-USP | Infraestrutura | `ADMIN_CODPES`, pull da imagem GHCR no Portainer, backup offsite de `media/` com RTO/RPO definidos e eventual liberação de IP do WSPIX. | Checklist da TI em `docs/deploy/README.md` |
| Legado (dump real) | Migração | Executar `import_legacy_sql --dry-run` sobre o dump real e confirmar 100% dos status mapeados antes da carga efetiva com `--update`. | Relatório do dry-run |
| DPO/Jurídico | LGPD | Definir os prazos definitivos de guarda do acervo histórico e o DPIA. Não bloqueia a estreia; a retenção contábil e a anonimização mediada já estão implementadas. | Parecer do DPO |

## 7. Critério de saída

O ensaio é aceito quando os 7 critérios acima estiverem marcados, as
dependências externas aplicáveis estiverem registradas, o smoke funcional
passar, o restore for repetível e o ambiente descartável for destruído
(`docker compose down -v`) com os dados pessoais removidos.
