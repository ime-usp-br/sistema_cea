# ADR-010 — Padrão pt-BR, WCAG 2.1/2.2 AA e páginas de erro próprias

**Status:** Aceito
**Etapa:** P2-1
**Data:** 2026-11-29
**Decisão normativa associada:** `RN-041`, `DEC-043`, `DEC-044`, `DEC-TEC-006`
**Rastreabilidade:** `CT-RN-036`, `TS-NFR-001`, `TS-NFR-002`, `TS-VAL-*`, `UX-001..032`, `DIV-UI-001..026`

## Contexto

A ficha de inscrição e o backoffice do CEA são usados por candidatos externos,
docentes e Secretaria em ambientes variados (desktop, celular, leitor de tela e
navegação apenas por teclado). A auditoria normativa apontou resíduos em inglês,
dependência de fontes externas (Google Fonts), contraste insuficiente em modo
claro/escuro, validações JS divergentes do backend e respostas de erro técnicas
(JSON bruto em `/auth/login/`, páginas padrão do Django). Também havia risco de
a UI exibir texto de exceção (`str(exc)`) ao usuário.

## Decisão

1. **Acessibilidade como requisito de aceite (WCAG 2.1/2.2 AA):**
   * o `.skip-link` é o primeiro elemento focável do `<body>` e aponta para
     `#content-main`, que mantém contorno de foco visível;
   * mensagens flash usam `role="status"` + `aria-live="polite"`;
   * formulários marcam `aria-invalid` e `aria-describedby` também no retorno do
     servidor, com foco no sumário de erros;
   * erros de ficha usam `<fieldset>/<legend>` no catálogo agrupado, `<label>`
     no campo “Outro”, alvos de checkbox ≥ 24×24 px e ações de tabela com
     `aria-label` contendo o protocolo;
   * menus dropdown operam por `Enter`, `Espaço` e `Esc`;
   * a confirmação de “Copiar Pix” é anunciada em região `aria-live`.

2. **Contraste e tipografia sem dependência externa:**
   * a fonte Figtree é self-hosted em `apps/base/static/base/fonts/`
     (SIL Open Font License, arquivo `OFL.txt` versionado);
   * tokens de cor separam a cor institucional de faixa (`--usp-blue-pri`) da cor
     de links/foco (`--link-color`, `--focus-ring`) e de ação primária
     (`--brand-strong`), garantindo texto ≥ 4,5:1 e bordas ≥ 3:1 nos modos claro
     e escuro;
   * o build, os testes e o E2E não dependem de `fonts.googleapis.com`.

3. **Coerência UI × backend:**
   * `application_form.js` espelha as regras de `ApplicationForm.clean()`:
     nomes Unicode (`\p{L}`/`\p{M}`), `institution_name` obrigatório, CPF
     obrigatório para candidato externo (salvo checkbox de estrangeiro),
     agência ≤ 10 e conta ≤ 20 dígitos, extensões e limite total de 8 MB de
     anexos, e tamanho formatado com vírgula decimal;
   * o painel do candidato não é exibido para Secretaria/Docente/Admin e ações
     só aparecem quando permitidas pelo estado atual;
   * exceções inesperadas são registradas nos logs e a UI recebe mensagem
     amigável em pt-BR (helper `base.errors.user_facing_error`); `str(exc)` não
     é renderizado.

4. **Páginas de erro e conteúdo negociado:**
   * `templates/403.html`, `404.html`, `429.html` e `500.html` são HTML próprio
     em pt-BR, herdando o layout institucional;
   * o rate limit devolve HTML para navegador (ex.: `/auth/login/`) e JSON
     somente para o webhook M2M (`/webhooks/pix/`);
   * datas usam `d/m/Y` ou `d/m/Y H:i`; o rodapé informa explicitamente o fuso
     `America/Sao_Paulo` (horário de Brasília); moedas usam `R$ X,XX`.

## Consequências

**Positivas**

- Conformidade verificável por testes unitários e E2E, com rastreabilidade em
  `TS-NFR-001`, `TS-NFR-002` e `TS-VAL-*`.
- Funcionamento offline no build/E2E e menor exposição de dados a terceiros
  (sem chamadas a fontes externas).
- Respostas de erro previsíveis para navegador e para integrações M2M.

**Negativas e mitigações**

- Os arquivos de fonte adicionam ~30 KB ao repositório/imagem; mitigado pelo
  subset `latin`/`latin-ext` e cache do WhiteNoise.
- Bordas mais escuras e checkboxes maiores alteram levemente o visual; são
  necessários para atender aos critérios 1.4.11 e 2.5.8.
- A validação JS precisa ser mantida em paridade com o backend; os cenários
  `TS-VAL-*` e o E2E de ficha atuam como guarda de regressão.
