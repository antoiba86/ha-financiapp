"""Use the app as a person does, on a phone and on a desktop."""

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from extracts import bbva_xlsx, trade_republic_csv

START = "/api/hassio_ingress/token/"
NAV = ("Inicio", "Movimientos", "Importar", "Más")
MIN_TOUCH = 44
SCREENSHOTS = Path(__file__).resolve().parent.parent / "test-results" / "pages"


@pytest.fixture(params=[(320, 640), (390, 844), (1280, 800)], ids=["small", "phone", "desktop"])
def app(request, page: Page):
    """The start page. The test fails if any request or script fails."""
    width, height = request.param
    page.set_viewport_size({"width": width, "height": height})
    problems = []
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on(
        "response", lambda r: problems.append(f"{r.status} {r.url}") if r.status >= 400 else None
    )
    page.goto(START)
    yield page
    assert problems == []


def check_layout(page: Page) -> None:
    """Check the page and keep a picture of it, so that a person can look at it too."""
    width = page.evaluate("window.innerWidth")
    name = re.sub(r"\W+", "-", page.get_by_role("heading", level=1).inner_text().lower())
    page.screenshot(path=SCREENSHOTS / f"{name}-{width}.png", full_page=True)
    sideways = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert sideways == 0, f"{page.url} scrolls sideways by {sideways} px"
    small = page.evaluate(
        """min => [...document.querySelectorAll('a, button, input, select, summary')]
          .filter(e => e.checkVisibility())
          .map(e => [e.innerText || e.name, Math.round(e.getBoundingClientRect().height)])
          .filter(([, height]) => height < min)""",
        MIN_TOUCH,
    )
    assert small == [], f"{page.url} has targets below {MIN_TOUCH} px"


def open_diagnostics(page: Page) -> None:
    page.get_by_role("link", name="Más").click()
    page.get_by_role("link", name="Diagnóstico").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Diagnóstico")


def test_every_page_opens_and_fits(app: Page):
    for link in NAV:
        app.get_by_role("navigation").get_by_role("link", name=link).click()
        expect(app.get_by_role("heading", level=1)).to_have_text(link)
        expect(app.locator("nav [aria-current=page]")).to_have_text(link)
        check_layout(app)
    for link in ("Cuentas", "Diagnóstico"):
        app.get_by_role("navigation").get_by_role("link", name="Más").click()
        app.get_by_role("link", name=link).click()
        expect(app.get_by_role("heading", level=1)).to_have_text(link)
        check_layout(app)


def test_add_and_delete_an_account(app: Page):
    name = "Cuenta inventada"
    app.get_by_role("link", name="Más").click()
    app.get_by_role("link", name="Cuentas").click()
    app.get_by_label("Nombre").fill(name)
    app.get_by_label("Banco").fill("Banco falso")
    app.get_by_role("button", name="Añadir cuenta").click()
    account = app.get_by_role("listitem").filter(has_text=name)
    expect(account).to_have_count(1)
    check_layout(app)
    account.locator("summary").click()
    check_layout(app)
    account.get_by_role("button", name="Sí, eliminar").click()
    expect(account).to_have_count(0)


@pytest.mark.parametrize(
    ("filename", "data", "kind", "errors"),
    [("bbva.xlsx", bbva_xlsx, "XLSX", "0"), ("tr.csv", trade_republic_csv, "CSV", "1")],
)
def test_read_a_bank_file(app: Page, filename, data, kind, errors):
    open_diagnostics(app)
    app.get_by_label("Archivo").set_input_files(
        {"name": filename, "mimeType": "application/octet-stream", "buffer": data()}
    )
    app.get_by_role("button", name="Subir").click()
    expect(app.get_by_role("status")).to_contain_text(filename)
    for term, value in (("Formato", kind), ("Movimientos", "3"), ("Filas con error", errors)):
        row = app.locator("dt", has_text=term).locator("xpath=following-sibling::dd[1]")
        expect(row).to_have_text(value)
    check_layout(app)


def test_download(app: Page):
    open_diagnostics(app)
    with app.expect_download() as download:
        app.get_by_role("link", name="Descargar prueba.csv").click()
    assert download.value.suggested_filename == "prueba.csv"
    assert "Prueba de descarga;-1,23" in download.value.path().read_text(encoding="utf-8-sig")
