# ADR-003 — Autenticação USP, Admin blindado e sigilo do Docente

- **Status:** Aceito
- **Data:** 2026-11-28
- **Etapa:** P0-2
- **Rastreabilidade:** `RN-001`–`RN-005`, `DEC-014`, `DEC-027`–`DEC-032`,
  `DEC-053`, `AUD-SPEC-059`, `SEC F-001..025`

## Contexto

A auditoria identificou riscos P0/P1: IDOR em downloads financeiros, logout e
reembolso por `GET`, login local de contas privilegiadas, `Secretaria` com
`is_staff` e permissões de admin, admin editando estado/valores e excluindo
registros, e ausência de guarda de conflito de interesse.

## Decisão

1. **Login local exclusivo de candidatos.** Em `APP_ENV=homolog|prod`, o
   backend local recusa contas com papel diferente de `candidate`, ou com
   `is_staff`/`is_superuser`. A Senha Única é o único caminho para Docente,
   Secretaria e Administrador. O e-mail continua obrigatório e verificado, sem
   bypass para staff.
2. **Admin é ferramenta de inspeção.** Nenhum modelo de negócio, financeiro ou
   de trilha permite exclusão (`has_delete_permission=False`, sem
   `delete_selected`) nem criação (`has_add_permission=False`). Campos de
   estado/valor são somente leitura. A Secretaria não é `is_staff` e não
   pertence ao grupo restrito (migração `users.0007`).
3. **`/admin/login/` em homolog/prod** redireciona para a Senha Única,
   preservando `next` na sessão; o rate limit cobre `/admin/login/`.
4. **Autorização por objeto.** Boleto, QR Code Pix, comprovante e anexos só são
   servidos ao dono da inscrição ou à Secretaria/Administrador. Docente recebe
   a Ficha Completa **sem** CPF, dados bancários, recibo e taxas, e não acessa
   comprovante financeiro.
5. **Ações de escrita exigem `POST` + CSRF.** Logout e aprovação/execução de
   reembolso retornam `405` em `GET` e `403` sem CSRF.
6. **Conflito de interesse centralizado.** `assert_no_conflict_of_interest`
   (`apps/users/permissions.py`) bloqueia decisões sobre a própria inscrição ou
   submissão, sem exceção por `is_superuser`.
7. **Hardening de boot.** Em homolog/prod falham `DEBUG=True`,
   `ALLOWED_HOSTS=*`, `SECRET_KEY` fraca/placeholder, webhook Pix default,
   `MAIL_DRIVER=log/console` (prod), gateways de dev (prod) e
   `ALLOW_PAYMENT_SIMULATION=True` (prod). TLS/HSTS/cookies seguros são
   ativados com `DJANGO_ENV=production`.
8. **Links canônicos.** Com `APP_URL` definida, links absolutos usam essa base
   (anti Host Header Poisoning).
9. **Comandos de DEV bloqueados.** `seed_demo`, `seed_e2e`, `simulate_journey`,
   `inspect_application` e `e2e_cleanup` só rodam em `APP_ENV=dev|test`.

## Consequências

- A Secretaria perde o atalho do Django Admin; a operação passa a ser feita
  nas telas próprias (já existentes para semestres e templates).
- `ADMIN_CODPES` promove administradores no login USP; remover o número da env
  **não** rebaixa automaticamente (`DEC-053`), evitando perda de acesso por
  engano de configuração.
- Testes antigos que codificavam os defeitos foram reescritos (`TS-SEC-008`,
  `TST-BASE-015/016`, `TST-USER-015`, `TST-DOC-009`, `TS-PAY-013`).
