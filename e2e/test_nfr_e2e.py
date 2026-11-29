"""Smoke tests de acessibilidade e responsividade (TS-NFR-001/002)."""

from __future__ import annotations

import re

from helpers import BASE_URL
from playwright.sync_api import Page, expect


# Cobre: TS-NFR-001
def test_E2E_NFR_001_login_tem_landmarks_rotulos_e_foco(page: Page, login) -> None:
    page.goto(f"{BASE_URL}/auth/login/")
    expect(page.locator("html")).to_have_attribute("lang", re.compile(r"pt"))
    expect(page.locator("main")).to_be_visible()
    expect(page.locator("h1")).to_be_visible()
    assert page.locator("form label").count() >= 2

    # O skip link é o primeiro elemento focável do documento.
    page.keyboard.press("Tab")
    active = page.evaluate(
        "({tag: document.activeElement && document.activeElement.tagName,"
        " cls: document.activeElement && document.activeElement.className})"
    )
    assert active["tag"] == "A"
    assert "skip-link" in active["cls"]

    login()
    page.goto(f"{BASE_URL}/inscricoes/nova/")
    expect(page.locator("main")).to_be_visible()
    expect(page.locator("h1").first).to_be_visible()
    assert page.locator("form label").count() >= 5
    # O catálogo agrupado usa fieldset/legend (não span decorativo).
    assert page.locator(".catalog-group legend").count() >= 1


# Cobre: TS-NFR-001
def test_E2E_NFR_001_dropdown_operavel_por_teclado(page: Page, login_as) -> None:
    login_as("secretariat")
    page.goto(f"{BASE_URL}/painel/")
    toggle = page.locator(".nav-dropdown-toggle").first
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    active = page.evaluate(
        "document.activeElement && document.activeElement.tagName"
    )
    assert active in {"A", "BUTTON"}
    page.keyboard.press("Escape")
    expect(toggle).to_have_attribute("aria-expanded", "false")


# Cobre: TS-NFR-002
def test_E2E_NFR_002_login_utilizavel_em_viewport_movel(page: Page, login) -> None:
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{BASE_URL}/auth/login/")
    expect(page.locator("form")).to_be_visible()
    metrics = page.evaluate(
        "({scroll: document.documentElement.scrollWidth, width: window.innerWidth})"
    )
    assert metrics["scroll"] <= metrics["width"] + 1

    login()
    page.goto(f"{BASE_URL}/painel/")
    expect(page.locator("main")).to_be_visible()
    metrics = page.evaluate(
        "({scroll: document.documentElement.scrollWidth, width: window.innerWidth})"
    )
    assert metrics["scroll"] <= metrics["width"] + 1

    page.goto(f"{BASE_URL}/inscricoes/nova/")
    expect(page.locator("#form-inscricao")).to_be_visible()
    metrics = page.evaluate(
        "({scroll: document.documentElement.scrollWidth, width: window.innerWidth})"
    )
    assert metrics["scroll"] <= metrics["width"] + 1
