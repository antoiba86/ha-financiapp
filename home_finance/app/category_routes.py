"""Pages for the transactions, their categories, the rules and the transfers."""

import math
import sqlite3
from dataclasses import replace
from datetime import date
from typing import Any

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import categorise, dates, imports, matching
from .balances import read_balance
from .budgets import add_budgets, list_budgets
from .categorise import NORMAL, Target
from .context import get_db
from .importers.columns import normalise
from .merchants import CASH, TRANSFER, UNNAMED
from .periods import LAST_MONTHS, format_period, join_months, shift_month, split_months
from .recurring import find_recurring, list_rises, list_upcoming, recurring_ids
from .reports import (
    SPARK_HEIGHT,
    SPARK_WIDTH,
    TREND_MONTHS,
    compare,
    spark_path,
    spending_and_income,
    spending_by_category,
    spending_by_month,
)
from .settings import month_rule
from .tickets.store import count_to_review, list_items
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
MAX_MERCHANT_LENGTH = 100
MAX_PRODUCT_LENGTH = 200
MIN_RULE_LENGTH = 3
RECENT = 5
NEXT_CHARGES = 3
KINDS = {"expense": "Gastos", "income": "Ingresos"}
TYPES = {TRANSFER: "No cuenta", CASH: "Efectivo sacado"}

Page = str | tuple[str, int] | Response


def register(app: Flask) -> None:
    app.jinja_env.globals["type_names"] = TYPES
    app.jinja_env.globals["kinds"] = KINDS
    app.jinja_env.globals["last_months"] = list(LAST_MONTHS)
    app.jinja_env.filters["period"] = format_period
    app.jinja_env.filters["spark"] = spark_path
    app.get("/")(home)
    app.get("/transactions")(transactions)
    app.get("/transactions/edit")(edit_transactions)
    app.post("/transactions/edit")(change_transactions)
    app.get("/transactions/export")(export_transactions)
    app.get("/transactions/<int:transaction_id>")(transaction_detail)
    app.post("/transactions/<int:transaction_id>")(categorise_transaction)
    app.post("/transactions/<int:transaction_id>/name")(rename_transaction)
    app.post("/transactions/<int:transaction_id>/product")(save_product)
    app.get("/categories")(categories)
    app.post("/categories")(create_category)
    app.post("/categories/<int:category_id>")(update_category)
    app.post("/categories/<int:category_id>/delete")(delete_category)
    app.get("/rules")(rules)
    app.post("/rules")(create_rule)
    app.post("/rules/<int:rule_id>/delete")(delete_rule)
    app.get("/transfers")(transfers)
    app.post("/transfers/<int:out_id>/<int:in_id>")(answer_transfer)


def account_names() -> list[sqlite3.Row]:
    return get_db().execute("SELECT id, name FROM accounts ORDER BY name").fetchall()


def current_filters() -> Filters:
    connection = get_db()
    filters = read_filters(
        request.args,
        {account["id"] for account in account_names()},
        list_months(connection, month_rule(connection)),
        {category["id"] for category in categorise.list_categories(connection)},
        month_rule(connection),
        dates.today(),
    )
    if request.args.get("recurring") != "1":
        return filters
    return replace(filters, recurring=frozenset(all_recurring_ids()))


def all_recurring_ids() -> set[int]:
    return recurring_ids(find_recurring(get_db(), dates.today()))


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


def read_name() -> tuple[str | None, str | None]:
    """Return the name that the user wrote, or None, and what is wrong with it, or None."""
    name = " ".join(request.form.get("name", "").split())
    if not name:
        return None, None
    if not normalise(name):
        return None, "Escribe un nombre con letras o números."
    if len(name) > MAX_MERCHANT_LENGTH:
        return None, f"Usa como máximo {MAX_MERCHANT_LENGTH} caracteres en el nombre."
    return name, None


def home() -> str | Response:
    if "from" in request.args and "to" in request.args:
        return redirect(
            url_for("home", month=join_months(request.args["from"], request.args["to"])), 303
        )
    connection = get_db()
    accounts = connection.execute(
        "SELECT id, name, bank, (SELECT max(booked_on) FROM transactions "
        "WHERE account_id = accounts.id) AS last_on FROM accounts ORDER BY name"
    ).fetchall()
    balances = {row["id"]: read_balance(connection, row["id"]) for row in accounts}
    known = [balance.cents for balance in balances.values() if balance]
    total = sum(known) if known else None
    balance_data = {
        "accounts": accounts,
        "balances": balances,
        "total": total,
        "missing": [row["name"] for row in accounts if not balances[row["id"]]],
    }
    rule = month_rule(connection)
    months = list_months(connection, rule)
    if not months:
        return render_template("home.html", months=months, **balance_data)
    today = dates.today()
    this_month = rule.month_of(today)
    newest, oldest = max(months[0], this_month), months[-1]
    # The arrows can reach a month without transactions, so every month between is valid.
    reachable = [newest]
    while reachable[-1] > oldest:
        reachable.append(shift_month(reachable[-1], -1))
    period = request.args.get("month", "")
    chosen = split_months(period)
    if not (
        period in {*reachable, *list_years(months), *LAST_MONTHS}
        or (chosen and oldest <= chosen[0] and chosen[1] <= newest)
    ):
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
    if single:
        ends = shift_month(period, 1 - TREND_MONTHS), period
    else:
        ends = rule.month_of(date.fromisoformat(first)), rule.month_of(date.fromisoformat(last))
    charges = find_recurring(connection, today)
    states = matching.read_states(connection).values()
    newest_period = this_month if this_month in months else months[0]
    waiting = [state.cents for state in states if state.name == "waiting"]
    days_left = (date.fromisoformat(last) - today).days + 1 if period == this_month else None
    return render_template(
        "home.html",
        **balance_data,
        trend=spending_and_income(connection, *ends, rule, this_month),
        spark_size=(SPARK_WIDTH, SPARK_HEIGHT),
        months=months,
        years=list_years(months),
        this_month=this_month,
        reachable=reachable,
        ends=(max(ends[0], oldest), min(ends[1], newest)) if not single else (period, period),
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
        tickets=count_to_review(connection),
        to_link=sum(state.name in ("ask", "late") for state in states),
        waiting=waiting if period == newest_period else [],
        upcoming=list_upcoming(charges, today)[:NEXT_CHARGES] if period == this_month else [],
        rises=list_rises(charges, today),
    )


def transactions() -> str:
    connection = get_db()
    accounts = account_names()
    filters = current_filters()
    months = list_months(connection, month_rule(connection))
    totals = add_up(connection, filters)
    page, pages = current_page(totals.count)
    categories = categorise.list_categories(connection)
    names = {str(row["id"]): row["name"] for row in categories} | SPECIAL_CATEGORIES
    chosen = [
        f"«{filters.text}»" if filters.text else None,
        format_period(filters.month) if filters.month else None,
        names.get(filters.category or ""),
        {str(row["id"]): row["name"] for row in accounts}.get(filters.account or ""),
        None if filters.recurring is None else "Solo recurrentes",
    ]
    return render_template(
        "transactions.html",
        chosen=[name for name in chosen if name],
        accounts=accounts,
        months=months,
        years=list_years(months),
        categories=categories,
        special=SPECIAL_CATEGORIES,
        filters=filters,
        totals=totals,
        rows=list_page(connection, filters, page),
        repeated=all_recurring_ids() if filters.recurring is None else filters.recurring,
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
        name=request.form.get("name", ""),
        max_length=MAX_MERCHANT_LENGTH,
        back=_back_arguments(filters),
        error=error,
    )


def edit_transactions() -> str:
    return edit_page()


def change_transactions() -> Page:
    ids = request.form.getlist("id", type=int)
    if not ids:
        return edit_page("Marca al menos un movimiento."), 422
    name, error = read_name()
    if error:
        return edit_page(error), 422
    target = read_target()
    if target is None and request.form.get("target"):
        return edit_page("Elige una categoría."), 422
    if target is None and name is None:
        return edit_page("Elige una categoría o escribe un nombre."), 422
    changed = categorise.change_many(get_db(), ids, target, name)
    back = _back_arguments(current_filters())
    return redirect(url_for("transactions", changed=changed, **back), 303)


def export_transactions() -> Response:
    return Response(
        "\ufeff" + export_csv(get_db(), current_filters()),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="movimientos.csv"'},
    )


def transaction_page(
    transaction_id: int,
    error: str | None = None,
    name_error: str | None = None,
    product_error: str | None = None,
) -> str:
    row = find_transaction(get_db(), transaction_id)
    if row is None:
        abort(404)
    ticket_id = matching.find_ticket_id(get_db(), transaction_id)
    return render_template(
        "transaction.html",
        row=row,
        ticket_id=ticket_id,
        items=list_items(get_db(), ticket_id) if ticket_id else [],
        parts=row["raw_description"].split(" | "),
        categories=categorise.list_categories(get_db()),
        chosen=_target_value(row),
        back=_back_arguments(current_filters()),
        name=request.form.get("name", row["merchant"]),
        unnamed=row["bank_merchant"] in UNNAMED,
        unnamed_now=row["merchant"] in UNNAMED,
        charge=next(
            (
                charge
                for charge in find_recurring(get_db(), dates.today())
                if transaction_id in charge.ids
            ),
            None,
        ),
        max_length=MAX_MERCHANT_LENGTH,
        error=error,
        name_error=name_error,
        product=request.form.get("product", row["product"] or ""),
        max_product=MAX_PRODUCT_LENGTH,
        product_error=product_error,
    )


def transaction_detail(transaction_id: int) -> str:
    return transaction_page(transaction_id)


def categorise_transaction(transaction_id: int) -> Page:
    if find_transaction(get_db(), transaction_id) is None:
        abort(404)
    target = read_target()
    if target is None:
        return transaction_page(transaction_id, "Elige una categoría."), 422
    categorise.choose(get_db(), transaction_id, target, "all" in request.form)
    return redirect(url_for("transactions", **_back_arguments(current_filters())), 303)


def rename_transaction(transaction_id: int) -> Page:
    if find_transaction(get_db(), transaction_id) is None:
        abort(404)
    name, error = read_name()
    if name is None:
        return transaction_page(transaction_id, name_error=error or "Escribe un nombre."), 422
    categorise.rename(get_db(), transaction_id, name, "all" in request.form)
    back = _back_arguments(current_filters())
    return redirect(url_for("transaction_detail", transaction_id=transaction_id, **back), 303)


def save_product(transaction_id: int) -> Page:
    """Save what the user bought. An empty text removes it."""
    product = " ".join(request.form.get("product", "").split())
    if len(product) > MAX_PRODUCT_LENGTH:
        error = f"Usa como máximo {MAX_PRODUCT_LENGTH} caracteres."
        return transaction_page(transaction_id, product_error=error), 422
    changed = get_db().execute(
        "UPDATE transactions SET product = ? WHERE id = ?", (product or None, transaction_id)
    )
    if not changed.rowcount:
        abort(404)
    back = _back_arguments(current_filters())
    return redirect(url_for("transaction_detail", transaction_id=transaction_id, **back), 303)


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


def categories() -> str:
    return categories_page()


def create_category() -> Page:
    return save_category("INSERT INTO categories (name, kind) VALUES (?, ?)")


def update_category(category_id: int) -> Page:
    return save_category("UPDATE categories SET name = ?, kind = ? WHERE id = ?", category_id)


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
        name=request.form.get("name", ""),
        chosen=request.form.get("target"),
        max_length=MAX_MERCHANT_LENGTH,
        error=error,
    )


def rules() -> str:
    return rules_page()


def create_rule() -> Page:
    text = " ".join(request.form.get("text", "").split())
    target = read_target()
    if len(normalise(text)) < MIN_RULE_LENGTH:
        return rules_page(f"Escribe al menos {MIN_RULE_LENGTH} letras o números."), 422
    if len(text) > MAX_NAME_LENGTH:
        return rules_page(f"Usa como máximo {MAX_NAME_LENGTH} caracteres."), 422
    name, error = read_name()
    if error:
        return rules_page(error), 422
    if target == Target() or (target is None and (name is None or request.form.get("target"))):
        return rules_page("Elige una categoría o escribe un nombre."), 422
    categorise.add_rule(get_db(), text, target, name)
    return redirect(url_for("rules"), 303)


def delete_rule(rule_id: int) -> Response:
    if not categorise.delete_rule(get_db(), rule_id):
        abort(404)
    return redirect(url_for("rules"), 303)


def transfers() -> str:
    return render_template("transfers.html", pairs=categorise.suggest_transfers(get_db()))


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
