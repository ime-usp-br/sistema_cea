# Acessibilidade, Idioma e Terminologia

**Vigência:** Ciclo 01 (`RGN-014`, `CTN-017`, `DOS-028`)
**Nível de conformidade exigido:** **WCAG 2.1/2.2 AA**
**Idioma da interface:** **pt-BR único**

## 1. Compromisso normativo

Toda tela, formulário, tabela, mensagem e documento gerado pelo sistema deve
atender ao nível **WCAG 2.1/2.2 AA**. É vedado publicar fluxo abaixo de AA. O
produto é **pt-BR único documentado**; não há multilíngue e nenhuma tradução pode
ser introduzida sem deliberação formal.

## 2. Idioma e semântica

- O elemento raiz declara `<html lang="pt-br">` em `templates/base/base.html` e
  nos templates de PDF (`templates/documents/*.pdf.html`).
- Datas e horários são exibidos no horário de Brasília
  (`America/Sao_Paulo`), com formato `dd/mm/aaaa`.
- Campos de data nativos usam `DateInput(type="date", format="%Y-%m-%d")`
  (`DTC-005`), de modo que a edição em pt-BR não perde a data existente.
- Mensagens ao usuário não expõem códigos normativos (`RN-*`, `RGN-*`, `DTC-*`,
  `CTN-*`) nem `str(exc)` de erro de domínio.

## 3. Estrutura e navegação

- Um único `<h1>` por página, com hierarquia de títulos sem saltos.
- Skip link como primeiro elemento focável do `<body>`, apontando para
  `#content-main`.
- Regiões de status usam `role="status"` e `aria-live="polite"`; alertas usam
  `role="alert"`.
- Foco visível em todos os elementos interativos (`#content-main:focus` e
  estados `:focus-visible`).

## 4. Formulários

- Erros associados ao campo via `aria-invalid="true"` e
  `aria-describedby="<id>_error"` (`DTC-003`).
- Resumo de erros com foco (`id="form-error-summary"`, `tabindex="-1"`).
- Grupos de opções usam `<fieldset>` e `<legend>`; nenhum `<label for="">`
  vazio.
- Campos adequados declaram `autocomplete`; filtros de listagem têm nome
  acessível.

## 5. Tabelas e rolagem

- Toda tabela tem `<caption>` e cabeçalhos `<th scope="col">` (`DTC-004`).
- Contêineres `.table-responsive` são focáveis (`tabindex="0"`), com
  `role="region"` e `aria-label` descritivo.

## 6. Contraste e alvos de toque

- Contraste mínimo de 4,5:1 para texto normal e 3:1 para texto grande e
  componentes de interface.
- Alvos de toque com no mínimo 24×24 px (`min-width: 24px`).

## 7. Terminologia de ações destrutivas

Os rótulos de ações destrutivas seguem exclusivamente o
[`docs/GLOSSARIO_INTERFACE.md`](GLOSSARIO_INTERFACE.md):

- **Cancelar inscrição**
- **Cancelar formalmente**
- **Enviar para a Lixeira**
- **Restaurar**
- **Executar reembolso integral**

É vedado usar variantes como “Excluir”, “Apagar”, “Remover”, “Deletar”,
“Executar” isolado ou “Enviar para Lixeira”.

## 8. Verificação

- `apps/base/test_ui_wcag.py` cobre skip link, foco, fontes locais e páginas de
  erro.
- `apps/base/test_ctn_accessibility_forms.py` cobre associação de erros
  (`CTN-023`).
- `apps/base/test_ctn_accessibility_tables.py` cobre `caption`, `scope` e
  rolagem focável (`CTN-024`).
- `apps/base/test_ctn_glossary.py` cobre o glossário único, o idioma pt-BR e a
  declaração de nível AA (`CTN-017`).

Comando padrão:

```bash
docker compose exec web python -m pytest apps/base/test_ctn_glossary.py -q
```
