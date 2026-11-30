# DPIA — Avaliação de Impacto à Proteção de Dados Pessoais

**Sistema:** Inscrições CEA — IME/USP
**Controlador:** Centro de Estatística Aplicada (CEA)
**Base normativa:** `RGN-013`, `RRS-004`, `RGN-015`
**Data:** 2026-11-30 (Ciclo 01)
**Status:** Avaliação interna registrada; sujeita a avaliação externa.

## 1. Escopo e necessidade

A DPIA cobre o tratamento de dados pessoais na inscrição, auditoria de datasets
de pesquisa, uso didático/científico e envio de datasets a hosts externos
aprovados. O tratamento é necessário para:

- selecionar projetos e consultas do CEA;
- auditar a adequação e a desidentificação dos dados de pesquisa;
- cumprir obrigações contábeis e de prestação de contas;
- permitir o uso didático e científico autorizado, com base legal distinta do
  consentimento (LGPD art. 7º, § 3º).

O envio a host externo é admitido apenas quando há necessidade operacional
comprovada e DPA vigente. A alternativa de manter o dataset apenas no storage
privado do sistema deve ser considerada antes de aprovar um novo host.

## 2. Natureza dos dados

- Dados de identificação e contato de candidatos.
- Dados de vínculo institucional e informações do projeto.
- Datasets de pesquisa desidentificados, com risco residual de reidentificação.
- Dados financeiros necessários à cobrança e à devolução.
- Trilhas de auditoria, leitura e exportação.

Categorias especiais e dados de crianças/adolescentes não são finalidade do
sistema; se um dataset as contiver, a submissão deve ser recusada na triagem.

## 3. Fluxo de envio a host externo

1. O candidato informa uma URL HTTPS no canal `external_link`.
2. `validate_external_url` exige HTTPS, host/porta exatos em
   `DATASET_ALLOWED_HOSTS`, `dpa_reference` não vazio e `dpa_valid_until` futuro.
3. O DNS é resolvido e qualquer IP privado, loopback, reservado, link-local,
   multicast ou não especificado é recusado.
4. Em homolog/prod, o envio exige `DATASET_EGRESS_PROXY`; sem proxy o link é
   recusado.
5. O formulário apresenta o erro no campo `external_url`, sem criar submissão.

A varredura de conteúdo dos datasets permanece **etapa futura** e não integra o
aceite desta avaliação.

## 4. Riscos identificados e mitigação

| Risco | Probabilidade | Impacto | Mitigação | Risco residual |
|---|---|---|---|---|
| Envio a host não aprovado | Média | Alto | Allowlist exata + DPA por host + erro no formulário | Baixo |
| DPA vencido ou ausente | Média | Alto | Validação de `dpa_reference`/`dpa_valid_until` e comando estrito | Baixo |
| SSRF/DNS rebinding para rede interna | Média | Alto | Resolução DNS e recusa de IPs não públicos | Baixo |
| Egress direto sem controle | Média | Médio | Exigência de `DATASET_EGRESS_PROXY` em homolog/prod | Baixo |
| Reidentificação de dataset desidentificado | Média | Alto | Declaração de desidentificação, auditoria docente e minimização | Médio (`RRS-004`) |
| Exposição de PII a docentes | Média | Alto | Leitura registrada, monitoramento e aceitação `RRS-001` | Médio (`RRS-001`) |
| Retenção de PII além do prazo | Baixa | Alto | Pseudonimização por prazo e custódia de chave (`RGN-015`) | Baixo |

O risco residual de dados de pesquisa em hosts externos aprovados é formalmente
aceito em `RRS-004`, com avaliação externa prevista.

## 5. Inventário e transparência

- Inventário de subprocessadores e hosts: `docs/privacidade/ROPA.md` e
  `docs/privacidade/allowlist_dpa.csv`.
- Registro de tratamento: `docs/privacidade/ROPA.md`.
- Aviso de Privacidade: `templates/base/privacy.html`.
- Comando de verificação: `python manage.py check_dataset_allowlist --strict`.

## 6. Conclusão

O tratamento é necessário e proporcional às finalidades institucionais. As
medidas de allowlist, DPA por host, validação de DNS/egress e inventário reduzem
o risco a níveis aceitáveis, mantendo a varredura de conteúdo como etapa futura.
A DPIA deve ser revista a cada novo host, subprocessador ou alteração de base
legal, e submetida à avaliação externa conforme `RRS-004`.
