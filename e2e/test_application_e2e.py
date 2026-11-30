"""Testes E2E de navegador para o formulário de inscrição (Playwright + pytest).

Cenários:
  E2E_001 - Submissão válida de Projeto -> redireciona para o detalhe.
  E2E_002 - Submissão válida de Consulta -> detalhe com status "Aguardando pagamento".
  E2E_003 - Submissão de Projeto vazio -> resumo de erro aparece e impede envio.
  E2E_004 - Projeto com "Dados coletados = Não" -> mensagem de bloqueio é exibida.
  E2E_005 - Catálogo "Outro" -> campo complementar aparece e torna-se obrigatório.
  E2E_006 - Iniciação Científica/Mestrado -> orientador e declaração exigidos.
"""

from __future__ import annotations

import re

import pytest
from helpers import (
    BASE_URL,
    fill_required_basic_fields,
    fill_valid_consultation,
    fill_valid_project,
    select_catalog_option,
    set_application_term,
)
from playwright.sync_api import Page, expect

DETAIL_PATH_RE = re.compile(r"/inscricoes/\d{9}/$")


def _go_to_new_application(page: Page) -> None:
    page.goto(f"{BASE_URL}/inscricoes/nova/")
    expect(page.locator("#form-inscricao")).to_be_visible()


def _track_current_application(page: Page, track_protocol) -> None:
    match = re.search(r"/inscricoes/(\d{9})/", page.url)
    assert match is not None, f"Protocolo não encontrado na URL {page.url}"
    track_protocol(match.group(1))


# ---------------------------------------------------------------------------
# E2E_001 / E2E_002 — Submissões válidas
# ---------------------------------------------------------------------------


# Cobre: TS-APP-002, TS-VAL-008
@pytest.mark.p0
def test_E2E_001_submissao_valida_de_projeto_redireciona_ao_detalhe(
    login, page: Page, track_protocol, e2e_term
) -> None:
    login()
    _go_to_new_application(page)
    set_application_term(page, e2e_term["id"])

    fill_valid_project(page)
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("main button[type='submit']")

    expect(page).to_have_url(re.compile(r".*" + DETAIL_PATH_RE.pattern))
    _track_current_application(page, track_protocol)
    protocol = page.url.rstrip("/").split("/")[-1]
    expect(page.locator("h1.page-title")).to_contain_text("Inscrição")
    expect(page.locator("body")).to_contain_text("Inscrição enviada com sucesso")
    expect(page.locator("body")).to_contain_text(protocol)
    expect(page.locator("body")).to_contain_text("Aguardando pagamento")


# Cobre: TS-APP-003, TS-APP-015
@pytest.mark.p0
def test_E2E_002_submissao_valida_de_consulta_aguarda_pagamento(
    login, page: Page, track_protocol, e2e_term
) -> None:
    login()
    _go_to_new_application(page)
    set_application_term(page, e2e_term["id"])

    fill_valid_consultation(page)
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("main button[type='submit']")

    expect(page).to_have_url(re.compile(r".*" + DETAIL_PATH_RE.pattern))
    _track_current_application(page, track_protocol)
    expect(page.locator("h1.page-title")).to_contain_text("Inscrição")
    expect(page.locator("body")).to_contain_text("Aguardando pagamento")


# ---------------------------------------------------------------------------
# E2E_003 / E2E_004 — Validações interativas (frontend)
# ---------------------------------------------------------------------------


# Cobre: TS-APP-005
def test_E2E_003_projeto_vazio_mostra_resumo_de_erro_e_nao_envia(
    login, page: Page
) -> None:
    login()
    _go_to_new_application(page)

    page.click("main button[type='submit']")

    summary = page.locator("#form-error-summary")
    expect(summary).to_be_visible()
    expect(summary).to_contain_text("campos para corrigir")
    expect(page.locator(".js-error").first).to_be_visible()
    # O formulário não deve ter navegado (envio bloqueado pela validação) e o
    # botão deve continuar habilitado (não pode ficar preso em "Enviando…").
    expect(page).to_have_url(re.compile(r".*inscricoes/nova/"))
    submit = page.locator("#form-inscricao button[type='submit']")
    expect(submit).to_be_enabled()
    expect(submit).to_contain_text("Enviar inscrição")


# Cobre: TS-APP-012
def test_E2E_004_projeto_com_dados_nao_coletados_exibe_bloqueio(
    login, page: Page
) -> None:
    login()
    _go_to_new_application(page)

    page.check('input[name="modality"][value="project"]')
    page.check('input[name="data_already_collected"][value="false"]')

    expect(page.locator("body")).to_contain_text(
        "Para solicitar assessoria em Projeto é necessário já ter coletado os dados."
    )


# ---------------------------------------------------------------------------
# E2E_005 / E2E_006 — Regras condicionais do catálogo
# ---------------------------------------------------------------------------


# Cobre: TS-APP-007
def test_E2E_005_catalogo_outro_exibe_campo_complementar_e_exige_preenchimento(
    login, page: Page
) -> None:
    login()
    _go_to_new_application(page)
    page.check('input[name="modality"][value="consultation"]')
    fill_required_basic_fields(page)

    select_catalog_option(page, "other", category="institutional_tie")

    other_field = page.locator("#id_catalog_other_text_institutional_tie")
    expect(other_field).to_be_visible()

    # Sem preencher o texto complementar, o envio deve ser bloqueado com erro.
    page.click("main button[type='submit']")
    expect(page.locator("body")).to_contain_text("Informe o texto complementar")


# Cobre: TS-APP-014
def test_E2E_006_iniciacao_cientifica_exige_orientador_e_declaracao(
    login, page: Page
) -> None:
    login()
    _go_to_new_application(page)

    select_catalog_option(page, "undergraduate_research")

    expect(page.locator("body")).to_contain_text("Informe o nome do orientador.")
    expect(page.locator("body")).to_contain_text(
        "A declaração de presença do orientador é obrigatória."
    )


# Cobre: TS-APP-014
def test_E2E_006b_mestrado_exige_orientador_e_declaracao(
    login, page: Page
) -> None:
    login()
    _go_to_new_application(page)

    select_catalog_option(page, "master")

    expect(page.locator("body")).to_contain_text("Informe o nome do orientador.")
    expect(page.locator("body")).to_contain_text(
        "A declaração de presença do orientador é obrigatória."
    )
