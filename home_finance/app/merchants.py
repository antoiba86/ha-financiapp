"""Make a short, stable merchant name from the bank text. The bank text itself never changes."""

import re
from dataclasses import dataclass

from .importers.columns import normalise
from .known_shops import category_of_mcc, find_shop

# Money that is not spending or income, because the user says so.
TRANSFER = "transfer"
CASH = "cash"
UNNAMED_TRANSFER = "Transferencia"
UNNAMED_DEBIT = "Recibo"
# These names say nothing about who is behind the transaction.
UNNAMED = {UNNAMED_TRANSFER, UNNAMED_DEBIT}

# A payment company in front of the shop, for example "SumUp *Bar".
PAYMENT_PREFIX = re.compile(r"^(?:mgp|sq|sumup|zettle|paypal|stripe|sp|nyx|tpv)\s*[*_]\s*", re.I)
COMPANY_ENDING = re.compile(
    r"[\s,]+(?:s\.?\s?l\.?\s?u?|s\.?\s?a\.?\s?u?|s\.?\s?c\.?\s?a)\.?$", re.I
)
LONG_NUMBER = re.compile(r"\d{4,}")
# "CPVR" ends a line of fixed width, so a long name can touch it.
DEBIT_REFERENCE = re.compile(r"^(?:adeudo\s+)?n[ºo°]?\s+\d+(?:\s+|$)|\s*CPVR$", re.I)
HAS_LETTER = re.compile(r"[^\W\d_]")
NO_NAME = re.compile(r"^(?:LIQ\. OP\. N\b|transferencia (?:recibida|realizada)$)", re.I)
SMALL_WORDS = {"de", "del", "la", "las", "el", "los", "y", "e", "en", "a"}

TRADE_REPUBLIC_PERSON = re.compile(r"^(?:Incoming transfer from|Outgoing transfer for) (.+?) \(")
TRADE_REPUBLIC_TYPES = {
    "BUY": "investments",
    "SELL": "income",
    "INTEREST_PAYMENT": "income",
    "DIVIDEND": "income",
    "BENEFITS_SAVEBACK": "income",
}


@dataclass(frozen=True)
class Merchant:
    name: str
    # A category key, CASH or None when nothing is known.
    suggestion: str | None = None


def identify(
    description: str,
    bank_type: str | None = None,
    bank_name: str | None = None,
    mcc: str | None = None,
) -> Merchant:
    if bank_type is not None:
        merchant = _trade_republic(description, bank_type, bank_name)
    else:
        merchant = _bbva(description.split(" | "))
    if merchant.suggestion is None:
        return Merchant(merchant.name, category_of_mcc(mcc))
    return merchant


def _trade_republic(description: str, bank_type: str, bank_name: str | None) -> Merchant:
    suggestion = TRADE_REPUBLIC_TYPES.get(bank_type)
    if bank_type == "INTEREST_PAYMENT":
        return Merchant("Intereses", suggestion)
    if bank_type == "BENEFITS_SAVEBACK":
        return Merchant("Saveback", suggestion)
    if suggestion is not None:
        return Merchant(bank_name or description, suggestion)
    if bank_type.startswith("TRANSFER"):
        person = TRADE_REPUBLIC_PERSON.match(description)
        return _shop(bank_name or (person[1] if person else UNNAMED_TRANSFER))
    return _shop(bank_name or description)


def _bbva(parts: list[str]) -> Merchant:
    """Read the text as BBVA writes it: concept, movement and notes. Other banks often agree."""
    concept = normalise(parts[0])
    detail = parts[1] if len(parts) > 1 else ""
    if concept.startswith("ret efectivo"):
        return Merchant("Cajero", CASH)
    if concept.startswith("cargo por amortizacion de prestamo"):
        return Merchant("Préstamo", "housing")
    if concept == "abono de nomina":
        return Merchant("Nómina", "income")
    if concept == "pension" and not normalise(detail).startswith("pago con tarjeta"):
        return Merchant("Pensión", "income")
    if concept == "bizum":
        message = re.sub(r"^(?:enviado|recibido):\s*", "", detail, flags=re.I)
        return Merchant(f"Bizum: {_tidy(message)}" if message else "Bizum")
    if concept.startswith(("adeudo a su cargo", "adeudo de ")):
        # The company is in the notes.
        name = _company(parts[1:])
        if name:
            return _shop(name)
    if concept.startswith("adeudo a su cargo"):
        name = parts[0].strip()[len("adeudo a su cargo") :]
        return _shop(name) if HAS_LETTER.search(name) else Merchant(UNNAMED_DEBIT)
    if concept.startswith("adeudo "):
        return _shop(parts[0].strip()[len("adeudo ") :])
    if concept.startswith(("transferencia ", "abono por transferencia ")):
        if normalise(detail).startswith("traspaso entre cuentas"):
            return Merchant("Traspaso entre cuentas")
        return _shop(UNNAMED_TRANSFER if not detail or NO_NAME.match(detail) else detail)
    return _shop(parts[0])


def _company(parts: list[str]) -> str | None:
    """Return the last part that is more than the reference of a direct debit."""
    for part in reversed(parts):
        name = DEBIT_REFERENCE.sub("", DEBIT_REFERENCE.sub("", part.strip()))
        if HAS_LETTER.search(name):
            return name
    return None


def _shop(text: str) -> Merchant:
    text = PAYMENT_PREFIX.sub("", text.strip())
    known = find_shop(normalise(LONG_NUMBER.sub(" ", text)))
    name, category = known or ("", None)
    return Merchant(name or _tidy(text), category)


def _tidy(text: str) -> str:
    """Drop the numbers that change and use the same capital letters for every bank."""
    short = LONG_NUMBER.sub(" ", text)
    short = re.sub(r"\btda\b\.?|\s[*#-]+(?=\s|$)", " ", short, flags=re.I)
    short = COMPANY_ENDING.sub("", " ".join(short.split())).strip(" .,*-")
    words = (short or " ".join(text.split())).lower().split()
    return " ".join(
        word if index and word in SMALL_WORDS else word[:1].upper() + word[1:]
        for index, word in enumerate(words)
    )
