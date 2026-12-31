"""Choose the merchant, the type and the category of each transaction.

Order: the rules, the last choice of the user for that merchant, and what the bank says.
A transaction that the user changed by hand never changes again on its own.

The name works the same way: the one that the user wrote, a rule, and the one of the bank text.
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
    """A rule gives a name, a category or both. None means that it does not."""

    id: int
    match_type: str
    words: str
    target: Target | None
    name: str | None

    def matches(self, names: Iterable[str], description: str) -> bool:
        """The names and the description are in normal form."""
        if self.match_type == "merchant":
            return self.words in names
        return any(self.words in text for text in (*names, description))


def _target(row: sqlite3.Row) -> Target:
    return Target(row["type"], row["category_id"])


class Rules:
    """The rules of the user. The newest one wins, apart for the name and for the category."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._rules = [
            Rule(
                row["id"],
                row["match_type"],
                row["words"],
                _target(row) if row["sets_category"] else None,
                row["name"],
            )
            for row in connection.execute("SELECT * FROM rules ORDER BY id DESC")
        ]

    def name(self, bank_merchant: str, description: str) -> tuple[str, int | None]:
        """Return the name of a transaction and the rule that gives it."""
        names, text = (normalise(bank_merchant),), normalise(description)
        for rule in self._rules:
            if rule.name is not None and rule.matches(names, text):
                return rule.name, rule.id
        return bank_merchant, None

    def category(self, names: Iterable[str], description: str) -> Choice | None:
        names, text = {normalise(name) for name in names}, normalise(description)
        for rule in self._rules:
            if rule.target is not None and rule.matches(names, text):
                return Choice(rule.target, "rule", rule.id)
        return None


class Classifier:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._rules = Rules(connection)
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

    def by_rule(self, row: sqlite3.Row) -> Choice | None:
        """Rules for the name of the bank, for the one of a rule and for the own one all count."""
        ruled, _ = self._rules.name(row["bank_merchant"], row["raw_description"])
        names = (row["merchant"], row["bank_merchant"], ruled)
        return self._rules.category(names, row["raw_description"])

    def classify(self, row: sqlite3.Row) -> Choice:
        rule = self.by_rule(row)
        if rule is not None:
            return rule
        # Transactions without a name have nothing in common.
        if row["merchant"] in self._earlier and row["merchant"] not in UNNAMED:
            return Choice(self._earlier[row["merchant"]], "merchant")
        suggestion = _identify(row).suggestion
        if suggestion == CASH:
            return Choice(Target(CASH), "bank")
        if suggestion in self._categories:
            return Choice(Target(NORMAL, self._categories[suggestion]), "bank")
        return Choice()


def _identify(row: sqlite3.Row) -> Merchant:
    return identify(row["raw_description"], row["bank_type"], row["bank_name"], row["mcc"])


def _save(connection: sqlite3.Connection, changes: Iterable[tuple[int, Choice]]) -> None:
    connection.executemany(
        "UPDATE transactions SET type = ?, category_id = ?, category_source = ?, rule_id = ? "
        "WHERE id = ?",
        [
            (
                choice.target.type,
                choice.target.category_id,
                choice.source,
                choice.rule_id,
                transaction_id,
            )
            for transaction_id, choice in changes
        ],
    )


def _save_names(connection: sqlite3.Connection) -> None:
    """Give each transaction its name: the own one, the one of a rule or the one of the bank."""
    rules = Rules(connection)
    changes = []
    for row in connection.execute(
        "SELECT id, merchant, bank_merchant, own_name, name_rule_id, raw_description "
        "FROM transactions"
    ).fetchall():
        name, rule_id = rules.name(row["bank_merchant"], row["raw_description"])
        if row["own_name"] is not None:
            name, rule_id = row["own_name"], None
        if (name, rule_id) != (row["merchant"], row["name_rule_id"]):
            changes.append((name, rule_id, row["id"]))
    connection.executemany(
        "UPDATE transactions SET merchant = ?, name_rule_id = ? WHERE id = ?", changes
    )


def classify_new(connection: sqlite3.Connection) -> None:
    """Classify the transactions that have no merchant yet. Call it in a transaction.

    A choice of the user stays, and only its merchant changes. The names go first, because the
    classifier follows the choices for the same name.
    """
    rows = connection.execute("SELECT * FROM transactions WHERE merchant IS NULL").fetchall()
    if not rows:
        return
    connection.executemany(
        "UPDATE transactions SET bank_merchant = ? WHERE id = ?",
        [(_identify(row).name, row["id"]) for row in rows],
    )
    _save_names(connection)
    classifier = Classifier(connection)
    new = {row["id"] for row in rows if row["category_source"] != "user"}
    stored = connection.execute("SELECT * FROM transactions").fetchall()
    _save(connection, [(row["id"], classifier.classify(row)) for row in stored if row["id"] in new])


def apply_rules(connection: sqlite3.Connection) -> None:
    """Name and classify the stored transactions again after a rule changed.

    Call it in a transaction.
    """
    _save_names(connection)
    classifier = Classifier(connection)
    changes = []
    for row in connection.execute(
        "SELECT * FROM transactions WHERE category_source IS NOT 'user'"
    ).fetchall():
        rule = classifier.by_rule(row)
        if rule is not None:
            changes.append((row["id"], rule))
        elif row["category_source"] == "rule":
            changes.append((row["id"], classifier.classify(row)))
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
            _save(connection, [(transaction_id, Choice(target, "user"))])
            return
        # The user asked for all of them, so the choices made by hand follow the rule too.
        connection.execute(
            "UPDATE transactions SET category_source = 'rule' WHERE merchant = ?", (merchant,)
        )
        _store_rule(connection, "merchant", merchant, target=target)
        apply_rules(connection)


def rename(
    connection: sqlite3.Connection, transaction_id: int, name: str, whole_merchant: bool
) -> None:
    """Save the name that the user wrote, for one transaction or for all with its bank name."""
    with transaction(connection):
        row = connection.execute(
            "SELECT merchant, bank_merchant, raw_description FROM transactions WHERE id = ?",
            (transaction_id,),
        ).fetchone()
        bank_merchant = row["bank_merchant"]
        # A rule for a name that says nothing would rename transactions of other people.
        if not whole_merchant or bank_merchant in UNNAMED:
            ruled, _ = Rules(connection).name(bank_merchant, row["raw_description"])
            _write_names(connection, [transaction_id], None if name == ruled else name)
            return
        connection.execute(
            "UPDATE transactions SET own_name = NULL WHERE id = ? OR bank_merchant = ? "
            "AND own_name = ?",
            (transaction_id, bank_merchant, row["merchant"]),
        )
        target = _category_for_name(connection, row, name)
        _store_rule(connection, "merchant", bank_merchant, target=target, name=name)
        apply_rules(connection)


def _category_for_name(
    connection: sqlite3.Connection, row: sqlite3.Row, name: str
) -> Target | None:
    """Return the category that the rule for a new name must keep, or None.

    The rule becomes the newest one, so an old category in it would win. When the new name has a
    category, the transactions join it. If not, they keep the one that a rule gives them now.
    """
    joined = connection.execute(
        "SELECT type, category_id FROM rules "
        "WHERE match_type = 'merchant' AND words = ? AND sets_category",
        (normalise(name),),
    ).fetchone()
    if joined is not None:
        return _target(joined)
    names = (row["merchant"], row["bank_merchant"])
    now = Rules(connection).category(names, row["raw_description"])
    return now.target if now is not None else None


def _write_names(connection: sqlite3.Connection, ids: Iterable[int], name: str | None) -> None:
    connection.executemany(
        "UPDATE transactions SET own_name = ? WHERE id = ?", [(name, number) for number in ids]
    )
    _save_names(connection)


def change_many(
    connection: sqlite3.Connection, ids: Iterable[int], target: Target | None, name: str | None
) -> int:
    """Save a category, a name or both for some transactions. Return how many still exist."""
    with transaction(connection):
        stored = {row[0] for row in connection.execute("SELECT id FROM transactions")}
        chosen = stored.intersection(ids)
        if target is not None:
            _save(connection, [(number, Choice(target, "user")) for number in chosen])
        if name is not None:
            _write_names(connection, chosen, name)
    return len(chosen)


def add_rule(
    connection: sqlite3.Connection, text: str, target: Target | None, name: str | None = None
) -> None:
    with transaction(connection):
        _store_rule(connection, "contains", text, target=target, name=name)
        apply_rules(connection)


def _store_rule(
    connection: sqlite3.Connection,
    match_type: str,
    pattern: str,
    *,
    target: Target | None = None,
    name: str | None = None,
) -> None:
    """Add a rule as the newest one. It replaces the rule with the same words.

    What the new rule does not give, a name or a category, comes from the one that it replaces.
    """
    words = normalise(pattern)
    old = connection.execute(
        "DELETE FROM rules WHERE match_type = ? AND words = ? RETURNING *", (match_type, words)
    ).fetchone()
    if old is not None:
        name = name or old["name"]
        if target is None and old["sets_category"]:
            target = _target(old)
    stored = target or Target()
    connection.execute(
        "INSERT INTO rules (match_type, pattern, words, type, category_id, name, sets_category) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (match_type, pattern, words, stored.type, stored.category_id, name, target is not None),
    )


def delete_rule(connection: sqlite3.Connection, rule_id: int) -> bool:
    with transaction(connection):
        deleted = connection.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount
        apply_rules(connection)
    return bool(deleted)


def list_rules(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT rules.*, categories.name AS category, "
        "(SELECT count(*) FROM transactions WHERE rules.id IN (rule_id, name_rule_id)) AS used "
        "FROM rules LEFT JOIN categories ON categories.id = category_id ORDER BY rules.id DESC"
    ).fetchall()


def list_categories(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, name, kind, "
        "(SELECT count(*) FROM transactions WHERE category_id = categories.id) AS used "
        "FROM categories ORDER BY kind, key IS 'other', name COLLATE NOCASE"
    ).fetchall()


def delete_category(connection: sqlite3.Connection, category_id: int) -> bool:
    """Remove a category and the rules that only give it. Its transactions stay without one."""
    with transaction(connection):
        connection.execute(
            "UPDATE transactions SET category_id = NULL, category_source = NULL "
            "WHERE category_id = ?",
            (category_id,),
        )
        # A rule that also gives a name keeps the name.
        connection.execute(
            "UPDATE rules SET sets_category = 0, category_id = NULL "
            "WHERE category_id = ? AND name IS NOT NULL",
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
