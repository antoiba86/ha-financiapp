from dataclasses import replace
from datetime import date

import pytest

from app.importers.extract import (
    AmbiguousAmountsError,
    ExtractRow,
    LayoutError,
    RowError,
    detect_layout,
    layout_signature,
    parse_extract,
)
from app.importers.readers import ReadError, read_table
from extracts import BBVA_ROWS, bbva_xlsx, generic_xls, trade_republic_csv


def read(data):
    table = read_table(data)
    return parse_extract(table, detect_layout(table))


def csv(*lines, encoding="utf-8"):
    return "\n".join(lines).encode(encoding)


def test_reads_bbva():
    extract = read(bbva_xlsx())
    assert extract.errors == []
    assert extract.rows[1] == ExtractRow(
        line=7,
        booked_on=date(2031, 2, 4),
        value_on=date(2031, 2, 4),
        amount_cents=-250,
        balance_cents=109771,
        raw_description="Cafe inventado | Pago con tarjeta | CAFE INVENTADO",
    )
    assert [row.amount_cents for row in extract.rows] == [-250, -250, 110000]
    assert extract.rows[0].value_on == date(2031, 2, 3)


def test_reads_trade_republic():
    extract = read(trade_republic_csv())
    card, buy, interest = extract.rows
    assert card == ExtractRow(
        line=2,
        booked_on=date(2031, 2, 4),
        value_on=None,
        amount_cents=-1230,
        balance_cents=None,
        raw_description="TIENDA FALSA",
        bank_id="00000000-0000-7000-8000-000000000001",
        bank_type="CARD_TRANSACTION",
        name="TIENDA FALSA",
        mcc="5411",
    )
    assert (buy.raw_description, buy.fee_cents) == ("Savings plan, quantity: 0.5", -100)
    assert (interest.amount_cents, interest.tax_cents, interest.name) == (525, -100, None)


def test_a_total_row_is_an_error_and_never_a_transaction():
    assert read(trade_republic_csv()).errors == [RowError(5, "Falta la fecha.")]
    assert read(trade_republic_csv(total=False)).errors == []


def test_finds_the_layout_of_each_bank():
    table = read_table(bbva_xlsx())
    layout = detect_layout(table)
    assert (table.kind, layout.header_row, layout.date_format) == ("XLSX", 4, "%d/%m/%Y")
    assert layout_signature(table, layout).startswith("f valor|fecha|concepto|movimiento|importe")
    table = read_table(trade_republic_csv())
    layout = detect_layout(table)
    assert (table.kind, table.delimiter, layout.header_row) == ("CSV", ",", 0)
    assert (layout.date_format, layout.decimal_mark) == ("%Y-%m-%d", ".")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
def test_reads_spanish_csv_in_each_encoding(encoding):
    data = csv(
        "Cuenta inventada;;;",
        "Fecha operación;Concepto;Importe;Saldo",
        '04/02/2031;"Peña; bar";-1.234,56;10,00',
        encoding=encoding,
    )
    (row,) = read(data).rows
    assert (row.raw_description, row.amount_cents, row.balance_cents) == (
        "Peña; bar",
        -123456,
        1000,
    )


def test_reads_debit_and_credit_columns():
    data = csv(
        "Fecha;Concepto;Cargo;Abono",
        "04/02/2031;A;5,00;",
        "04/02/2031;B;-6,00;",
        "04/02/2031;C;;7,00",
    )
    assert [row.amount_cents for row in read(data).rows] == [-500, -600, 700]


def test_reads_old_excel_with_date_cells():
    data = generic_xls([["Fecha", "Concepto", "Importe"], [date(2031, 2, 4), "Prueba", -3.45]])
    assert read_table(data).kind == "XLS"
    (row,) = read(data).rows
    assert (row.booked_on, row.amount_cents) == (date(2031, 2, 4), -345)


def test_ambiguous_amounts_ask_the_user():
    table = read_table(csv("Fecha;Concepto;Importe", "04/02/2031;A;1.234", "04/02/2031;B;-2.500"))
    with pytest.raises(AmbiguousAmountsError) as error:
        detect_layout(table)
    assert str(error.value) == "No está claro si los importes usan coma o punto para los decimales."


@pytest.mark.parametrize(
    ("header", "row", "message"),
    [
        ("Importe", "x", "Importe: no es un importe."),
        ("Cargo;Abono", "x;", "Cargo: no es un importe."),
        ("Cargo;Abono", ";x", "Abono: no es un importe."),
        ("Cargo;Abono", ";", "Falta el importe."),
        ("Importe", "", "Falta el importe."),
        ("Importe;Saldo", "1,00;x", "Saldo: no es un importe."),
        ("Importe;fee", "1,00;x", "Comisión: no es un importe."),
        ("Importe;tax", "1,00;x", "Impuestos: no es un importe."),
        ("Importe;Fecha valor", "1,00;x", "Fecha valor: no es una fecha."),
    ],
)
def test_an_error_names_the_column(header, row, message):
    extract = read(csv(f"Fecha;Concepto;{header}", f"04/02/2031;A;{row}"))
    assert (extract.rows, extract.errors) == ([], [RowError(2, message)])


def test_a_row_without_a_description_is_an_error():
    extract = read(csv("Fecha;Concepto;Importe", "04/02/2031;;1,00"))
    assert extract.errors == [RowError(2, "Falta el concepto.")]


def test_a_blank_row_does_not_hide_the_rows_after_it():
    extract = read(csv("Fecha;Concepto;Importe", "04/02/2031;A;1,00", ";;", "05/02/2031;B;2,00"))
    assert [(row.line, row.amount_cents) for row in extract.rows] == [(2, 100), (4, 200)]
    assert extract.errors == []


def test_unknown_columns_ask_the_user():
    with pytest.raises(LayoutError, match=r"^No se reconocen las columnas del archivo\.$"):
        read(csv("Uno;Dos;Tres", "1;2;3"))


def test_bad_rows_do_not_hide_good_rows():
    rows = [list(row) for row in BBVA_ROWS]
    rows[0][2] = "99/99/2031"
    rows[1][6] = "USD"
    extract = read(bbva_xlsx(rows))
    assert [row.line for row in extract.rows] == [8]
    assert extract.errors == [
        RowError(6, "Fecha: no es una fecha."),
        RowError(7, "La divisa es USD y la cuenta usa EUR."),
    ]


def test_a_layout_without_an_amount_is_refused():
    table = read_table(bbva_xlsx())
    layout = replace(detect_layout(table), columns={"booked_on": 2, "description": 3})
    with pytest.raises(LayoutError, match=r"^Faltan columnas"):
        parse_extract(table, layout)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"  \n", "El archivo está vacío."),
        (b"\n;;;\n;;;\n", "El archivo no tiene datos."),
        (b"%PDF-1.7", "Los PDF no se pueden importar. Descarga el extracto en Excel o CSV."),
        (b"<html><table>", "Es una página web, no un Excel ni un CSV. Ábrelo en Excel y guárdalo."),
        (b"\x89PNG\0\0", "El archivo no es un CSV ni un Excel."),
        (b"PK\x03\x04 damaged", "El Excel está dañado o protegido con contraseña."),
        (b"\xd0\xcf\x11\xe0 damaged", "El Excel está dañado o protegido con contraseña."),
    ],
)
def test_explains_files_it_cannot_read(data, message):
    with pytest.raises(ReadError) as error:
        read_table(data)
    assert str(error.value) == message


def test_refuses_too_many_rows(monkeypatch):
    monkeypatch.setattr("app.importers.readers.MAX_ROWS", 3)
    with pytest.raises(ReadError, match="más de 3 filas"):
        read_table(bbva_xlsx())


def test_refuses_an_excel_that_unzips_too_large(monkeypatch):
    monkeypatch.setattr("app.importers.readers.MAX_UNZIPPED_BYTES", 100)
    with pytest.raises(ReadError, match=r"^El Excel es demasiado grande\.$"):
        read_table(bbva_xlsx())
