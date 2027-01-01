import pytest

from app import known_shops
from app.db import MIGRATIONS
from app.importers.columns import normalise
from app.known_shops import category_of_mcc
from app.merchants import identify


@pytest.mark.parametrize(
    ("description", "name", "suggestion"),
    [
        ("Dia retail tda 12345 | Pago con tarjeta | X", "Dia", "groceries"),
        ("Mercadona cc inventado | Pago con tarjeta", "Mercadona", "groceries"),
        ("Www.amazon*ab1cd2 | Pago con tarjeta", "Amazon", None),
        ("Uber   *eats | Pago con tarjeta", "Uber Eats", "restaurants"),
        ("Uber *trip | Pago con tarjeta", "Uber", "transport"),
        ("Farmacia del sol | Pago con tarjeta", "Farmacia del Sol", "health"),
        ("Sumup *bar pepe | Pago con tarjeta", "Bar Pepe", None),
        ("Tienda falsa s.l. | Pago con tarjeta", "Tienda Falsa", None),
        ("Tienda falsa 123456, s.a. | Pago con tarjeta", "Tienda Falsa", None),
        ("Bar 24 | Pago con tarjeta", "Bar 24", None),
        ("123456 | Pago con tarjeta", "123456", None),
        ("Adeudo gc re octopus energy | N 2031001 GC RE", "Octopus Energy", "utilities"),
        ("Adeudo club falso | N 2031002 CLUB FALSO", "Club Falso", None),
        ("Adeudo de telefonia movil | N 2031003 Simyo      CPVR", "Simyo", "utilities"),
        ("Adeudo de cuotas | N 2031003 Club falso      CPVR", "Club Falso", None),
        ("Adeudo de cuotas | N 2031003 Club muy largo falsoCPVR", "Club Muy Largo Falso", None),
        ("Adeudo de cuotas | Adeudo nº 2031003", "De Cuotas", None),
        ("Adeudo de cuotas | N26 falso", "N26 Falso", None),
        ("Adeudo a su cargo | N 2031004 DIGI SPAIN TELECOM SA     CPVR", "Digi", "utilities"),
        ("ADEUDO A SU CARGO | Adeudo nº 2031004 | N 2031004 Club falso", "Club Falso", None),
        ("Adeudo a su cargo | N 2031004 Club falso | Adeudo nº 2031004", "Club Falso", None),
        ("Adeudo a su cargo | Club falso", "Club Falso", None),
        ("Adeudo a su cargo Club falso", "Club Falso", None),
        ("Adeudo a su cargo | N 2031004", "Recibo", None),
        ("Adeudo a su cargo | Adeudo nº 2031004", "Recibo", None),
        ("Adeudo a su cargo", "Recibo", None),
        ("Transferencia realizada | Persona Falsa", "Persona Falsa", None),
        ("Transferencia recibida | GAS POWER20310000001", "Gas & Power", "utilities"),
        ("Transferencia realizada | TRASPASO ENTRE CUENTAS", "Traspaso entre cuentas", None),
        ("Transferencia recibida", "Transferencia", None),
        ("Abono por transferencia a su favor | LIQ. OP. N    001", "Transferencia", None),
        ("Abono por transferencia a su favor | Transferencia recibida", "Transferencia", None),
        ("Bizum | ENVIADO: cena", "Bizum: Cena", None),
        ("Bizum | RECIBIDO: Regalo de ana", "Bizum: Regalo de Ana", None),
        ("Bizum", "Bizum", None),
        ("Ret. efectivo a debito con tarj. | Otros", "Cajero", "cash"),
        ("Cargo por amortizacion de prestamo/credito | 0000", "Préstamo", "housing"),
        ("Abono de nómina | LIQ. OP. N 001", "Nómina", "income"),
        ("Pension | persona", "Pensión", "income"),
        ("Pension", "Pensión", "income"),
        ("Pension | Pago con tarjeta", "Pension", None),
        ("Pension maria | Pago con tarjeta", "Pension Maria", None),
    ],
)
def test_a_text_without_a_bank_type(description, name, suggestion):
    merchant = identify(description)
    assert (merchant.name, merchant.suggestion) == (name, suggestion)


@pytest.mark.parametrize(
    ("description", "bank_type", "bank_name", "mcc", "name", "suggestion"),
    [
        ("TIENDA", "CARD_TRANSACTION", "TIENDA FALSA", "5411", "Tienda Falsa", "groceries"),
        ("TIENDA FALSA", "CARD_TRANSACTION", None, None, "Tienda Falsa", None),
        # What the name says wins over the code.
        ("X", "CARD_TRANSACTION", "PARAFARMACIA FALSA", "5411", "Parafarmacia Falsa", "health"),
        ("Savings plan", "BUY", "Fondo USD (Acc)", None, "Fondo USD (Acc)", "investments"),
        ("Venta falsa", "SELL", None, None, "Venta falsa", "income"),
        ("Interest payment", "INTEREST_PAYMENT", None, None, "Intereses", "income"),
        ("Cash reward", "BENEFITS_SAVEBACK", "Fondo", None, "Saveback", "income"),
        ("Cash dividend", "DIVIDEND", "Empresa", None, "Empresa", "income"),
        (
            "Incoming transfer from Persona Falsa (iban)",
            "TRANSFER_INSTANT_INBOUND",
            None,
            None,
            "Persona Falsa",
            None,
        ),
        ("Other", "TRANSFER_OUTBOUND", "Persona Falsa", None, "Persona Falsa", None),
        ("Other", "TRANSFER_OUTBOUND", None, None, "Transferencia", None),
    ],
)
def test_a_trade_republic_transaction(description, bank_type, bank_name, mcc, name, suggestion):
    merchant = identify(description, bank_type, bank_name, mcc)
    assert (merchant.name, merchant.suggestion) == (name, suggestion)


@pytest.mark.parametrize(
    ("code", "category"),
    [
        ("5411", "groceries"),
        ("5499", "groceries"),
        ("5641", "kids"),
        ("5651", "clothes"),
        ("6011", "cash"),
        ("0001", None),
        ("", None),
        ("abc", None),
        (None, None),
    ],
)
def test_category_of_mcc(code, category):
    assert category_of_mcc(code) == category


def test_the_tables_can_be_used():
    used = {category for *_, category in known_shops.SHOPS} | {key for *_, key in known_shops.MCC}
    assert len(used) > 10
    for key in used - {None, "cash"}:
        assert f"('{key}', '" in MIGRATIONS[3]
    # A text that is not in normal form would never match.
    words = [shop[0] for shop in known_shops.SHOPS]
    assert [word for word in words if normalise(word) != word] == []
