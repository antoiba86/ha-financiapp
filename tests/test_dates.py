from datetime import date, datetime

import pytest

from app.dates import DateError, detect_date_format, format_date, parse_date


@pytest.mark.parametrize(
    ("text", "date_format"),
    [
        ("04/02/2031", "%d/%m/%Y"),
        ("2031-02-04", "%Y-%m-%d"),
        ("04-02-2031", "%d-%m-%Y"),
        ("04.02.2031", "%d.%m.%Y"),
        ("2031/02/04", "%Y/%m/%d"),
        ("04/02/31", "%d/%m/%y"),
    ],
)
def test_detects_and_parses(text, date_format):
    assert detect_date_format([None, text, "Total"]) == date_format
    assert parse_date(text, date_format) == date(2031, 2, 4)


def test_date_cells_need_no_format():
    assert parse_date(datetime(2031, 2, 4, 9, 30), "%Y-%m-%d") == date(2031, 2, 4)  # noqa: DTZ001


def test_rejects_an_impossible_date():
    with pytest.raises(DateError, match=r"^no es una fecha$"):
        parse_date("31/02/2031", "%d/%m/%Y")


def test_formats_dates():
    assert format_date(date(2031, 2, 4)) == "04/02/2031"
