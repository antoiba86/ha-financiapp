"""Choose the merchant, the type and the category of each transaction.

Order: the rules, the last choice of the user for that merchant, and what the bank says.
A transaction that the user changed by hand never changes again on its own.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from .db import transaction
from .importers.columns import normalise
from .merchants import CASH, UNNAMED, Merchant, identify

NORMAL = "normal"
MAX_TRANSFER_DAYS = 5
MAX_SUGGESTIONS = 50


@dataclass(frozen=True)
class Target:
    """What a transaction is: a transfer, cash, or spending or income of a category."""

    type: str = NORMAL
    category_id: int | None = None


@dataclass(frozen=True)
class Choice:
    target: Target = Target()
    source: str | None = None
    rule_id: int | None = None


@dataclass(frozen=True)
class Rule:
    id: int
    match_type: str
    words: str
    target: Target

    def matches(self, merchant: str, description: str) -> bool:
        if self.match_type == "merchant":
            return self.words == normalise(merchant)
        return self.words in normalise(merchant) or self.words in normalise(description)


def _target(row: sqlite3.Row) -> Target:
    return Target(row["type"], row["category_id"])


class Classifier:
    def __init__(self, connection: sqlite3.Connection) -> None:
        # The newest rule wins.
        self._rules = [
            Rule(row["id"], row["match_type"], row["words"], _target(row))
            for row in connection.execute("SELECT * FROM rules ORDER BY id DESC")
        ]
        self._categories = {
            row["key"]: row["id"]
            for row in connection.execute("SELECT id, key FROM categories WHERE key IS NOT NULL")
        }
        self._earlier = {
            row["merchant"]: _target(row)
            for row in connection.execute(
                "SELECT merchant, type, category_id FROM transactions "
                "WHERE category_source = 'user' ORDER BY booked_on, id"
            )
        }

    def by_rule(self, merchant: str, description: str) -> Choice | None:
        for rule in self._rules:
            if rule.matches(merchant, description):
                return Choice(rule.target, "rule", rule.id)
        return None

    def classify(self, merchant: Merchant, description: str) -> Choice:
        rule = self.by_rule(merchant.name, description)
        if rule is not None:
            return rule
        # Transactions without a name have nothing in common.
        if merchant.name in self._earlier and merchant.name not in UNNAMED:
            return Choice(self._earlier[merchant.name], "merchant")
        if merchant.suggestion == CASH:
            return Choice(Target(CASH), "bank")
        if merchant.suggestion in self._categories:
            return Choice(Target(NORMAL, self._categories[merchant.suggestion]), "bank")
        return Choice()


def _identify(row: sqlite3.Row) -> Merchant:
    return identify(row["raw_description"], row["bank_type"], row["bank_name"], row["mcc"])


def _save(connection: sqlite3.Connection, changes: Iterable[tuple[int, str, Choice]]) -> None:
    connection.executemany(
        "UPDATE transactions SET merchant = ?, type = ?, category_id = ?, category_source = ?, "
        "rule_id = ? WHERE id = ?",
        [
            (
                merchant,
                choice.target.type,
                choice.target.category_id,
                choice.source,
                choice.rule_id,
                transaction_id,
            )
            for transaction_id, merchant, choice in changes
        ],
    )


def classify_new(connection: sqlite3.Connection) -> None:
    """Classify the transactions that have no merchant yet. Call it in a transaction.

    A choice of the user stays, and only its merchant changes. These go first, because the
    classifier follows them.
    """
    rows = connection.execute("SELECT * FROM transactions WHERE merchant IS NULL").fetchall()
    chosen = [row for row in rows if row["category_source"] == "user"]
    _save(
        connection,
        [(row["id"], _identify(row).name, Choice(_target(row), "user")) for row in chosen],
    )
    classifier = Classifier(connection)
    changes = []
    for row in rows:
        if row["category_source"] == "user":
            continue
        merchant = _identify(row)
        choice = classifier.classify(merchant, row["raw_description"])
        changes.append((row["id"], merchant.name, choice))
    _save(connection, changes)


def apply_rules(connection: sqlite3.Connection) -> None:
    """Classify the stored transactions again after a rule changed. Call it in a transaction."""
    classifier = Classifier(connection)
    changes = []
    for row in connection.execute(
        "SELECT * FROM transactions WHERE category_source IS NOT 'user'"
    ).fetchall():
        rule = classifier.by_rule(row["merchant"], row["raw_description"])
        if rule is not None:
            changes.append((row["id"], row["merchant"], rule))
        elif row["category_source"] == "rule":
            merchant = Merchant(row["merchant"], _identify(row).suggestion)
            choice = classifier.classify(merchant, row["raw_description"])
            changes.append((row["id"], row["merchant"], choice))
    _save(connection, changes)


def choose(
    connection: sqlite3.Connection, transaction_id: int, target: Target, whole_merchant: bool
) -> None:
    """Save the choice of the user, for one transaction or for its merchant."""
    with transaction(connection):
        merchant: str = connection.execute(
            "SELECT merchant FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()[0]
        if not whole_merchant:
            _save(connection, [(transaction_id, merchant, Choice(target, "user"))])
            return
        # The user asked for all of them, so the choices made by hand follow the rule too.
        connection.execute(
            "UPDATE transactions SET category_source = 'rule' WHERE merchant = ?", (merchant,)
        )
        _store_rule(connection, "merchant", merchant, target)
        apply_rules(connection)


def choose_many(connection: sqlite3.Connection, ids: Iterable[int], target: Target) -> int:
    """Save the choice of the user for some transactions. Return how many still exist."""
    with transaction(connection):
        stored = dict(connection.execute("SELECT id, merchant FROM transactions").fetchall())
        chosen = [number for number in set(ids) if number in stored]
        _save(connection, [(number, stored[number], Choice(target, "user")) for number in chosen])
    return len(chosen)


def add_rule(connection: sqlite3.Connection, text: str, target: Target) -> None:
    with transaction(connection):
        _store_rule(connection, "contains", text, target)
        apply_rules(connection)


def _store_rule(
    connection: sqlite3.Connection, match_type: str, pattern: str, target: Target
) -> None:
    """Add a rule as the newest one. It replaces the rule with the same words."""
    words = normalise(pattern)
    connection.execute("DELETE FROM rules WHERE match_type = ? AND words = ?", (match_type, words))
    connection.execute(
        "INSERT INTO rules (match_type, pattern, words, type, category_id) VALUES (?, ?, ?, ?, ?)",
        (match_type, pattern, words, target.type, target.category_id),
    )


def delete_rule(connection: sqlite3.Connection, rule_id: int) -> bool:
    with transaction(connection):
        deleted = connection.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount
        apply_rules(connection)
    return bool(deleted)


def list_rules(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT rules.*, categories.name AS category, "
        "(SELECT count(*) FROM transactions WHERE rule_id = rules.id) AS used "
        "FROM rules LEFT JOIN categories ON categories.id = category_id ORDER BY rules.id DESC"
    ).fetchall()


def list_categories(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, name, kind, "
        "(SELECT count(*) FROM transactions WHERE category_id = categories.id) AS used "
        "FROM categories ORDER BY kind, key IS 'other', name COLLATE NOCASE"
    ).fetchall()


def delete_category(connection: sqlite3.Connection, category_id: int) -> bool:
    """Remove a category and its rules. Its transactions stay, without a category."""
    with transaction(connection):
        connection.execute(
            "UPDATE transactions SET category_id = NULL, category_source = NULL "
            "WHERE category_id = ?",
            (category_id,),
        )
        deleted = connection.execute("DELETE FROM categories WHERE id = ?", (category_id,)).rowcount
        apply_rules(connection)
    return bool(deleted)


def suggest_transfers(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return pairs of transactions that look like money moved between two accounts.

    Each transaction is in one pair at most, and the closest dates go first.
    """
    pairs = connection.execute(
        "SELECT source.id AS out_id, source.booked_on AS out_on, source.merchant AS out_name, "
        "source_account.name AS out_account, target.id AS in_id, target.booked_on AS in_on, "
        "target.merchant AS in_name, target_account.name AS in_account, target.amount_cents "
        "FROM transactions AS source "
        "JOIN transactions AS target ON target.amount_cents = -source.amount_cents "
        "AND target.account_id <> source.account_id "
        "AND target.booked_on BETWEEN date(source.booked_on, '-' || :days || ' days') "
        "AND date(source.booked_on, '+' || :days || ' days') "
        "JOIN accounts AS source_account ON source_account.id = source.account_id "
        "JOIN accounts AS target_account ON target_account.id = target.account_id "
        "WHERE source.amount_cents < 0 AND source.type <> 'cash' "
        "AND NOT (source.type = 'transfer' AND target.type = 'transfer') "
        "AND NOT (source.category_source IS 'user' AND source.type = 'normal') "
        "AND NOT (target.category_source IS 'user' AND target.type = 'normal') "
        "AND NOT EXISTS (SELECT 1 FROM refused_transfers "
        "WHERE out_id = source.id AND in_id = target.id) "
        "ORDER BY abs(julianday(target.booked_on) - julianday(source.booked_on)), "
        "source.booked_on DESC, source.id, target.id",
        {"days": MAX_TRANSFER_DAYS},
    )
    used: set[int] = set()
    chosen = []
    for pair in pairs:
        if pair["out_id"] not in used and pair["in_id"] not in used:
            used |= {pair["out_id"], pair["in_id"]}
            chosen.append(pair)
    return chosen[:MAX_SUGGESTIONS]


def answer_transfer(
    connection: sqlite3.Connection, out_id: int, in_id: int, accepted: bool
) -> bool:
    """Mark a suggested pair as a transfer, or never suggest it again."""
    with transaction(connection):
        pairs = {(pair["out_id"], pair["in_id"]) for pair in suggest_transfers(connection)}
        if (out_id, in_id) not in pairs:
            return False
        if accepted:
            connection.execute(
                "UPDATE transactions SET type = 'transfer', category_id = NULL, "
                "category_source = 'user', rule_id = NULL WHERE id IN (?, ?)",
                (out_id, in_id),
            )
        else:
            connection.execute("INSERT INTO refused_transfers VALUES (?, ?)", (out_id, in_id))
    return True
