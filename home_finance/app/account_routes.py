"""Pages for the accounts, their balances and the settings."""

import sqlite3
from collections.abc import Callable
from datetime import date

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import dates
from .balances import CHART_HEIGHT, CHART_WIDTH, make_chart, month_ends, read_balance
from .money import AmountError, format_amount, parse_typed_amount
from .periods import MAX_START_DAY
from .settings import month_rule, save_month_start

MAX_FIELD_LENGTH = 60
MAX_BALANCE_CENTS = 10**12
FIRST_DATE = date(2000, 1, 1)

Page = str | tuple[str, int] | Response


def register(app: Flask, get_db: Callable[[], sqlite3.Connection]) -> None:
    def accounts_page(error: str | None = None, form: dict[str, str] | None = None) -> str:
        accounts = get_db().execute("SELECT id, name, bank FROM accounts ORDER BY name").fetchall()
        return render_template("accounts.html", accounts=accounts, form=form or {}, error=error)

    @app.get("/accounts")
    def accounts() -> str:
        return accounts_page()

    @app.post("/accounts")
    def create_account() -> Page:
        form = {key: request.form.get(key, "").strip() for key in ("name", "bank")}
        error = None
        if not form["name"] or not form["bank"]:
            error = "Escribe el nombre de la cuenta y el banco."
        elif max(map(len, form.values())) > MAX_FIELD_LENGTH:
            error = f"Usa como máximo {MAX_FIELD_LENGTH} caracteres."
        else:
            try:
                get_db().execute(
                    "INSERT INTO accounts (name, bank) VALUES (?, ?)", (form["name"], form["bank"])
                )
            except sqlite3.IntegrityError:
                error = "Ya tienes una cuenta con ese nombre."
        if error:
            return accounts_page(error, form), 422
        return redirect(url_for("accounts"), 303)

    @app.post("/accounts/<int:account_id>/delete")
    def delete_account(account_id: int) -> Page:
        try:
            deleted = get_db().execute("DELETE FROM accounts WHERE id = ?", (account_id,)).rowcount
        except sqlite3.IntegrityError:
            return accounts_page(
                "Esta cuenta tiene movimientos. Para eliminarla, deshaz antes sus importaciones."
            ), 409
        if not deleted:
            abort(404)
        return redirect(url_for("accounts"), 303)

    def account_page(account_id: int, error: str | None = None) -> str:
        connection = get_db()
        account = connection.execute(
            "SELECT id, name, bank FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if account is None:
            abort(404)
        balance = read_balance(connection, account_id)
        chart = balance and make_chart(balance)
        return render_template(
            "account.html",
            account=account,
            balance=balance,
            chart=chart,
            size=(CHART_WIDTH, CHART_HEIGHT),
            points=[
                (dates.format_date(day), format_amount(cents))
                for day, cents in (chart.points if chart else [])
            ],
            started=dates.format_date(balance.days[0][0]) if balance else None,
            incomplete=balance is None and _has_transactions(connection, account_id),
            months=month_ends(balance, month_rule(connection)) if balance else [],
            today=dates.today().isoformat(),
            form=request.form,
            error=error,
        )

    @app.get("/accounts/<int:account_id>")
    def account_detail(account_id: int) -> str:
        return account_page(account_id)

    @app.post("/accounts/<int:account_id>/balance")
    def save_balance(account_id: int) -> Page:
        """Save the balance that the user sees in the bank at the end of a day."""
        try:
            cents = parse_typed_amount(request.form.get("balance", ""))
        except AmountError:
            return account_page(account_id, "Escribe el saldo, por ejemplo 1.234,56."), 422
        if abs(cents) > MAX_BALANCE_CENTS:
            return account_page(account_id, "El saldo es demasiado grande."), 422
        try:
            day = date.fromisoformat(request.form.get("on", ""))
        except ValueError:
            return account_page(account_id, "Elige el día del saldo."), 422
        if not FIRST_DATE <= day <= dates.today():
            return account_page(account_id, "Elige un día que no sea futuro."), 422
        changed = get_db().execute(
            "UPDATE accounts SET known_balance_cents = ?, known_balance_on = ? WHERE id = ?",
            (cents, day.isoformat(), account_id),
        )
        if not changed.rowcount:
            abort(404)
        return redirect(url_for("account_detail", account_id=account_id), 303)

    def settings_page(error: str | None = None) -> str:
        rule = month_rule(get_db())
        month = rule.month_of(dates.today())
        return render_template(
            "settings.html",
            start_day=rule.start_day,
            days=range(1, MAX_START_DAY + 1),
            month=month,
            first=rule.first_day(month),
            last=rule.last_day(month),
            error=error,
        )

    @app.get("/settings")
    def settings() -> str:
        return settings_page()

    @app.post("/settings")
    def save_settings() -> Page:
        day = request.form.get("month_start", type=int)
        if day is None or not 1 <= day <= MAX_START_DAY:
            return settings_page("Elige un día de la lista."), 422
        save_month_start(get_db(), day)
        return redirect(url_for("settings"), 303)


def _has_transactions(connection: sqlite3.Connection, account_id: int) -> bool:
    row = connection.execute(
        "SELECT EXISTS (SELECT 1 FROM transactions WHERE account_id = ?)", (account_id,)
    ).fetchone()
    return bool(row[0])
