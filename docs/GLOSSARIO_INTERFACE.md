# Glossário de Interface — Ações Destrutivas

**Vigência:** Ciclo 01 (`RGN-014`, `CTN-017`)
**Idioma da interface:** pt-BR único.

Toda ação destrutiva ou irreversível usa **um único rótulo canônico** em todas as
telas, botões, títulos de confirmação e mensagens. É vedado criar sinônimos,
abreviações ou variantes regionais para a mesma ação.

## Rótulos canônicos

| Ação | Rótulo único | Significado | Variantes proibidas |
|---|---|---|---|
| Cancelamento pelo candidato | **Cancelar inscrição** | O candidato encerra a própria inscrição ainda em `awaiting_payment`, sem pagamento confirmado. | Cancelar, Excluir, Desistir |
| Cancelamento formal pela Secretaria | **Cancelar formalmente** | A Secretaria encerra a inscrição em `canceled`, preservando o histórico. | Cancelar, Excluir, Deletar |
| Exclusão lógica (Lixeira) | **Enviar para a Lixeira** | Marca a inscrição com `soft_deleted_at`, sem apagar o registro. | Excluir, Apagar, Remover, Deletar, Enviar para Lixeira |
| Restauração da Lixeira | **Restaurar** | Remove a marca de exclusão lógica e devolve a inscrição ao fluxo. | Recuperar, Desfazer, Reativar |
| Execução de reembolso | **Executar reembolso integral** | Executa a devolução integral, em parcela única, com comprovante. | Executar, Reembolsar, Devolver, Executar reembolso |

## Regras de aplicação

1. O rótulo visível do botão e o `aria-label` devem usar exatamente o rótulo
   canônico. O `aria-label` pode acrescentar o protocolo para desambiguar
   (`Enviar inscrição 123456789 para a Lixeira`), mas não pode trocar o verbo.
2. A confirmação (`onclick="return confirm(...)"` ou modal equivalente) repete o
   rótulo canônico e informa o protocolo e o efeito da ação.
3. Nenhuma tela pode oferecer a mesma ação com dois nomes diferentes.
4. Novos fluxos destrutivos só entram após inclusão neste glossário e em
   `docs/ACESSIBILIDADE.md`.

## Verificação automatizada

O teste `CTN-017` (`apps/base/test_ctn_glossary.py`) varre os templates de ações
destrutivas, exige os rótulos canônicos e falha ao encontrar variantes
proibidas. A execução padrão é:

```bash
docker compose exec web python -m pytest apps/base/test_ctn_glossary.py -q
```
