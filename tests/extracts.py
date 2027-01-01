"""Build invented extracts with the layout of each bank."""

import io

import openpyxl
import xlwt

BBVA_HEADER = [
    None, "F.Valor", "Fecha", "Concepto", "Movimiento", "Importe", "Divisa", "Disponible",
    "Divisa", "Observaciones",
]  # fmt: skip
BBVA_ROWS: list[list[object]] = [
    [None, "03/02/2031", "04/02/2031", "Cafe inventado", "Pago con tarjeta", -2.5, "EUR", 1095.21,
     "EUR", "CAFE INVENTADO"],
    [None, "04/02/2031", "04/02/2031", "Cafe inventado", "Pago con tarjeta", -2.5, "EUR", 1097.71,
     "EUR", "CAFE INVENTADO"],
    [None, "01/02/2031", "01/02/2031", "Abono de nómina", "Empresa falsa", 1100, "EUR", 1100.21,
     "EUR", "EMPRESA FALSA"],
]  # fmt: skip

TRADE_REPUBLIC_HEADER = (
    "datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,"
    "currency,original_amount,original_currency,fx_rate,description,transaction_id,"
    "counterparty_name,counterparty_iban,payment_reference,mcc_code"
)
TRADE_REPUBLIC_ROWS = [
    "2031-02-04T10:00:00.000000Z,2031-02-04,DEFAULT,CASH,CARD_TRANSACTION,,TIENDA FALSA,,,,-12.3,,,"
    "EUR,,,,TIENDA FALSA,00000000-0000-7000-8000-000000000001,,,,5411",
    "2031-02-03T10:00:00.000000Z,2031-02-03,DEFAULT,TRADING,BUY,FUND,Fondo Falso,XX0000000000,0.5,"
    '20.00,-10,-1.00,,EUR,,,,"Savings plan, quantity: 0.5",'
    "00000000-0000-7000-8000-000000000002,,,,",
    "2031-02-01T10:00:00.000000Z,2031-02-01,DEFAULT,CASH,INTEREST_PAYMENT,,,,,,5.25,,-1.00,EUR,,,,"
    "Interest payment,00000000-0000-7000-8000-000000000003,,,,",
]


def bbva_xlsx(rows: list[list[object]] = BBVA_ROWS) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in ([], [None, "Últimos movimientos"], [None, "Generado: 05/02/2031"], [], BBVA_HEADER):
        sheet.append(row)
    for row in rows:
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def bbva_app_xlsx(rows: list[list[object]]) -> bytes:
    """Build the extract of the phone app: another header, empty notes and some other texts."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    header = [None, "Fecha valor", *BBVA_HEADER[2:]]
    for row in ([], [], [None, None, "Movimientos"], [None, None, "Generado: 05/02/2031"], header):
        sheet.append(row)
    for row in rows:
        sheet.append([*row[:-1], ""])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def trade_republic_csv(rows: list[str] = TRADE_REPUBLIC_ROWS, total: bool = True) -> bytes:
    lines = [TRADE_REPUBLIC_HEADER, *rows]
    if total:
        lines.append("," * 10 + "-17.05" + "," * 12)
    return "\r\n".join(lines).encode()


def generic_xls(rows: list[list[object]]) -> bytes:
    book = xlwt.Workbook()
    sheet = book.add_sheet("Hoja1")
    dates = xlwt.easyxf(num_format_str="DD/MM/YYYY")
    for y, row in enumerate(rows):
        for x, value in enumerate(row):
            if hasattr(value, "year"):
                sheet.write(y, x, value, dates)
            elif value is not None:
                sheet.write(y, x, value)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
