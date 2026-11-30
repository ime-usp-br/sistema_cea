# Importação de dados legados (dump SQL + storage)

Guia operacional para recuperar os dados do sistema legado (Laravel/MariaDB) e
importá-los no sistema novo. O legado tem o **projeto e o banco em servidores
separados**, mas ambos pertencem ao mesmo projeto.

## Visão geral

- `manage.py import_legacy_sql` lê o dump SQL do MariaDB e importa inscrições,
  catálogo, períodos, pagamentos/boletos, triagens, reuniões, eventos, anexos e
  comprovantes.
- `manage.py import_legacy_data` continua existindo para o formato JSON
  (usado pelo fluxo de resgate e pelos testes `TS-IMP-*`).
- O parser do dump está em `apps/imports/sql_dump.py`; o importador em
  `apps/imports/importers.py`; o comando em
  `apps/imports/management/commands/import_legacy_sql.py`.

## 1. Descobrir a pasta correta do storage no legado

O erro mais comum é tarizar `storage/app` do projeto, quando o disco `local`
aponta para outro lugar. No Laravel 8, o root do disco é definido em
`config/filesystems.php` (ou por variável de ambiente).

```bash
cd /var/www/inscricoes-cea

php -r "require 'vendor/autoload.php'; \$app=require 'bootstrap/app.php'; \$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap(); echo 'storage_path: '.storage_path().PHP_EOL; echo 'default disk: '.config('filesystems.default').PHP_EOL; print_r(config('filesystems.disks'));"
```

Regras:

- `storage_path()` é o caminho do diretório `storage/` do Laravel, **não
  necessariamente** o root usado pelos anexos.
- Os anexos usam o disco `local` (ou o disco configurado no model). Veja
  `config('filesystems.disks.local.root')`.
- O `path` das tabelas `attachments` e `deposit_receipts` é
  `<protocolo>/<arquivo>`, relativo a esse root.
- O disco `public` (normalmente `storage/app/public`) é para arquivos
  públicos; não confunda com o disco dos anexos.

### Caso deste projeto

No ambiente atual do legado:

| Item | Caminho |
|---|---|
| Projeto Laravel | `/var/www/inscricoes-cea` |
| `storage_path()` | `/var/www/inscricoes-cea/storage` |
| **root do disco `local`** | **`/storage/inscricoes-cea/app`** |
| `local` no `.env`/config | `FILESYSTEM_DRIVER=local` |

Portanto o archive correto contém `app/<protocolo>/<arquivo>`, e o
`--storage-root` deve apontar para a pasta `app` (o root do disco `local`).
O `storage/app` dentro de `/var/www/inscricoes-cea` era antigo/em desuso e não
continha os arquivos referenciados pelo dump.

## 2. Gerar o dump SQL

Se ainda não houver dump:

```bash
# no servidor do banco (ou com acesso ao MariaDB)
mariadb-dump -u <usuario> -p <banco> > "$HOME/cea_$(date +%Y%m%d_%H%M).sql"
```

Tabelas lidas pelo importador: `applications`, `semesters`, `bank_slips`,
`attachments`, `deposit_receipts`, `triages`, `consultation_meetings`,
`events`. Outras tabelas do dump são ignoradas.

Não versionar o dump: ele contém dados pessoais.

## 3. Empacotar o storage correto (a partir do home)

Não crie arquivos dentro do projeto no servidor de produção.

```bash
cd "$HOME"
tar -czf "$HOME/cea-storage-local-$(date +%Y%m%d).tar.gz" \
  -C /storage/inscricoes-cea app

ls -lh "$HOME"/cea-storage-local-*.tar.gz
sha256sum "$HOME"/cea-storage-local-*.tar.gz
find /storage/inscricoes-cea/app -type f | wc -l
```

Se não tiver permissão de leitura:

```bash
sudo tar -czf "$HOME/cea-storage-local-$(date +%Y%m%d).tar.gz" \
  -C /storage/inscricoes-cea app
sudo chown "$USER:$USER" "$HOME"/cea-storage-local-*.tar.gz
```

Não é preciso tarizar `storage/logs` nem `storage/framework`.

## 4. Transferir para a máquina de dev

```bash
cd "$HOME"
scp -P <porta> <usuario>@<servidor>:"$HOME"/cea-storage-local-*.tar.gz "$HOME"/
sha256sum "$HOME"/cea-storage-local-*.tar.gz
```

Alternativa com retomada:

```bash
rsync -avz --partial --progress \
  <usuario>@<servidor>:"$HOME"/cea-storage-local-*.tar.gz "$HOME"/
```

## 5. Extrair e importar no Docker

Mantenha o storage fora do repositório e monte-o apenas na execução:

```bash
mkdir -p "$HOME/cea-legacy-storage-local"
tar -xzf "$HOME"/cea-storage-local-*.tar.gz -C "$HOME/cea-legacy-storage-local"

find "$HOME/cea-legacy-storage-local/app" -type f | wc -l

cd /home/ayrtondouglas/ime/dev/sistema_cea
docker compose run --rm \
  -v /home/ayrtondouglas/cea-legacy-storage-local:/legacy-storage:ro \
  web python manage.py import_legacy_sql \
    --dump /app/tmp/cea_20260925_1000.sql \
    --storage-root /legacy-storage/app \
    --update
```

Observações:

- Use o caminho **absoluto do host** no `-v` quando o comando for executado por
  uma sessão em sandbox (o `$HOME` da sessão pode ser outro).
- Se o dump também estiver fora do projeto, monte-o:
  `-v /home/ayrtondouglas/cea-dump:/legacy-dump:ro` e use
  `--dump /legacy-dump/<arquivo>.sql`.
- O `--storage-root` deve ser o root do disco `local` (a pasta que contém
  `<protocolo>/<arquivo>`), não o `storage/` do Laravel.
- Todo caminho de anexo é resolvido com `Path.resolve()` e validado com
  `is_relative_to(attachments_root)`. Caminhos como `../../etc/passwd` são
  rejeitados com erro e código de saída `!= 0` (`RN-039`).

## Flags do comando

| Flag | Descrição |
|---|---|
| `--dump <arquivo.sql>` | Obrigatório. Dump MariaDB. |
| `--storage-root <pasta>` | Root do disco `local`. Se omitido, anexos/comprovantes são ignorados com aviso. |
| `--update` | Reimporta/atualiza inscrições já importadas por *upsert* idempotente e não destrutivo. Sem ela, protocolos duplicados geram erro (`TS-IMP-007`). |
| `--dry-run` | Valida o lote e relata o que seria importado, **sem gravar** dados nem arquivos. |
| `--limit N` | Processa apenas as N primeiras inscrições (teste). |

## Mapeamento de status legados

O importador é estrito (`RN-039`):

- `"Aguardando pagamento"` → `awaiting_payment`;
- `"Cancelada"` / `"Cancelado"` → `canceled`;
- `"Aguardando resultado da triagem"`, `"Aprovado como projeto"`,
  `"Aprovado como consulta"`, `"Não aprovado"` e os status de reunião de
  consulta seguem o mapa de `apps/imports/sql_dump.py`.

Qualquer status não reconhecido gera erro explícito. **Não existe fallback
silencioso** para `awaiting_payment`/`submitted`.

## Códigos de saída

- `0`: lote concluído sem erros (ou `--dry-run`, que apenas relata).
- `!= 0` (`CommandError`): qualquer erro no lote fora de `--dry-run`
  (status desconhecido, anexo fora do root, falha de gravação etc.).

Em produção, rode primeiro `--dry-run` e só depois a carga efetiva.

## Idempotência e preservação (`--update`)

Com `--update`, o comando pode ser repetido com segurança:

- Inscrições são atualizadas no lugar (o `owner` e o `dataset_audit_*` são
  preservados).
- Catálogo, taxas, instrumentos, eventos `legacy.*`, anexos e comprovantes usam
  *upsert* por chave determinística, **sem `DELETE` físico** (`RN-013`/`RN-039`).
- Triagens e reuniões usam `update_or_create`.
- Os totais ficam estáveis entre execuções.
- Inscrições já resgatadas (`owner != None`), com `RefundRequest` ou com
  eventos/pagamentos criados no novo portal são **preservadas integralmente**:
  o dump não regride o estado atual.
- `legacy_contact_email_norm` e `legacy_tax_id_norm` são preenchidos para a
  busca indexada do resgate em 2 fatores (`RN-037`).

Sem `--update`, a segunda execução falha com `protocolo duplicado` para cada
registro já existente. Isso é intencional.

## Atomicidade, taxa desconhecida e journal de storage

Cada inscrição é importada dentro de uma transação própria (`RGN-010`). Se
qualquer etapa do registro falhar, apenas aquela inscrição é revertida; os
registros seguintes continuam sendo processados e o comando termina com código
de saída `!= 0` e o resumo dos erros.

- **Taxa desconhecida não é mapeada:** `relativoA` fora do mapa de taxas
  (`application_fee`, `project_fee`, `supplement_fee`) levanta
  `UnknownFeeTypeError`. O conversor isola o registro em quarentena, reporta o
  protocolo e a taxa inválida e não persiste nenhuma entidade daquela
  inscrição. Não existe fallback silencioso para `application_fee`.
- **Status desconhecido também é isolado:** `status` fora do mapa canônico
  levanta `ValueError` na conversão. Com `conversion_errors`, o protocolo e o
  erro são reportados, o registro não é convertido e o lote continua.
- **Journal de storage:** antes de gravar um anexo ou comprovante, a importação
  registra a intenção em `legacy_import/storage_journal.json` com
  `storage_key`, `sha256`, protocolo e estado `pending`. Depois do commit da
  transação o estado vira `committed`. Se a transação falhar, o arquivo e a
  entrada são removidos; resíduos de processo interrompido são limpos no início
  da importação seguinte (`--update` incluso).
- **Chave determinística:** arquivos importados usam
  `legacy_import/<protocolo>/<purpose>/<sha256>-<nome>`. A reimportação após
  rollback regrava a mesma chave e não duplica `FileAsset`.
- **`--dry-run`:** valida e reverte o lote, não grava arquivos nem entradas de
  journal.

## Histórico de auditoria e decisão final

A importação preserva o histórico acadêmico do legado sem fabricar submissões
ou revisões `dataset_audit_*` inexistentes no dump (`RGN-010`).

- **Parecer final:** o `status` terminal é convertido para `final_decision` e
  `dataset_audit_state` na própria inscrição, mantendo `lifecycle_status` como
  estado do ciclo de vida (`RGN-006`):

  | `status` legado | `final_decision` | `dataset_audit_state` |
  |---|---|---|
  | Aprovado como projeto | `approved_as_project` | `approved` |
  | Aprovado como consulta | `approved_as_consultation` | `approved` |
  | Não aprovado | `not_approved` | `rejected` |

  `final_decision_note` e `final_decision_recorded_at` vêm da triagem/reunião
  correspondente (ou do `updated_at` da inscrição). `final_decision_recorded_by`
  permanece nulo, porque o dump não identifica um usuário do novo portal.
- **Trilha somente leitura:** cada triagem/reunião com decisão, nota ou feedback
  gera `ApplicationEvent` `legacy.audit_review` e o parecer terminal gera
  `legacy.final_decision`, com `metadata` contendo decisão, nota e origem. Os
  eventos são deduplicados por `event_code` + `legacy_id` na reimportação.
- **Anexos e comprovantes:** usam o mesmo `storage_journal` descrito acima;
  falha após a gravação física remove o arquivo e a intenção, e a limpeza
  idempotente roda antes de cada lote.
- **Inscrições já movimentadas no portal:** `--update` não regrava parecer,
  taxa, auditoria ou eventos de inscrição protegida (dono, eventos do novo
  portal, reembolso, isenção/cancelamento ou instrumento não legado).

## Validação

```bash
docker compose exec web python manage.py shell -c "
from applications.models import ServiceApplication, ApplicationAttachment, ApplicationEvent
from meetings.models import ProjectScreening, ConsultationMeeting
from payments.models import FeeRequirement, PaymentInstrument
from bank_slips.models import BankSlipPaymentInstrument
from files.models import FileAsset
qs = ServiceApplication.all_objects.filter(origin='imported')
print('apps', qs.count())
print('anexos', ApplicationAttachment.objects.filter(application__in=qs).count())
print('comprovantes', FileAsset.objects.filter(application__in=qs, purpose='payment_receipt').count())
print('triagens', ProjectScreening.objects.filter(application__in=qs).count())
print('reuniões', ConsultationMeeting.objects.filter(application__in=qs).count())
print('pareceres', qs.exclude(final_decision__isnull=True).count())
print('auditorias', qs.exclude(dataset_audit_state__isnull=True).count())
print('eventos', ApplicationEvent.objects.filter(application__in=qs).count())
print('taxas', FeeRequirement.objects.filter(application__in=qs).count())
print('instrumentos', PaymentInstrument.objects.filter(fee_requirement__application__in=qs).count())
print('boletos', BankSlipPaymentInstrument.objects.filter(payment_instrument__fee_requirement__application__in=qs).count())
"
```

Páginas para conferir:

- `/inscricoes/?term=all` — todas as inscrições.
- `/inscricoes/<protocolo>/` — ficha com descrição, catálogo, financeiro,
  agendamentos e anexos.

## Problemas comuns

| Sintoma | Causa provável | Ação |
|---|---|---|
| Muitos `Arquivo ausente` | `--storage-root` aponta para o `storage/app` antigo ou para o lugar errado | Descubra o `local.root` com `config('filesystems.disks')` e tarize o caminho correto. |
| Só alguns protocolos têm arquivos | Dump e storage de snapshots/ambientes diferentes, ou storage parcial | Confira a interseção de protocolos; obtenha o storage do mesmo snapshot do dump. |
| Linhas de anexo não vinculadas | `attachments`/`deposit_receipts` com `applicationID` fora da tabela `applications` | São órfãs; não há inscrição para vincular. |
| Datas erradas | Fuso do dump | O dump usa `TIME_ZONE='+00:00'`; o importador grava datetimes aware. |
| `protocolo duplicado` | Rodou sem `--update` | Use `--update` para reimportar. |
| Anexo aparece na ficha mas download falha | Metadado importado sem arquivo | Verifique o `--storage-root` e o `FileAsset.storage_key` no volume. |

## Testes

```bash
docker compose exec web python -m pytest apps/imports/test_sql_dump.py -q --no-cov
docker compose exec web python -m pytest apps/imports/tests.py -q --no-cov
```

Também vale rodar a suíte completa antes de commitar:

```bash
docker compose exec web python -m pytest -q
docker compose exec web ruff check .
docker compose exec web mypy apps/imports
```

## Segurança

- Dump e storage contêm dados pessoais. Mantenha-os em `$HOME` ou `tmp/`
  (este último é ignorado pelo Git) e nunca os commite.
- Não coloque credenciais de banco/SSH neste documento nem em scripts
  versionados.
- Caminhos de anexo são confinados ao `--storage-root` (proteção contra *path
  traversal*); caminhos absolutos fora do root também são rejeitados.
- `--update` nunca apaga `FeeRequirement`, `PaymentInstrument`,
  `ApplicationEvent` ou `FileAsset` e preserva inscrições já movimentadas no
  portal (`owner != None`, `RefundRequest`, eventos/pagamentos novos).

## Ensaio de cutover e DR

O ensaio completo (dump real, restore em banco descartável, `media/` e
checklist dos 7 critérios da Seção 12) está em
[`CUTOVER_DR.md`](CUTOVER_DR.md). Ordem recomendada:

1. `import_legacy_sql --dry-run` sobre o dump real, sem `--update`;
2. conferir contagens/status mapeados e ausência de `Arquivo ausente`
   inesperado;
3. carga efetiva com `--update` em ambiente descartável;
4. restore de banco + `media/` do mesmo ponto no tempo;
5. validar login, ficha, anexo, comprovante, Pix/boleto fake e relatórios;
6. registrar data, duração, responsável e checksums, e descartar o ambiente.
