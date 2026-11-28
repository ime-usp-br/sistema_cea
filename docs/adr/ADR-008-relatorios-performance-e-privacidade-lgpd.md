# ADR-008 — Relatórios, paginação, performance e privacidade/LGPD

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P1-3
- **Rastreabilidade:** `RN-036`, `RN-040`, `DEC-042`, `DEC-045`,
  `DEC-TEC-005`, `PERF-001`–`023`, `PRI-001`–`012`, `SEC F-016`,
  `CT-RN-033`, `CT-RN-036` (parte LGPD)

## Contexto

As listagens operacionais e os relatórios cresciam sem paginação de servidor e
sem índices alinhados às consultas quentes. Havia N+1 em triagens, ficha da
inscrição, relatórios, painel de pendências e PDFs. O relatório financeiro
escolhia `instruments[0]`, exibia PII integral em tela, não registrava
exportações de forma dedicada e podia gerar TSV silencioso quando o XLSX falhava.
O relatório de auditoria contava revisões por submissão em vez de correções
reais. Por fim, a LGPD exigia transparência pública e um fluxo mediado de DSAR,
incluindo anonimização irreversível sem destruir a trilha contábil.

## Decisão

1. **Índices compostos (`T-05.1`)**
   - `service_applications(term,lifecycle_status,created_at)` e `(soft_deleted_at)`;
   - `bank_slip_payment_instruments(bank_status,due_date)`;
   - `application_events(application,occurred_at)` e `(event_code,occurred_at)`;
   - `dataset_audit_submissions(state,submitted_at)`;
   - `pix_webhook_events(pix_reference)`.
2. **Paginação, busca e filtros**
   - Paginação de servidor em 25/50 (`apps/base/pagination.py`) e busca textual
     por protocolo/nome/e-mail com filtros de status/modalidade em `/inscricoes/`,
     `/inscricoes/historico/`, `/inscricoes/excluidas/`, `/triagens/`,
     `/reunioes/`, `/gestao/relatorios/financeiro/` e
     `/gestao/relatorios/auditoria/`.
3. **Performance**
   - `select_related`/`prefetch_related` em triagens, ficha, relatórios,
     `PendingPaymentService` e PDFs, com regressões cobertas por
     `assertNumQueries`.
   - `AcademicTerm.current()` e a lista de semestres em cache Redis, invalidados
     por `post_save`/`post_delete` de `AcademicTerm`.
4. **Relatório financeiro**
   - Instrumento principal é o efetivamente quitado; em duplicidade, o mais
     recente por `paid_at`/data efetiva, com flag de duplicado/excedente e total
     recebido.
   - Colunas de devolução (status, valor devolvido, saldo líquido).
   - CPF/conta mascarados em tela; CSV/XLSX integrais com neutralização de
     fórmulas (`=`, `+`, `-`, `@`, tab, CR).
   - `?term=all` exige confirmação e aviso de sigilo/PII.
   - `openpyxl` real (sem fallback TSV) e `FinancialExportAuditLog` em toda
     exportação (usuário, formato, tipo, semestre, filtros, `row_count`).
5. **Relatório de auditoria**
   - Exibe submissões reais e correções em `needs_correction`.
6. **Privacidade/DSAR**
   - `/privacidade/` público com link no rodapé, cadastro e ficha.
   - Secretaria corrige cadastro/contato com motivo e `ApplicationEvent`
     (campos alterados + motivo, sem valores de PII).
   - Administrador anonimiza PII por ação na ficha ou
     `manage.py anonymize_subject`, bloqueado com fluxo ativo, taxa em aberto,
     pagamento em revisão ou devolução pendente. Protocolo, taxas, pagamentos e
     trilha financeira são preservados.

## Consequências

- Listagens e relatórios escalam sem carregar todo o acervo e sem N+1.
- Exportações são rastreáveis e resistentes a injeção de fórmulas.
- PII fica protegida em tela, com dados integrais apenas em exportações
  autorizadas e auditadas.
- A anonimização atende ao direito do titular sem violar a retenção contábil.
- Consultas de todos os semestres passam por confirmação explícita.

## Alternativas descartadas

- Paginação apenas no cliente: mantém carga e memória do servidor.
- Fallback TSV silencioso: mascara falha de dependência e quebra expectativa de
  formato.
- Exportar PII integral em tela: exposição desnecessária em sessões
  administrativas.
- Anonimizar com `DELETE` físico: destrói trilha contábil e viola `RN-013`.
- Cache sem invalidação por sinal: semestre vigente/lista defasados.
