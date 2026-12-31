"""The page of the recurring charges, and the choice for one merchant."""

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import dates
from .context import get_db
from .merchants import UNNAMED
from .recurring import (
    NEVER,
    Recurring,
    find_recurring,
    list_rises,
    list_upcoming,
    round_division,
    save_repeats,
)
from .transactions import find_transaction

PERIOD_NAMES = {
    1: "Cada mes",
    2: "Cada 2 meses",
    3: "Cada 3 meses",
    6: "Cada 6 meses",
    12: "Cada año",
}
CHOICES = {"auto": None, "never": NEVER} | {str(months): months for months in PERIOD_NAMES}


def register(app: Flask) -> None:
    app.jinja_env.globals["period_names"] = PERIOD_NAMES
    app.get("/recurring")(recurring)
    app.post("/transactions/<int:transaction_id>/repeats")(change_repeats)


def recurring() -> str:
    today = dates.today()
    charges = find_recurring(get_db(), today)
    active = [charge for charge in charges if not charge.ended]
    yearly = sum(charge.yearly_cents for charge in active)
    return render_template(
        "recurring.html",
        groups=[
            (name, by_cost([charge for charge in active if charge.months == months]))
            for months, name in PERIOD_NAMES.items()
        ],
        ended=[charge for charge in charges if charge.ended],
        upcoming=list_upcoming(active, today),
        rises=list_rises(active, today),
        yearly=yearly,
        monthly=round_division(yearly, 12),
    )


def by_cost(charges: list[Recurring]) -> list[Recurring]:
    return sorted(charges, key=lambda charge: -charge.cents)


def change_repeats(transaction_id: int) -> Response:
    """Save how often a merchant charges, for all its transactions."""
    row = find_transaction(get_db(), transaction_id)
    choice = request.form.get("repeats")
    if row is None or row["merchant"] in UNNAMED or choice not in CHOICES:
        abort(404 if row is None else 400)
    save_repeats(get_db(), row["merchant"], CHOICES[choice])
    return redirect(url_for("recurring"), 303)
