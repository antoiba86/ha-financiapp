"""The page to write the monthly budgets."""

import sqlite3
from collections.abc import Callable

from flask import Flask, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import dates
from .budgets import average_spending, save_budgets
from .money import AmountError, format_amount, parse_typed_amount
from .settings import month_rule

MAX_BUDGET_CENTS = 10**9

Page = str | tuple[str, int] | Response


def register(app: Flask, get_db: Callable[[], sqlite3.Connection]) -> None:
    def expense_categories() -> list[sqlite3.Row]:
        return (
            get_db()
            .execute(
                "SELECT id, name, monthly_budget_cents FROM categories WHERE kind = 'expense' "
                "ORDER BY key IS 'other', name COLLATE NOCASE"
            )
            .fetchall()
        )

    def budgets_page(typed: dict[int, str] | None = None, wrong: list[str] | None = None) -> str:
        """Show the saved budgets, or what the user typed when it has an error."""
        rule = month_rule(get_db())
        categories = expense_categories()
        saved = {
            row["id"]: format_amount(row["monthly_budget_cents"]).split()[0]
            for row in categories
            if row["monthly_budget_cents"] is not None
        }
        return render_template(
            "budgets.html",
            categories=categories,
            values=saved | (typed or {}),
            wrong=wrong,
            total=sum(row["monthly_budget_cents"] or 0 for row in categories),
            averages=average_spending(get_db(), rule, rule.month_of(dates.today())),
        )

    @app.get("/budgets")
    def budgets() -> str:
        return budgets_page()

    @app.post("/budgets")
    def change_budgets() -> Page:
        """Save every budget or none. An empty one removes the budget."""
        typed, budgets, wrong = {}, {}, []
        for row in expense_categories():
            text = request.form.get(f"budget-{row['id']}")
            if text is None:
                # The category is new since the page was opened.
                continue
            typed[row["id"]] = text
            try:
                cents = parse_typed_amount(text) if text.strip() else None
            except AmountError:
                cents = 0
            if cents is None or 0 < cents <= MAX_BUDGET_CENTS:
                budgets[row["id"]] = cents
            else:
                wrong.append(row["name"])
        if wrong:
            return budgets_page(typed, wrong), 422
        save_budgets(get_db(), budgets)
        return redirect(url_for("home"), 303)
