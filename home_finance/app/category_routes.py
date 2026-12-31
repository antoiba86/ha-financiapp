"""Pages for the transactions, their categories, the rules and the transfers."""

import math
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import categorise, dates, imports
from .balances import read_balance
from .budgets import add_budgets, list_budgets
from .categorise import NORMAL, Target
from .importers.columns import normalise
from .merchants import CASH, TRANSFER
from .periods import LAST_MONTHS, format_period, shift_month
from .reports import compare, spending_by_category, spending_by_month
from .settings import month_rule
from .transactions import (
    PAGE_SIZE,
    SPECIAL_CATEGORIES,
    Filters,
    add_up,
    export_csv,
    find_transaction,
    list_months,
    list_page,
    list_years,
    read_filters,
)

MAX_NAME_LENGTH = 40
MIN_RULE_LENGTH = 3
RECENT = 5
KINDS = {"expense": "Gastos", "income": "Ingresos"}
TYPES = {TRANSFER: "No cuenta", CASH: "Efectivo sacado"}

Page = str | tuple[str, int] | Response


def register(app: Flask, get_db: Callable[[], sqlite3.Connection]) -> None:
    app.jinja_env.globals["type_names"] = TYPES
    app.jinja_env.globals["kinds"] = KINDS
    app.jinja_env.globals["last_months"] = list(LAST_MONTHS)
    app.jinja_env.filters["period"] = format_period

    def account_names() -> list[sqlite3.Row]:
        return get_db().execute("SELECT id, name FROM accounts ORDER BY name").fetchall()

    def current_filters() -> Filters:
        connection = get_db()
        return read_filters(
            request.args,
            {account["id"] for account in account_names()},
            list_months(connection, month_rule(connection)),
            {category["id"] for category in categorise.list_categories(connection)},
            month_rule(connection),
            dates.today(),
        )

    def current_page(count: int) -> tuple[int, int]:
        """Return the page to show and the number of pages."""
        pages = max(1, math.ceil(count / PAGE_SIZE))
        return min(max(1, request.args.get("page", 1, type=int)), pages), pages

    def read_target() -> Target | None:
        """Return what the form chose, or None if it is not valid."""
        value = request.form.get("target")
        if value == "none":
            return Target()
        if value in TYPES:
            return Target(value)
        ids = {str(row["id"]): row["id"] for row in categorise.list_categories(get_db())}
        return Target(NORMAL, ids[value]) if value in ids else None

    @app.get("/")
    def home() -> str:
        connection = get_db()
        accounts = connection.execute(
            "SELECT id, name, bank, (SELECT max(booked_on) FROM transactions "
            "WHERE account_id = accounts.id) AS last_on FROM accounts ORDER BY name"
        ).fetchall()
        balances = {row["id"]: read_balance(connection, row["id"]) for row in accounts}
        known = [balance.cents for balance in balances.values() if balance]
        total = sum(known) if len(known) == len(accounts) > 1 else None
        rule = month_rule(connection)
        months = list_months(connection, rule)
        if not months:
            return render_template(
                "home.html", accounts=accounts, balances=balances, total=total, months=months
            )
        today = dates.today()
        this_month = rule.month_of(today)
        newest, oldest = max(months[0], this_month), months[-1]
        # The arrows can reach a month without transactions, so every month between is valid.
        reachable = [newest]
        while reachable[-1] > oldest:
            reachable.append(shift_month(reachable[-1], -1))
        period = request.args.get("month", "")
        if period not in {*reachable, *list_years(months), *LAST_MONTHS}:
            period = this_month if this_month in months else months[0]
        first, last = rule.dates(period, today)
        filters = Filters(month=period, first=first, last=last)
        single = period in reachable
        totals = add_up(connection, filters)
        by_month = [] if single else spending_by_month(connection, filters, rule)
        by_category = spending_by_category(connection, filters)
        # A budget is for one month.
        spent = {bar.key: bar.cents for bar in by_category}
        budgets = list_budgets(connection, spent) if single else []
        days_left = (date.fromisoformat(last) - today).days + 1 if period == this_month else None
        return render_template(
            "home.html",
            accounts=accounts,
            balances=balances,
            total=total,
            months=months,
            years=list_years(months),
            period=period,
            days=(first, last) if rule.start_day != 1 else None,
            older=shift_month(period, -1) if single and period > oldest else None,
            newer=shift_month(period, 1) if single and period < newest else None,
            totals=totals,
            comparison=compare(connection, period, totals, rule, today),
            by_category=by_category,
            by_month=by_month,
            budgets=budgets,
            budget_total=add_budgets(budgets),
            days_left=days_left,
            rows=list_page(connection, filters, 1)[:RECENT],
            suggested=len(categorise.suggest_transfers(connection)),
            uncategorised=add_up(connection, replace(filters, category="none")).count,
            drafts=len(imports.list_drafts(connection)),
        )

    @app.get("/transactions")
    def transactions() -> str:
        connection = get_db()
        accounts = account_names()
        filters = current_filters()
        months = list_months(connection, month_rule(connection))
        totals = add_up(connection, filters)
        page, pages = current_page(totals.count)
        categories = categorise.list_categories(connection)
        names = {str(row["id"]): row["name"] for row in categories} | SPECIAL_CATEGORIES
        shown = [
            {str(row["id"]): row["name"] for row in accounts}.get(
                filters.account or "", "Todas las cuentas"
            ),
            format_period(filters.month) if filters.month else "Todas las fechas",
            names.get(filters.category or "", "Todas las categorías"),
        ]
        return render_template(
            "transactions.html",
            shown=shown,
            accounts=accounts,
            months=months,
            years=list_years(months),
            categories=categories,
            special=SPECIAL_CATEGORIES,
            filters=filters,
            totals=totals,
            rows=list_page(connection, filters, page),
            page=page,
            pages=pages,
            several=filters.account is None and len(accounts) > 1,
            suggested=len(categorise.suggest_transfers(connection)),
            changed=request.args.get("changed", 0, type=int),
        )

    def edit_page(error: str | None = None) -> str:
        connection = get_db()
        filters = current_filters()
        page, pages = current_page(add_up(connection, filters).count)
        return render_template(
            "edit_transactions.html",
            rows=list_page(connection, filters, page),
            page=page,
            pages=pages,
            several=filters.account is None and len(account_names()) > 1,
            categories=categorise.list_categories(connection),
            ticked=set(request.form.getlist("id", type=int)),
            chosen=request.form.get("target"),
            back=_back_arguments(filters),
            error=error,
        )

    @app.get("/transactions/edit")
    def edit_transactions() -> str:
        return edit_page()

    @app.post("/transactions/edit")
    def change_transactions() -> Page:
        ids = request.form.getlist("id", type=int)
        if not ids:
            return edit_page("Marca al menos un movimiento."), 422
        target = read_target()
        if target is None:
            return edit_page("Elige una categoría."), 422
        changed = categorise.choose_many(get_db(), ids, target)
        back = _back_arguments(current_filters())
        return redirect(url_for("transactions", changed=changed, **back), 303)

    @app.get("/transactions/export")
    def export_transactions() -> Response:
        return Response(
            "\ufeff" + export_csv(get_db(), current_filters()),
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="movimientos.csv"'},
        )

    def transaction_page(transaction_id: int, error: str | None = None) -> str:
        row = find_transaction(get_db(), transaction_id)
        if row is None:
            abort(404)
        return render_template(
            "transaction.html",
            row=row,
            parts=row["raw_description"].split(" | "),
            categories=categorise.list_categories(get_db()),
            chosen=_target_value(row),
            back=_back_arguments(current_filters()),
            error=error,
        )

    @app.get("/transactions/<int:transaction_id>")
    def transaction_detail(transaction_id: int) -> str:
        return transaction_page(transaction_id)

    @app.post("/transactions/<int:transaction_id>")
    def categorise_transaction(transaction_id: int) -> Page:
        if find_transaction(get_db(), transaction_id) is None:
            abort(404)
        target = read_target()
        if target is None:
            return transaction_page(transaction_id, "Elige una categoría."), 422
        categorise.choose(get_db(), transaction_id, target, "all" in request.form)
        return redirect(url_for("transactions", **_back_arguments(current_filters())), 303)

    def categories_page(error: str | None = None) -> str:
        return render_template(
            "categories.html", categories=categorise.list_categories(get_db()), error=error
        )

    def save_category(sql: str, *values: object) -> Page:
        """Run an INSERT or UPDATE with the name and the kind of the form."""
        name = " ".join(request.form.get("name", "").split())
        kind = request.form.get("kind")
        if not name:
            return categories_page("Escribe el nombre de la categoría."), 422
        if len(name) > MAX_NAME_LENGTH:
            return categories_page(f"Usa como máximo {MAX_NAME_LENGTH} caracteres."), 422
        if kind not in KINDS:
            return categories_page("Elige si es de gastos o de ingresos."), 422
        try:
            changed = get_db().execute(sql, (name, kind, *values)).rowcount
        except sqlite3.IntegrityError:
            return categories_page("Ya tienes una categoría con ese nombre."), 422
        if not changed:
            abort(404)
        return redirect(url_for("categories"), 303)

    @app.get("/categories")
    def categories() -> str:
        return categories_page()

    @app.post("/categories")
    def create_category() -> Page:
        return save_category("INSERT INTO categories (name, kind) VALUES (?, ?)")

    @app.post("/categories/<int:category_id>")
    def update_category(category_id: int) -> Page:
        return save_category("UPDATE categories SET name = ?, kind = ? WHERE id = ?", category_id)

    @app.post("/categories/<int:category_id>/delete")
    def delete_category(category_id: int) -> Response:
        if not categorise.delete_category(get_db(), category_id):
            abort(404)
        return redirect(url_for("categories"), 303)

    def rules_page(error: str | None = None) -> str:
        return render_template(
            "rules.html",
            rules=categorise.list_rules(get_db()),
            categories=categorise.list_categories(get_db()),
            text=request.form.get("text", ""),
            error=error,
        )

    @app.get("/rules")
    def rules() -> str:
        return rules_page()

    @app.post("/rules")
    def create_rule() -> Page:
        text = " ".join(request.form.get("text", "").split())
        target = read_target()
        if len(normalise(text)) < MIN_RULE_LENGTH:
            return rules_page(f"Escribe al menos {MIN_RULE_LENGTH} letras o números."), 422
        if len(text) > MAX_NAME_LENGTH:
            return rules_page(f"Usa como máximo {MAX_NAME_LENGTH} caracteres."), 422
        if target is None or target == Target():
            return rules_page("Elige una categoría."), 422
        categorise.add_rule(get_db(), text, target)
        return redirect(url_for("rules"), 303)

    @app.post("/rules/<int:rule_id>/delete")
    def delete_rule(rule_id: int) -> Response:
        if not categorise.delete_rule(get_db(), rule_id):
            abort(404)
        return redirect(url_for("rules"), 303)

    @app.get("/transfers")
    def transfers() -> str:
        return render_template("transfers.html", pairs=categorise.suggest_transfers(get_db()))

    @app.post("/transfers/<int:out_id>/<int:in_id>")
    def answer_transfer(out_id: int, in_id: int) -> Response:
        """A pair that is no longer suggested was answered on another tab, so nothing changes."""
        categorise.answer_transfer(get_db(), out_id, in_id, request.form.get("answer") == "yes")
        return redirect(url_for("transfers"), 303)


def _target_value(row: sqlite3.Row) -> str:
    if row["type"] != NORMAL:
        return str(row["type"])
    return "none" if row["category_id"] is None else str(row["category_id"])


def _back_arguments(filters: Filters) -> dict[str, Any]:
    """The list that the user came from."""
    page = request.args.get("page", type=int)
    return {**filters.arguments, **({"page": page} if page else {})}
