# Cobertura por risco — fechamento P2-2

> Baseline de fechamento da Reformulação Normativa (P0-1–P2-2).
> Este documento é versionado em `docs/`; os relatórios de auditoria originais
> permanecem intocados em `docs/auditoria/**`.

## 1. Método

- **Fonte de verdade:** `docs/TEST_SCENARIOS.md`, testes em `apps/**/test*.py`
  e E2E em `e2e/**/test_*.py`.
- **Gate automatizado:** `scripts/check_coverage_gate.py` (módulos críticos ≥
  80% e linhas alteradas ≥ 70%) executado no CI após o pytest.
- **Rastreabilidade:** `scripts/gen_test_inventory.py` e
  `scripts/gen_test_traceability.py`; o meta-teste em `apps/base/tests.py`
  impede IDs órfãos ou testes sem `TS-*`/`TST-*`.
- **Cobertura ≠ correção:** “Coberto” significa que há teste que falharia se a
  regra fosse removida, com efeito de estado/DB ou resposta observável.

## 2. Achados de qualidade `QA-015..028`

| ID | Risco original | Status em P2-2 | Evidência |
|---|---|---|---|
| QA-015 | Relatório financeiro sem múltiplos instrumentos/refund/status global | Coberto | `TS-REP-001/008/009/015`; `apps/reports/tests.py`; E2E `test_backoffice_e2e.py` |
| QA-016 | `--update` tratado como destruição; sem path traversal/retenção | Coberto | `TS-IMP-010/011/012`; `apps/imports/test_sql_dump.py`; `--update` preserva histórico |
| QA-017 | Pirâmide achatada; regras só via banco/framework | Parcial (melhorado) | Serviços exercitados em `test_financial_core_p0_4.py`, `test_academic_flow_p0_5.py`, `test_outbox.py`; ainda há testes de integração predominantes |
| QA-018 | Testes escrevem estado direto e reproduzem bypass | Parcial (melhorado) | Fluxos novos passam por `ApplicationStateService`, `FeeWaiverService`, `RefundRequestService`, `PixPaymentService`; testes históricos pontuais mantidos |
| QA-019 | Isenção testada sem zerar valor | Coberto | `TS-FEE-010/011`; `TST-PAY-101..104`; `FeeWaiverService` grava `amount=0,00` |
| QA-020 | Reembolso com mesma pessoa solicitando/aprovando/executando | Coberto no fluxo | Candidato solicita (`TS-REF-001`); Secretaria/Administrador decide (`RefundActionView`, `POST`+CSRF). Teste negativo de staff-dono não existe; risco residual baixo |
| QA-021 | Telas só verificam 200/texto | Parcial (melhorado) | `TS-ACAD-001..009`, `TS-PAY-009..012`, `TS-REP-013/016`, `TS-NFR-001/002` assertam estado/HTML |
| QA-022 | Fallback de PDF inválido afirmado como sucesso | Aceito/documentado | `apps/documents/tests.py::test_pdf_fallback_sem_weasyprint_retorna_mock` valida o fallback didático; produção usa WeasyPrint na imagem |
| QA-023 | Cancelamento externo falho vira sucesso local | Coberto/limitado | `TS-ACAD-004/009`, `TS-BSL-007/011`; `cancel_external_charge` é *best-effort* e o cancelamento formal usa `strict_bank_slip` |
| QA-024 | Transferência de auditoria sem lifecycle | Coberto | `TS-ACAD-008`; `TS-AUD-015`; `test_academic_flow_p0_5.py` |
| QA-025 | Jobs/beat sem teste de implantação | Parcial | `TS-PIX-012` exercita a task de reconciliação; `beat` é serviço único no Compose (`docs/deploy/README.md`) e `CELERY_BEAT_SCHEDULE` é validado no boot |
| QA-026 | BCC/ausência de envio pouco verificados | Coberto | `TS-NOT-014` (BCC CEA) e `apps/notifications/test_triggers.py`; `TS-MAN-003/008` (não envia) |
| QA-027 | Relógio real sem freeze | Parcial | Testes de janela usam `timezone.localdate()` e períodos explícitos; E2E fixa `TZ=America/Sao_Paulo`; freeze global não é exigido |
| QA-028 | Fixtures com CPF válido-formatado | Coberto por política | Massa E2E/dev é sintética (`seed_e2e`, `e2e_create_user`, factories); dumps reais ficam fora do Git |

## 3. Contradições documentais `C-01..C-20`

| ID | Tema | Resolução em P2-2 | Onde verificar |
|---|---|---|---|
| C-01 | README com “Starter Kit”/stack antiga | README reescrito com stack real | `README.md` §1–§3 |
| C-02 | ARCHITECTURE com MySQL/OAuth2 | Stack MariaDB 10.5.21 + OAuth 1.0a | `ARCHITECTURE.md` §3, §44.3 |
| C-03 | Rotas fictícias (`/entrar`, `/gestao/periodos`) | Lista canônica de rotas reais | `ARCHITECTURE.md` §42 |
| C-04 | Pós-pagamento de Projeto | Fluxo 09/11: `awaiting_payment → awaiting_screening_scheduling` | `TS-PAY-008`; `advance_lifecycle_after_application_fee` |
| C-05 | Quem cria reembolso | Candidato solicita; Secretaria decide | `TS-REF-001`; `RefundRequestCreateView`/`RefundActionView` |
| C-06 | Troca boleto→Pix e cancelamento externo | Troca supersede localmente; cancelamento externo ocorre no cancelamento formal/confirmação manual. **Risco residual:** boleto substituído pode seguir pagável no DDA até a baixa | `TS-PAY-004`; `cancel_open_charges`, `cancel_external_charge`; monitorar via reconciliação |
| C-07 | Pix expirado | Job `expire_stale_pix_task` expira por validade; novo Pix permitido | `TS-PAY-007`; `apps/pix/tasks.py` |
| C-08 | Template manda pagar após auditoria | Templates 09/11 revisados (sem cobrança indevida) | `TS-NOT-003/011`; `apps/notifications/migrations/*` |
| C-09 | Pagar antes de auditar | `ApplicationStateService` bloqueia auditoria sem taxa paga/isenta | `TS-AUD-001`, `TS-ACAD-001` |
| C-10 | Reembolso administrativo | Candidato solicita; Secretaria aprova/executa | `TS-REF-001..003` |
| C-11 | Templates faltantes | Templates canônicos de 09/11 e notificações cobertos | `TS-NOT-001..019` |
| C-12 | Retry de notificação | Outbox + task com retry/backoff; Redis indisponível não derruba o fluxo | `TS-NOT-016..019` |
| C-13 | Retenção/hard delete | `soft_deleted_at`; importador `--update` não apaga; Admin blindado | `TS-APP-010`, `TS-IMP-012`, `TS-SEC-008` |
| C-14 | Conversão para Projeto sem auditoria | Conversão habilita auditoria conforme dono/estado | `TS-MOD-006`, `TS-MOD-007` |
| C-15 | “216/216” como prova de correção | Substituído por matriz de risco + gate de cobertura | Este documento; `TEST_TRACEABILITY.md` |
| C-16 | Levantamento histórico tratado como atual | Documento marcado como diagnóstico histórico; código/rotas prevalecem | `docs/auditoria/_arquivo/relatorios_20261129-052056/LEVANTAMENTO_PROCESSOS_E2E.md` (contexto), `ARCHITECTURE.md` §42 |
| C-17 | Funcionalidades “ausentes” já implementadas | Lixeira, histórico, filtros e relatórios existem | `TS-ACAD-005`, `TS-REP-013/016` |
| C-18 | Isenção sem zerar valor | `FeeWaiverService` zera `amount` e registra motivo/responsável | `TS-FEE-010/011`; `fee_waivers` |
| C-19 | Docente/candidato com acesso financeiro indevido | Autorização por objeto em downloads e telas financeiras | `TS-SEC-009`; `TS-FILE-002/003` |
| C-20 | Conversão para Projeto não habilita auditoria | Estado e `dataset_audit_state` atualizados na conversão | `TS-MOD-006`; `TS-MEET-014` |

## 4. Riscos residuais e decisões

1. **C-06 (boleto substituído no DDA):** a troca de método marca o boleto como
   `superseded` e o cancelamento formal/manual baixa a cobrança; não há
   cancelamento externo síncrono na troca. O risco é monitorado pela
   reconciliação e pelo painel de inadimplência. Não bloqueia o merge P2-2;
   deve ser reavaliado antes de multi-host/volume alto.
2. **QA-020 (SoD de reembolso):** o fluxo separa candidato e equipe; falta um
   teste negativo específico para staff que também é dono. O bloqueio geral de
   conflito de interesse já existe em auditoria/parecer/triagem.
3. **QA-025 (beat):** a task é testada diretamente; a prova de agendamento é o
   `CELERY_BEAT_SCHEDULE` e o serviço `beat` único no Compose.
4. **QA-027 (relógio):** testes usam datas explícitas e `TZ` fixo; freeze
   global não é obrigatório para o gate.

## 5. Gate de saída

- `pytest` completo verde sobre MariaDB 10.5.21.
- Ruff (`S`/`DJ`), MyPy e `makemigrations --check` limpos.
- `scripts/check_coverage_gate.py` verde (módulos críticos e diff).
- E2E P0 em PR/push main e suíte completa em nightly.
- `pip-audit` sem vulnerabilidades conhecidas.
- `manage.py check --deploy` limpo com variáveis de produção.
- `scripts/prod-check.sh` e `docker compose config` sem regressão.
