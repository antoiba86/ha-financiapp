"""Turn a CSV, XLSX or XLS file into rows of cells. No meaning is given to them here."""

import csv
import io
import zipfile
from collections import Counter
from dataclasses import dataclass
from typing import Literal

import openpyxl
import xlrd

from .columns import find_header, guess_columns

DELIMITERS = (";", ",", "\t", "|")
MAX_ROWS = 50_000
MAX_COLUMNS = 100
MAX_UNZIPPED_BYTES = 100 * 1024 * 1024


class ReadError(ValueError):
    """The file cannot be read. The message is for the user."""


@dataclass(frozen=True)
class Table:
    kind: str
    rows: list[list[object]]
    encoding: str | None = None
    delimiter: str | None = None


def read_table(data: bytes) -> Table:
    """Read a file by its content. The file name is not trusted."""
    if not data.strip():
        raise ReadError("El archivo está vacío.")
    if data.startswith(b"PK\x03\x04"):
        table = _read_xlsx(data)
    elif data.startswith(b"\xd0\xcf\x11\xe0"):
        table = _read_xls(data)
    elif data.startswith(b"%PDF"):
        raise ReadError("Los PDF no se pueden importar. Descarga el extracto en Excel o CSV.")
    elif data.lstrip()[:1] == b"<":
        raise ReadError("Es una página web, no un Excel ni un CSV. Ábrelo en Excel y guárdalo.")
    else:
        table = _read_csv(data)
    if not any(cell not in (None, "") for row in table.rows for cell in row):
        raise ReadError("El archivo no tiene datos.")
    return table


def _check_size(rows: list[list[object]]) -> None:
    if len(rows) > MAX_ROWS:
        raise ReadError(f"El archivo tiene más de {MAX_ROWS} filas.")


def _decode(data: bytes) -> tuple[str, str]:
    is_utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    candidates = ["utf-16"] if is_utf16 else ["utf-8-sig", "cp1252"]
    for encoding in candidates:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" not in text:
            return text, encoding
    raise ReadError("El archivo no es un CSV ni un Excel.")


def _read_csv(data: bytes) -> Table:
    text, encoding = _decode(data)

    def split(delimiter: str) -> list[list[object]]:
        rows: list[list[object]] = []
        try:
            for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
                rows.append(list(row))
                _check_size(rows)
        except csv.Error:
            raise ReadError("El CSV está dañado.") from None
        return rows

    def score(rows: list[list[object]]) -> tuple[int, int]:
        """Prefer known column names, then the most cells in rows of equal width."""
        header = find_header(rows)
        names = 0 if header is None else len(guess_columns(rows[header]))
        widths = Counter(len(row) for row in rows if len(row) > 1)
        return names, max((width * count for width, count in widths.items()), default=0)

    tables = {delimiter: split(delimiter) for delimiter in DELIMITERS}
    delimiter = max(DELIMITERS, key=lambda item: score(tables[item]))
    return Table("CSV", tables[delimiter], encoding, delimiter)


def _read_xlsx(data: bytes) -> Table:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNZIPPED_BYTES:
                raise ReadError("El Excel es demasiado grande.")
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheets: list[list[list[object]]] = []
        for sheet in workbook.worksheets:
            # Some banks store a wrong size, and then rows go missing.
            sheet.reset_dimensions()
            rows: list[list[object]] = []
            for row in sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS):
                rows.append(list(row))
                _check_size(rows)
            sheets.append(rows)
        workbook.close()
    except ReadError:
        raise
    except Exception as error:  # openpyxl raises many types for a damaged file
        raise ReadError("El Excel está dañado o protegido con contraseña.") from error
    return Table("XLSX", _best_sheet(sheets))


def _read_xls(data: bytes) -> Table:
    try:
        book = xlrd.open_workbook(file_contents=data, logfile=io.StringIO())
        sheets = [
            [
                [_xls_value(cell, book.datemode) for cell in sheet.row(index)[:MAX_COLUMNS]]
                for index in range(sheet.nrows)
            ]
            for sheet in book.sheets()
        ]
    except Exception as error:  # xlrd raises many types for a damaged file
        raise ReadError("El Excel está dañado o protegido con contraseña.") from error
    rows = _best_sheet(sheets)
    _check_size(rows)
    return Table("XLS", rows)


def _xls_value(cell: xlrd.sheet.Cell, datemode: Literal[0, 1]) -> object:
    if cell.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(float(cell.value), datemode)
    if cell.ctype in (xlrd.XL_CELL_TEXT, xlrd.XL_CELL_NUMBER):
        value: object = cell.value
        return value
    return None


def _best_sheet(sheets: list[list[list[object]]]) -> list[list[object]]:
    """Return the first sheet with a header, or else the first sheet with rows."""
    for rows in sheets:
        if find_header(rows) is not None:
            return rows
    return next((rows for rows in sheets if rows), [])
