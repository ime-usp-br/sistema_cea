# Registro de eliminação de PII — diretório `tmp/` (ETP-026)

- **Normativa aplicada:** `DTC-002`, `DOS-013`, `PRV-009`, `RGN-015`.
- **Ciclo / etapa / volta:** Ciclo 01 — `ETP-026` — volta 1.
- **Data e hora da eliminação:** 2026-11-30 04:43:06 -03 (-0300), America/Sao_Paulo.
- **Responsável:** Agente Implementador `ETP-026` (Kilo; modelo `opencode-go/deepseek-v4.1-flash`), sob supervisão do orquestrador do Ciclo 01.
- **Método:** sobrescrita com `shred -u -z -n 3` (três passagens aleatórias, passagem de zeros e remoção) para arquivos graváveis; `rm -f` (*unlink*) somente quando o arquivo pertencia a `root` e a abertura para escrita foi recusada por permissão.
- **Escopo da varredura:** diretório `tmp/` do projeto, com busca de cópias locais em `/home/ayrtondouglas` e `/tmp`.
- **Padrões de PII procurados:** e-mail, CPF/CNPJ (11 dígitos e formato com máscara), telefone, nome de pesquisador/orientador, protocolo de 9 dígitos e campos de payload (`researcher_name`, `contact_email`, `contact_phone`, `tax_id`, `legacy_contact_email`, `legacy_contact_tax_id`, `legacy_path`).
- **Critério de prova:** SHA-256, tamanho em bytes e contagem de linhas antes da eliminação; ausência verificada com `test ! -e` (exit 0) e nova varredura depois. Não se trata apenas da remoção dos três artefatos originais: derivados, scripts de teste com PII, PDFs gerados e cópias locais também foram eliminados.

## 1. Como a varredura foi executada

Antes e depois da eliminação foram executados os comandos abaixo (o `rg` lista os arquivos e a inspeção de conteúdo confirma o tipo de dado):

```bash
rg -l -e "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}" tmp/
rg -l -e "\b[0-9]{11}\b" tmp/
rg -l -e "\b[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}\b" tmp/
rg -l -e "\(?[0-9]{2}\)?\s?9?[0-9]{4}[- ]?[0-9]{4}" tmp/
pdftotext -q <arquivo.pdf> - | rg -o -e "<padrões acima>"
find tmp -type f -printf '%p\t%s\n' | sort
```

Arquivos adicionais encontrados pela varredura além dos três originais: `tmp/resend_pdf_attachments.py`, `tmp/send_all_emails_test.py`, `tmp/legacy_failed.json` e os derivados do processo de importação (`tmp/import_output.txt`, `tmp/full_import_output.txt`, `tmp/import_test_migrate.txt`, `tmp/import_test_output.txt`). PDFs binários (`tmp/939310966.pdf`, `tmp/939310966 (1).pdf`, `tmp/ficha-gerada.pdf`, `tmp/resumo-gerado.pdf`) foram extraídos com `pdftotext` e confirmados com nome, e-mail, telefone, CPF e protocolo reais.

## 2. Arquivos eliminados do projeto (`tmp/`)

| # | Caminho | SHA-256 antes | Bytes antes | Linhas antes | Método | SHA-256 depois | Bytes/linhas depois | Responsável |
|---|---|---|---|---|---|---|---|---|
| 1 | `tmp/legacy_converted.json` | `5131769b07b66f4dcb628a5a09fffbe182a2df24156f9f031343583b69868556` | 370585 | 11121 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 2 | `tmp/cea_20260925_1000.sql` | `e38a59028ba61eb23c371e69a2698362201d60326b5ecf0e8adb9cd41b5b248e` | 2848055 | 669 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 3 | `tmp/ficha-real-teste.pdf` | `3b7fffcd2fd3dcae4851a5eba0f5f95a6e06e785cdef0ddd52685cd3602d2800` | 931282 | 3252 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 4 | `tmp/legacy_failed.json` | `6665818e430fe47d86da80c7f61f45529504fb26c00299cbaee9e4bb3413755e` | 4716 | 117 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 5 | `tmp/import_output.txt` | `5fddad5de906e61ee29697c25ed9bf762323f4422c6b2ea84ea8598428677a05` | 25776 | 562 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 6 | `tmp/full_import_output.txt` | `61d77a5b81f3f8fa9eb0a959d3271daffdb04a908d5172835a82488db6f6799c` | 7805 | 315 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 7 | `tmp/import_test_migrate.txt` | `32d590065f1e8b12ad368290809c85172f3fb84aedc0519a75ddae1783cfd5d0` | 2786 | 51 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 8 | `tmp/import_test_output.txt` | `8482872c0e655569ec0adef3e21cb5a29d8a1b8542b36e7fafd58f0376fb008d` | 26054 | 567 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 9 | `tmp/resend_pdf_attachments.py` | `d4b622882ae67508e1f230530155cf5969605436391d1e9b8e36673854fb5e48` | 2640 | 85 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 10 | `tmp/send_all_emails_test.py` | `c2daf3953e13d59ef9cb50b9d47fe1e39df4ff99d8d59c54cc0ec67863746d7e` | 5514 | 161 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 11 | `tmp/email_alinhamentos_cea.md` | `3ecd16b9467b3295e0eb24877c7a75a332dc03fbbca3d90d14327fa02457078e` | 2738 | 45 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 12 | `tmp/939310966.pdf` | `7b2ca70c0cbf017eb970d57e28d65c33aa785621893b015bfccc8a3db4cc0992` | 161275 | 727 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 13 | `tmp/939310966 (1).pdf` | `38deb72da3573638e7b32e3044f75c5f7e572245b9da25e952c6f1d7ca858bb2` | 150278 | 668 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 14 | `tmp/ficha-gerada.pdf` | `7ffe68580b77a1ef44d4fd73619b51ece71203b2f5b780e2f653f16bf59d25f0` | 929234 | 3255 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 15 | `tmp/resumo-gerado.pdf` | `090f679d0f0203ec78d0a06bcfb18b3e299231177fd70ac23eb20f90df3f2f7d` | 927571 | 3238 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |

Observação: `tmp/import_test_migrate.txt` não contém PII detectável por expressão regular (é um log de migrações), mas é derivado direto do fluxo de importação de teste e foi eliminado conforme o alvo explícito da `ETP-026`. `tmp/email_alinhamentos_cea.md` contém nomes pessoais no corpo do e-mail, razão pela qual foi confirmado e eliminado.

## 3. Cópias e backups locais eliminados

Busca por nome e por SHA-256 em `/home/ayrtondouglas` e `/tmp`, com poda de `.git`, `node_modules`, `.cache`, `site-packages`, `venv` e `.venv`.

| # | Caminho | SHA-256 antes | Bytes antes | Linhas antes | Método | SHA-256 depois | Bytes/linhas depois | Responsável |
|---|---|---|---|---|---|---|---|---|
| 16 | `/home/ayrtondouglas/cea_20260925_1000.sql` | `e38a59028ba61eb23c371e69a2698362201d60326b5ecf0e8adb9cd41b5b248e` | 2848055 | 669 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 17 | `/home/ayrtondouglas/ime/dev/inscricoes-cea/tmp/cea_20260925_1000.sql` | `e38a59028ba61eb23c371e69a2698362201d60326b5ecf0e8adb9cd41b5b248e` | 2848055 | 669 | `rm -f` (*unlink*; `shred` recusado: arquivo de `root` sem permissão de escrita) | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 18 | `/home/ayrtondouglas/Downloads/old1/939310966.pdf` | `7b2ca70c0cbf017eb970d57e28d65c33aa785621893b015bfccc8a3db4cc0992` | 161275 | 727 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 19 | `/home/ayrtondouglas/Downloads/old1/939310966 (1).pdf` | `38deb72da3573638e7b32e3044f75c5f7e572245b9da25e952c6f1d7ca858bb2` | 150278 | 668 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 20 | `/home/ayrtondouglas/Downloads/old1/ficha-939310966.pdf` | `cbce02d8adcebcf5dd3ef7da17103b921adb7ce8f7f5ef64dc8f6ff8c2e4d875` | 929211 | 3254 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 21 | `/home/ayrtondouglas/Downloads/old1/ficha-939310966 (1).pdf` | `85aca01dadbc299f0433b90ce627f2259babc7428f14c42fcd728bac556c74d8` | 929224 | 3249 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 22 | `/home/ayrtondouglas/Downloads/old1/resumo-939310966.pdf` | `0d91c0c2e842d7f97b2deaeca3e13bf12450aaa93e3f443211e190eaf7832cd6` | 927572 | 3238 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |
| 23 | `/home/ayrtondouglas/Downloads/old1/resumo-939310966 (1).pdf` | `090f679d0f0203ec78d0a06bcfb18b3e299231177fd70ac23eb20f90df3f2f7d` | 927571 | 3238 | `shred -u -z -n 3` | `—` (inexistente) | 0 / 0 | Agente Implementador ETP-026 |

As cópias 16, 18 e 19 são byte-idênticas aos artefatos 2, 12 e 13. As cópias 20–23 reproduzem a mesma ficha/resumo com PII de candidato. A cópia 17 é byte-idêntica ao artefato 2; por ser de propriedade de `root`, não pôde ser sobrescrita sem privilégio e foi removida por *unlink*.

## 4. Arquivos avaliados e mantidos (sem PII de candidato)

- `tmp/boleto.wsdl`, `tmp/boleto.xsd`, `tmp/Especificação-WS-Boleto (2).pdf`, `tmp/WSPix-USP.pdf` e `tmp/extracted/boleto_spec.txt` / `tmp/extracted/pix_spec.txt`: especificações técnicas públicas. `tmp/extracted/boleto_spec.txt` casa com o padrão de e-mail e de 11 dígitos apenas por conter contatos profissionais dos autores da especificação e valores de exemplo do payload, não dados de candidatos. Mantidos por estarem no fora de escopo explícito (WSDL/XSD/PDF de especificação).
- `tmp/analyze_dump.py` e `tmp/convert_legacy_dump.py`: utilitários de conversão que citam apenas nomes de colunas (`contact_email`, `tax_id`, etc.), sem valores pessoais.
- `tmp/restored.diff`: diff de documentação de testes, sem PII.
- `tmp/waiver_quarantine.json`: estado operacional de quarentena, sem PII.
- `tmp/IME 2026 - assinatura horizontal completa (1).png`, `tmp/logo_4.png` e `tmp/logo_6.png`: imagens institucionais.

## 5. Prova de ausência e estado do Git

- `test ! -e <caminho>` retornou exit code 0 para todos os caminhos das seções 2 e 3.
- A varredura posterior em `tmp/` não encontrou os caminhos eliminados; o único casamento remanescente é `tmp/extracted/boleto_spec.txt`, triado na seção 4 como material público de especificação.
- `git status --porcelain --ignored tmp/` retorna apenas `!! tmp/` (diretório ignorado); `git ls-files tmp/` é vazio. Nenhum dos caminhos aparece no histórico Git (`git log --all -- <caminho>` vazio para todos os alvos).
- `tmp/` permanece no `.gitignore` apenas como higiene de repositório; a eliminação é comprovada por este registro e pelo teste `TST-PRV-001` em `apps/base/test_TST_OPS_config.py`.

## 6. Limitações e risco residual

- A sobrescrita (`shred`) cobre os arquivos graváveis. A cópia 17 era de propriedade de `root` e foi eliminada por *unlink* (o diretório era gravável), sem garantia de sobrescrita física do inode.
- Cópias em backups externos, snapshots de nuvem ou mídias removíveis não são acessíveis a este processo; devem ser tratadas pelo responsável de infraestrutura.
- Outros arquivos pessoais fora do projeto que não são cópias dos artefatos desta etapa (por exemplo, PDFs de outros protocolos em `~/Downloads/old1`) não foram removidos por estarem fora do escopo explícito da `ETP-026`; ficam sinalizados para tratamento pelo responsável de dados.
