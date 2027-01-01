"""Use the app as a person does, on a phone and on a desktop."""

import re
from base64 import b64encode
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from extracts import BBVA_ROWS, bbva_xlsx, trade_republic_csv

START = "/api/hassio_ingress/token/"
NAV = ("Inicio", "Movimientos", "Importar", "Más")
MIN_TOUCH = 44
SCREENSHOTS = Path(__file__).resolve().parent.parent / "test-results" / "pages"


@pytest.fixture(params=[(320, 640), (390, 844), (1280, 800)], ids=["small", "phone", "desktop"])
def app(request, page: Page):
    """The start page. The test fails if any request or script fails."""
    width, height = request.param
    page.set_viewport_size({"width": width, "height": height})
    page.set_default_timeout(5000)
    problems = []
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on(
        "response", lambda r: problems.append(f"{r.status} {r.url}") if r.status >= 400 else None
    )
    page.goto(START)
    yield page
    assert problems == []


def check_layout(page: Page, name: str = "") -> None:
    """Check the page and keep a picture of it, so that a person can look at it too."""
    width = page.evaluate("window.innerWidth")
    name = name or page.get_by_role("heading", level=1).inner_text().lower()
    name = re.sub(r"\W+", "-", name)
    page.screenshot(path=SCREENSHOTS / f"{name}-{width}.png", full_page=True)
    sideways = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert sideways == 0, f"{page.url} scrolls sideways by {sideways} px"
    small = page.evaluate(
        """min => [...document.querySelectorAll('a, button, input, select, summary')]
          .filter(e => e.checkVisibility())
          // The label of a checkbox and the row of a link are the real targets.
          .map(e => (e.type === 'checkbox' ? e.closest('label') : e.closest('tr')) ?? e)
          .map(e => [e.innerText || e.name, Math.round(e.getBoundingClientRect().height)])
          .filter(([, height]) => height < min)""",
        MIN_TOUCH,
    )
    assert small == [], f"{page.url} has targets below {MIN_TOUCH} px"


def open_diagnostics(page: Page) -> None:
    page.get_by_role("link", name="Más").click()
    page.get_by_role("link", name="Diagnóstico").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Diagnóstico")
    sensors = page.locator("dt", has_text="Sensores").locator("xpath=following-sibling::dd[1]")
    expect(sensors).to_have_text("Apagados")


def test_every_page_opens_and_fits(app: Page):
    for link in NAV:
        app.get_by_role("navigation").get_by_role("link", name=link).click()
        expect(app.get_by_role("heading", level=1)).to_have_text(link)
        expect(app.locator("nav [aria-current=page]")).to_have_text(link)
        check_layout(app)
    more = (
        "Tickets", "Cuentas", "Categorías", "Presupuestos", "Recurrentes", "Reglas", "Traspasos",
        "Ajustes", "Diagnóstico",
    )  # fmt: skip
    for link in more:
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


def go_to(page: Page, *links: str) -> None:
    page.get_by_role("navigation").get_by_role("link", name=links[0]).click()
    for link in links[1:]:
        page.wait_for_load_state()
        page.get_by_role("link", name=link).click()
    # The script of the page loads last. Before it, a change in a filter does nothing.
    page.wait_for_load_state()


def table_rows(page: Page, text: str = "") -> Locator:
    """The transactions in Movimientos."""
    return page.locator("tbody tr", has_text=text)


def expect_heading(page: Page, text: str) -> None:
    expect(page.get_by_role("heading", level=1)).to_have_text(text)


def upload(page: Page, account: str, filename: str, data: bytes) -> None:
    go_to(page, "Importar")
    page.get_by_label("Cuenta").select_option(label=f"{account} (Banco falso)")
    page.get_by_label("Archivo").set_input_files(
        {"name": filename, "mimeType": "application/octet-stream", "buffer": data}
    )
    page.get_by_role("button", name="Revisar").click()


def test_import_and_undo(app: Page):
    account = "Cuenta importada"
    go_to(app, "Más", "Cuentas")
    app.get_by_label("Nombre").fill(account)
    app.get_by_label("Banco").fill("Banco falso")
    app.get_by_role("button", name="Añadir cuenta").click()

    upload(app, account, "bbva.xlsx", bbva_xlsx())
    # The page that says "reading" has the same heading, so wait for the button.
    confirm = app.get_by_role("button", name="Importar 3 movimientos")
    expect(confirm).to_be_visible()
    check_layout(app)
    confirm.click()
    expect_heading(app, "Importación")
    go_to(app, "Movimientos")
    expect(table_rows(app)).to_have_count(3)
    check_layout(app)
    app.get_by_label("Buscar").fill("2,50")
    app.get_by_role("button", name="Buscar").click()
    expect(table_rows(app)).to_have_count(2)
    with app.expect_download() as download:
        app.get_by_role("link", name="Descargar en CSV").click()
    assert download.value.path().read_text(encoding="utf-8-sig").count("-2,50") == 2
    # The filters work together, and each one changes the list at once.
    app.locator("select[name=account]").select_option(label=account)
    expect(app).to_have_url(re.compile(r"q=2%2C50&month=&category=&account=\d+$"))
    app.locator("select[name=category]").select_option(label="Ropa")
    expect(app.get_by_role("heading", name="Ningún movimiento coincide")).to_be_visible()
    expect(app.get_by_text(f"Has elegido: «2,50» · Ropa · {account}.")).to_be_visible()
    check_layout(app, "ningún movimiento")
    app.get_by_role("link", name="Quitar los filtros").click()
    expect(table_rows(app)).to_have_count(3)
    app.locator("select[name=month]").select_option(label="Febrero 2031")
    expect(app).to_have_url(re.compile(r"month=2031-02&category=&account=$"))
    expect(table_rows(app)).to_have_count(3)
    check_layout(app, "movimientos filtrados")
    # Each total is below its name.
    for name in ("Ingresos", "Gastos", "Movimientos"):
        total = app.locator(".sum div", has_text=name)
        label, number = (total.locator(tag).bounding_box() for tag in ("dt", "dd"))
        assert number["y"] >= label["y"] + label["height"] and number["x"] == label["x"]
    # The link covers the whole row. Force clicks what is at that point, as a finger does.
    table_rows(app).first.locator(".amount").click(force=True)
    expect_heading(app, "Movimiento")
    go_to(app, "Inicio")
    expect_heading(app, "Inicio")
    check_layout(app, "inicio con datos")
    expect(app.get_by_role("heading", name="Febrero 2031")).to_be_visible()
    app.get_by_role("link", name="2031", exact=True).click()
    expect(app.get_by_role("heading", name="Año 2031")).to_be_visible()
    app.get_by_role("link", name="Sin categoría 5,00 €").click()
    expect(table_rows(app)).to_have_count(2)
    go_to(app, "Inicio")
    app.locator(".accounts a", has_text=account).click()
    expect(app.get_by_text("Saldo a 04/02/2031")).to_be_visible()
    app.get_by_role("img", name="Saldo de cada día").hover(position={"x": 1, "y": 80})
    expect(app.locator("output")).to_have_text("01/02/2031 · 1.100,21 €")
    check_layout(app, "cuenta con saldo")
    app.get_by_role("link", name="Ver movimientos").click()
    expect(table_rows(app)).to_have_count(3)

    # The same file again: nothing is new.
    upload(app, account, "bbva.xlsx", bbva_xlsx())
    expect(app.get_by_text("No hay movimientos nuevos.")).to_be_visible()
    expect(app.get_by_role("checkbox")).to_have_count(3)
    check_layout(app, "repetidos")
    app.get_by_role("button", name="Cancelar").click()

    # A file that the app does not know: the user assigns the columns.
    unknown = "Cuándo;Qué;Cuánto\n04/02/2031;Compra inventada;-3,50\n".encode()
    upload(app, account, "otro.csv", unknown)
    expect_heading(app, "Columnas")
    app.get_by_text("Más columnas").click()
    check_layout(app)
    app.locator("select[name=booked_on]").select_option(label="A · Cuándo · 04/02/2031")
    app.locator("select[name=description]").select_option(label="B · Qué · Compra inventada")
    app.locator("select[name=amount]").select_option(label="C · Cuánto · -3,50")
    app.locator("select[name=decimal_mark]").select_option(label="Coma: 1.234,56")
    app.get_by_role("button", name="Continuar").click()
    app.get_by_role("button", name="Importar 1 movimiento").click()

    go_to(app, "Importar")
    check_layout(app, "importaciones")
    for _ in range(2):
        app.get_by_role("link", name=account).first.click()
        app.get_by_text("Deshacer esta importación").click()
        check_layout(app)
        app.get_by_role("button", name="Sí, deshacer").click()
        expect_heading(app, "Importar")
    expect(app.get_by_role("link", name=account)).to_have_count(0)
    go_to(app, "Más", "Cuentas")
    item = app.get_by_role("listitem").filter(has_text=account)
    item.locator("summary").click()
    item.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


@pytest.fixture(scope="session")
def long_extract() -> bytes:
    return bbva_xlsx(BBVA_ROWS * 15_000)


def test_a_long_file_shows_its_progress(app: Page, long_extract):
    account = "Cuenta larga"
    go_to(app, "Más", "Cuentas")
    app.get_by_label("Nombre").fill(account)
    app.get_by_label("Banco").fill("Banco falso")
    app.get_by_role("button", name="Añadir cuenta").click()

    upload(app, account, "largo.xlsx", long_extract)
    expect(app.get_by_text(re.compile(r"\d+ % · fila [\d.]+ de 45\.005"))).to_be_visible()
    check_layout(app, "leyendo")
    # The user can leave the page. The list changes without a reload.
    go_to(app, "Importar")
    pending = app.get_by_role("link", name=account)
    expect(pending).to_contain_text("Listo para revisar", timeout=20_000)
    check_layout(app, "pendientes")
    pending.click()
    expect(app.get_by_role("button", name="Importar 45000 movimientos")).to_be_visible()
    app.get_by_role("button", name="Cancelar").click()

    # Cancel stops the reading. The preview of the next file opens alone.
    upload(app, account, "largo.xlsx", long_extract)
    expect(app.get_by_role("progressbar")).to_be_visible()
    app.get_by_role("button", name="Cancelar").click()
    upload(app, account, "bbva.xlsx", bbva_xlsx())
    expect(app.get_by_role("button", name="Importar 3 movimientos")).to_be_visible()
    app.get_by_role("button", name="Cancelar").click()
    go_to(app, "Más", "Cuentas")
    item = app.get_by_role("listitem").filter(has_text=account)
    item.locator("summary").click()
    item.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


def add_account(page: Page, name: str) -> None:
    go_to(page, "Más", "Cuentas")
    page.get_by_label("Nombre").fill(name)
    page.get_by_label("Banco").fill("Banco falso")
    page.get_by_role("button", name="Añadir cuenta").click()


def test_categories_rules_and_transfers(app: Page):
    accounts = {
        "Cuenta A": "04/02/2031;Tienda inventada 12345;-3,50\n"
        "05/02/2031;Tienda inventada 67890;-1,00\n06/02/2031;Envío a ahorro;-50,00\n",
        "Cuenta B": "07/02/2031;Llega de la otra;50,00\n",
    }
    for account, rows in accounts.items():
        add_account(app, account)
        upload(app, account, "a.csv", f"Fecha;Concepto;Importe\n{rows}".encode())
        app.get_by_role("button", name="Importar").click()
        expect_heading(app, "Importación")

    # One change for every transaction of the shop.
    go_to(app, "Movimientos")
    shop = table_rows(app, "Tienda Inventada")
    expect(shop).to_have_count(2)
    check_layout(app, "movimientos con traspaso")
    shop.first.get_by_role("link").click()
    check_layout(app)
    app.locator("select[name=target]").select_option(label="Ocio")
    app.get_by_role("button", name="Guardar", exact=True).click()
    expect(shop.filter(has_text="Ocio")).to_have_count(2)

    app.get_by_role("link", name="1 posible traspaso").click()
    check_layout(app, "posible traspaso")
    app.get_by_role("button", name="Sí, no contarlo").click()
    expect(app.get_by_text("No hay posibles traspasos por revisar.")).to_be_visible()
    go_to(app, "Inicio")
    check_layout(app, "inicio con dos cuentas")
    go_to(app, "Movimientos")
    app.locator("select[name=category]").select_option(label="No cuentan")
    expect(app).to_have_url(re.compile("category=transfer"))
    expect(table_rows(app)).to_have_count(2)
    check_layout(app, "movimientos traspasos")
    app.get_by_role("link", name="Envío a Ahorro").click()
    check_layout(app, "movimiento que no cuenta")
    app.get_by_role("button", name="Contar como gasto").click()
    # The list shows only what does not count.
    expect(table_rows(app)).to_have_count(1)
    go_to(app, "Movimientos")
    app.get_by_role("link", name="Envío a Ahorro").click()
    app.get_by_role("button", name="No contar").click()
    expect(table_rows(app, "No cuenta")).to_have_count(2)

    # Several transactions at once.
    go_to(app, "Movimientos")
    app.get_by_role("link", name="Cambiar varios").click()
    expect_heading(app, "Cambiar varios")
    app.get_by_role("checkbox", name="Tienda Inventada").first.check()
    expect(app.get_by_role("button", name="Cambiar 1")).to_be_visible()
    app.get_by_role("checkbox", name="Marcar todos").check()
    check_layout(app)
    app.get_by_role("checkbox", name="Marcar todos").uncheck()
    for number in range(2):
        app.get_by_role("checkbox", name="Tienda Inventada").nth(number).check()
    app.locator("select[name=target]").select_option(label="Salud")
    app.get_by_role("button", name="Cambiar 2").click()
    expect(app.get_by_role("status")).to_have_text("2 movimientos cambiados")
    expect(shop.filter(has_text="Salud")).to_have_count(2)
    check_layout(app, "movimientos cambiados")

    # A budget that is too small, and one with money left.
    go_to(app, "Más", "Presupuestos")
    app.get_by_label("Salud").fill("4")
    app.get_by_label("Ocio").fill("1.000,50")
    check_layout(app, "presupuestos escritos")
    app.get_by_role("button", name="Guardar").click()
    expect_heading(app, "Inicio")
    health = app.get_by_role("link", name="Salud 4,50 € ⚠ 0,50 € más que el presupuesto de 4,00 €")
    expect(health).to_be_visible()
    expect(app.get_by_role("link", name="Quedan 1.000,50 € de 1.000,50 €")).to_be_visible()
    check_layout(app, "inicio con presupuestos")
    health.click()
    expect(table_rows(app)).to_have_count(2)
    go_to(app, "Más", "Presupuestos")
    for name in ("Salud", "Ocio"):
        app.get_by_label(name).fill("")
    app.get_by_role("button", name="Guardar").click()
    expect(app.get_by_role("link", name="Poner presupuestos")).to_be_visible()

    # An account without a balance in its extract.
    go_to(app, "Inicio")
    app.locator(".accounts a", has_text="Cuenta B").click()
    expect(app.locator(".hero")).to_contain_text("50,00 €")
    expect(app.get_by_text("Es la suma de tus movimientos")).to_be_visible()
    check_layout(app, "cuenta con saldo calculado")
    go_to(app, "Inicio")
    app.locator(".accounts a", has_text="Cuenta A").click()
    app.get_by_label("Saldo").fill("1.000,00")
    check_layout(app, "cuenta sin saldo")
    app.get_by_role("button", name="Guardar").click()
    # The transactions are later than today, so they change the balance.
    expect(app.locator(".hero")).to_contain_text("945,50 €")
    app.get_by_text("Corregir el saldo").click()
    check_layout(app, "cuenta con saldo escrito")

    go_to(app, "Más", "Ajustes")
    app.locator("select[name=month_start]").select_option("5")
    app.get_by_role("button", name="Guardar").click()
    expect(app.locator("select[name=month_start]")).to_have_value("5")
    go_to(app, "Inicio")
    expect(app.get_by_text("Del 05/02/2031 al 04/03/2031")).to_be_visible()
    check_layout(app, "inicio desde la nómina")
    # The transaction of 4 February is now in January.
    app.get_by_text("Elegir meses").click()
    app.get_by_label("Desde").select_option(label="Enero 2031")
    app.get_by_label("Hasta").select_option(label="Febrero 2031")
    check_layout(app, "elegir meses")
    app.get_by_role("button", name="Ver", exact=True).click()
    expect(app.get_by_role("heading", name="Enero a febrero 2031")).to_be_visible()
    expect(app.get_by_role("link", name="Enero 2031 3,50 €")).to_be_visible()
    check_layout(app, "inicio de varios meses")
    go_to(app, "Más", "Ajustes")
    app.locator("select[name=month_start]").select_option("1")
    app.get_by_role("button", name="Guardar").click()
    expect(app.locator("select[name=month_start]")).to_have_value("1")

    go_to(app, "Más", "Reglas")
    app.get_by_label("Palabras").fill("tienda inventada")
    app.locator("select[name=target]").select_option(label="Ropa")
    app.get_by_role("button", name="Añadir regla").click()
    rules = app.get_by_role("main").get_by_role("listitem")
    expect(rules).to_have_count(2)
    expect(rules.first).to_contain_text("Ropa")
    check_layout(app, "reglas guardadas")
    for left in (1, 0):
        rules.first.locator("summary").click()
        rules.first.get_by_role("button", name="Sí, eliminar").click()
        expect(rules).to_have_count(left)

    # One name for every transaction of the shop, and another one for two marked transactions.
    go_to(app, "Movimientos")
    shop.first.get_by_role("link").click()
    app.get_by_label("Nombre").fill("La Esquina")
    expect(
        app.get_by_role("checkbox", name="Usarlo siempre para «Tienda Inventada»")
    ).to_be_checked()
    check_layout(app, "cambiar el nombre")
    app.get_by_role("button", name="Guardar el nombre").click()
    expect(app.get_by_role("heading", name="La Esquina")).to_be_visible()
    go_to(app, "Movimientos")
    expect(table_rows(app, "La Esquina")).to_have_count(2)
    app.get_by_role("link", name="Cambiar varios").click()
    for number in range(2):
        app.get_by_role("checkbox", name="La Esquina").nth(number).check()
    # The picture changes the size of the window, and the bar at the bottom moves for a moment. A
    # press just after it would miss the button, so the picture goes first.
    check_layout(app, "cambiar varios nombres")
    app.get_by_label("Nombre").fill("Viaje")
    # A label on two lines means that its field is too narrow.
    label = app.locator(".dock label", has_text="Categoría").bounding_box()
    assert label["height"] < 90
    app.get_by_role("button", name="Cambiar 2").click()
    expect(table_rows(app, "Viaje")).to_have_count(2)
    go_to(app, "Más", "Reglas")
    expect(rules.first).to_contain_text("Nombre: La Esquina")
    check_layout(app, "reglas con nombre")
    rules.first.locator("summary").click()
    rules.first.get_by_role("button", name="Sí, eliminar").click()
    expect(rules).to_have_count(0)

    go_to(app, "Más", "Categorías")
    app.get_by_label("Nombre").last.fill("Mascotas")
    app.get_by_role("button", name="Añadir categoría").click()
    app.locator("summary", has_text="Mascotas").click()
    check_layout(app, "categoría abierta")
    app.get_by_role("button", name="Eliminar Mascotas").click()
    expect(app.locator("summary", has_text="Mascotas")).to_have_count(0)

    for account in accounts:
        go_to(app, "Importar")
        app.get_by_role("link", name=account).first.click()
        app.get_by_text("Deshacer esta importación").click()
        app.get_by_role("button", name="Sí, deshacer").click()
        expect_heading(app, "Importar")
        go_to(app, "Más", "Cuentas")
        item = app.get_by_role("listitem").filter(has_text=account)
        item.locator("summary").click()
        item.get_by_role("button", name="Sí, eliminar").click()
        expect(item).to_have_count(0)


def test_recurring_charges(app: Page):
    add_account(app, "Cuenta A")
    today = datetime.now().astimezone().date()
    rows = ["Fecha;Concepto;Importe"]
    for number, (days, price) in enumerate(((95, 999), (64, 999), (34, 999), (4, 1299))):
        day = f"{today - timedelta(days=days):%d/%m/%Y}"
        rows.append(f"{day};Series falsas;-{price // 100},{price % 100}")
        rows.append(f"{day};Adeudo Luz Falsa;-{40 + 7 * number},15")
    rows.append(f"{today:%d/%m/%Y};Tienda inventada;-8,20")
    upload(app, "Cuenta A", "a.csv", "\n".join(rows).encode())
    app.get_by_role("button", name="Importar 9 movimientos").click()
    expect_heading(app, "Importación")
    go_to(app, "Inicio")
    expect(app.get_by_role("heading", name="Próximos cargos")).to_be_visible()
    check_layout(app, "inicio con recurrentes")
    app.get_by_role("link", name="1 cargo ha subido de precio").click()
    expect_heading(app, "Recurrentes")
    check_layout(app, "recurrentes con datos")
    app.get_by_role("link", name="Ver los movimientos").click()
    expect(table_rows(app)).to_have_count(8)
    check_layout(app, "solo recurrentes")
    app.wait_for_load_state()
    app.get_by_label("Solo recurrentes").uncheck()
    expect(table_rows(app)).to_have_count(9)
    table_rows(app, "Series Falsas").first.get_by_role("link").click()
    app.get_by_label("Producto").fill("Películas y dibujos para los niños, plan de un año")
    app.get_by_role("button", name="Guardar el producto").click()
    expect(app.locator("dd", has_text="Películas")).to_be_visible()
    check_layout(app, "se repite")
    go_to(app, "Movimientos")
    expect(table_rows(app, "Películas")).to_have_count(1)
    check_layout(app, "movimientos con producto")
    table_rows(app, "Películas").get_by_role("link").click()
    app.get_by_label("Cada cuánto cobra").select_option(label="No se repite")
    app.get_by_role("button", name="Guardar la frecuencia").click()
    expect_heading(app, "Recurrentes")
    expect(app.get_by_role("main")).not_to_contain_text("Series Falsas")
    go_to(app, "Importar")
    app.get_by_role("link", name="a.csv").first.click()
    app.get_by_text("Deshacer esta importación").click()
    app.get_by_role("button", name="Sí, deshacer").click()
    expect_heading(app, "Importar")
    go_to(app, "Más", "Cuentas")
    item = app.get_by_role("listitem").filter(has_text="Cuenta A")
    item.locator("summary").click()
    item.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


def test_a_ticket(app: Page):
    go_to(app, "Más", "Tickets")
    photo = app.screenshot(type="jpeg")
    field = app.get_by_label("Foto o PDF")
    field.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": photo})
    app.get_by_role("button", name="Añadir").click()
    expect_heading(app, "Ticket")
    # The page shows the result by itself.
    expect(app.get_by_text("⚠ Revisa este ticket")).to_be_visible(timeout=15000)
    expect(app.get_by_text("Los productos suman 42,40")).to_be_visible()
    expect(app.get_by_text("Pagado con puntos o saldo: 4,40")).to_be_visible()
    assert app.get_by_alt_text("Foto del ticket").evaluate("e => e.complete && e.naturalWidth > 0")
    check_layout(app, "ticket")
    app.get_by_role("textbox", name="Total", exact=True).fill("42,40")
    app.get_by_role("button", name="Guardar el ticket").click()
    expect_heading(app, "Tickets")
    item = app.get_by_role("listitem").filter(has_text="Supermercado Falso")
    expect(item).to_contain_text("42,40")
    check_layout(app, "tickets con datos")
    item.get_by_role("link").click()
    expect(app.get_by_text("✓ Guardado")).to_be_visible()
    app.get_by_text("Eliminar este ticket").click()
    app.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


def test_a_ticket_and_its_charge(app: Page):
    def send(merchant: str, day: str, total: str) -> None:
        answer = app.request.post(
            START + "api/intake/ticket",
            headers={"X-Intake-Token": "invented-token-for-the-tests"},
            data={"merchant": merchant, "date": day, "total": total,
                  "items": [{"name": "Tostada falsa", "total": total}]},
        )  # fmt: skip
        assert answer.json()["status"] == "saved"

    def open_ticket(merchant: str) -> None:
        go_to(app, "Más", "Tickets")
        app.get_by_role("listitem").filter(has_text=merchant).get_by_role("link").click()
        expect_heading(app, "Ticket")

    day = datetime.now().astimezone().date() - timedelta(days=4)
    row = [None, f"{day:%d/%m/%Y}", f"{day:%d/%m/%Y}", "Grupo raro", "Pago con tarjeta", -7.35,
           "EUR", 92.65, "EUR", "GRUPO RARO"]  # fmt: skip
    add_account(app, "Cuenta A")
    send("Desayunos Falsos", day.isoformat(), "7,35")
    send("Kiosco Inventado", day.isoformat(), "3,10")
    go_to(app, "Más", "Tickets")
    expect(app.get_by_role("heading", name="Pendientes del banco (2)")).to_be_visible()
    upload(app, "Cuenta A", "nuevo.xlsx", bbva_xlsx([row]))
    app.get_by_role("button", name="Importar").click()
    go_to(app, "Inicio")
    expect(app.get_by_role("link", name="1 ticket por unir a su cargo")).to_be_visible()
    expect(app.get_by_role("link", name="Pendiente del banco")).to_contain_text("3,10")
    check_layout(app, "inicio con pendientes")
    app.get_by_role("link", name="Pendiente del banco").click()
    expect(app.get_by_role("heading", name="Por unir a su cargo (1)")).to_be_visible()
    check_layout(app, "tickets y cargos")
    open_ticket("Desayunos Falsos")
    check_layout(app, "ticket con candidato")
    app.get_by_role("button", name="Es este", exact=True).click()
    expect(app.get_by_text("Lo elegiste tú.")).to_be_visible()
    check_layout(app, "ticket unido")
    app.get_by_role("link", name="Grupo raro").click()
    expect_heading(app, "Movimiento")
    expect(app.get_by_text("Tostada falsa").first).to_be_visible()
    check_layout(app, "movimiento con ticket")
    open_ticket("Kiosco Inventado")
    expect(app.get_by_text("Pendiente del banco: 3,10")).to_be_visible()
    app.get_by_text("Elegir otra opción").click()
    check_layout(app, "ticket pendiente")
    app.get_by_role("button", name="No tendrá cargo").click()
    expect(app.get_by_text("Este ticket no tiene cargo en el banco.")).to_be_visible()
    for merchant in ("Desayunos Falsos", "Kiosco Inventado"):
        open_ticket(merchant)
        app.get_by_text("Eliminar este ticket").click()
        app.get_by_role("button", name="Sí, eliminar").click()
        expect_heading(app, "Tickets")
    go_to(app, "Importar")
    app.get_by_role("link", name="nuevo.xlsx").click()
    app.get_by_text("Deshacer esta importación").click()
    app.get_by_role("button", name="Sí, deshacer").click()
    expect_heading(app, "Importar")
    go_to(app, "Más", "Cuentas")
    item = app.get_by_role("listitem").filter(has_text="Cuenta A")
    item.locator("summary").click()
    item.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


def test_a_file_from_an_automation(app: Page):
    add_account(app, "Cuenta A")
    answer = app.request.post(
        START + "api/intake/extract",
        headers={"X-Intake-Token": "invented-token-for-the-tests"},
        data={"filename": "enero.xlsx", "content": b64encode(bbva_xlsx()).decode()},
    )
    assert answer.json()["status"] == "needs_review"
    go_to(app, "Importar")
    check_layout(app, "archivo sin cuenta")
    app.get_by_role("link", name="enero.xlsx").click()
    expect_heading(app, "Elegir la cuenta")
    check_layout(app)
    app.get_by_label("Cuenta").select_option(label="Cuenta A (Banco falso)")
    app.get_by_role("button", name="Revisar").click()
    expect(app.get_by_role("heading", name="Cuenta A")).to_be_visible()
    app.get_by_role("button", name="Cancelar").click()
    expect(app.get_by_text("Sin cuenta")).to_have_count(0)
    go_to(app, "Más", "Cuentas")
    item = app.get_by_role("listitem").filter(has_text="Cuenta A")
    item.locator("summary").click()
    item.get_by_role("button", name="Sí, eliminar").click()
    expect(item).to_have_count(0)


def test_download(app: Page):
    open_diagnostics(app)
    with app.expect_download() as download:
        app.get_by_role("link", name="Descargar prueba.csv").click()
    assert download.value.suggested_filename == "prueba.csv"
    assert "Prueba de descarga;-1,23" in download.value.path().read_text(encoding="utf-8-sig")
