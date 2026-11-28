from datetime import date
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
import hashlib
import sqlite3


STATEMENT_DAYS = {"amex": 2, "citi card": 21, "bp card": 26}


def credit_card_accounts(conn):
    return [dict(id=row[0], account_name=row[1],
                 statement_day=STATEMENT_DAYS.get(row[1].casefold()))
            for row in conn.execute("""
                SELECT id, account_name FROM accounts
                WHERE LOWER(TRIM(account_type)) = 'credit'
                ORDER BY account_name
            """)]


def statement_date_warning(account_name, statement_date):
    try:
        selected_date = date.fromisoformat(statement_date)
    except (ValueError, TypeError):
        return None  # The save validation reports malformed dates.
    standard_day = STATEMENT_DAYS.get(account_name.casefold())
    if standard_day is not None and selected_date.day != standard_day:
        return (f"{account_name} normally closes on day {standard_day} of each month. "
                f"You selected {statement_date}. Save this date anyway "
                "(for example, a weekend adjustment)?")
    return None


def interest_hash(account_id, statement_date):
    return hashlib.sha256(
        f"monthly-statement-interest:{account_id}:{statement_date}".encode()
    ).hexdigest()


def money(value, label, allow_negative=False):
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or abs(amount) > Decimal("999999999.99"):
            raise ValueError(f"{label} must be a finite amount under $1 billion.")
        if amount != amount.quantize(Decimal("0.01")):
            raise ValueError(f"{label} must have at most two decimal places.")
        if amount < 0 and not allow_negative:
            raise ValueError(f"{label} cannot be negative.")
        return str(amount.quantize(Decimal("0.01")))
    except InvalidOperation:
        raise ValueError(f"Enter a valid {label.lower()}.") from None


class MonthlyStatementService:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()

    @contextmanager
    def _connect(self):
        # Require an existing tracker database; do not silently create an empty one.
        with closing(sqlite3.connect(self.db_path.as_uri() + "?mode=rw", uri=True)) as conn:
            with conn:
                yield conn

    def get_accounts(self):
        with self._connect() as conn:
            return credit_card_accounts(conn)

    def get_statement(self, account_id, statement_date):
        with self._connect() as conn:
            if not conn.execute("""SELECT 1 FROM sqlite_master
                    WHERE type = 'table' AND name = 'monthly_statements'""").fetchone():
                return None
            conn.row_factory = sqlite3.Row
            row = conn.execute("""SELECT ending_balance, interest_expense
                FROM monthly_statements WHERE account_id = ? AND statement_date = ?""",
                (account_id, statement_date)).fetchone()
            return dict(row) if row else None

    def get_missing_statements(self, today=None):
        today = today or date.today()
        entered_accounts = set()
        with self._connect() as conn:
            if conn.execute("""SELECT 1 FROM sqlite_master
                    WHERE type = 'table' AND name = 'monthly_statements'""").fetchone():
                entered_accounts = {row[0] for row in conn.execute("""
                    SELECT DISTINCT account_id FROM monthly_statements
                    WHERE statement_date >= ? AND statement_date <= ?
                """, (today.replace(day=1).isoformat(), today.isoformat()))}
        missing = []
        scheduled_accounts = [account for account in self.get_accounts()
                              if account["statement_day"] is not None]
        for account in sorted(scheduled_accounts, key=lambda account: account["statement_day"]):
            if today.day > account["statement_day"] and account["id"] not in entered_accounts:
                missing.append({
                    **account,
                    "expected_date": today.replace(day=account["statement_day"]).isoformat(),
                })
        return missing

    def save(self, account_id, statement_date, ending_balance, interest_expense=None):
        try:
            parsed_date = date.fromisoformat(statement_date)
            if parsed_date.isoformat() != statement_date:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("Enter the statement date as YYYY-MM-DD.") from None
        if parsed_date > date.today():
            raise ValueError("Statement date cannot be in the future.")
        balance = money(ending_balance, "Ending balance", allow_negative=True)
        with self._connect() as conn:
            account = conn.execute(
                """SELECT account_name FROM accounts
                   WHERE id = ? AND LOWER(TRIM(account_type)) = 'credit'""", (account_id,)
            ).fetchone()
            if not account:
                raise ValueError("Select a credit card account.")
            is_bp = account[0].casefold() == "bp card"
            if not is_bp and interest_expense not in (None, ""):
                raise ValueError("Manual interest is only available for BP Card.")
            interest = money(interest_expense, "Interest expense") if is_bp else None
            conn.execute("""
                CREATE TABLE IF NOT EXISTS monthly_statements (
                    id INTEGER PRIMARY KEY,
                    account_id INTEGER NOT NULL REFERENCES accounts(id),
                    statement_date TEXT NOT NULL,
                    ending_balance NUMERIC NOT NULL,
                    interest_expense NUMERIC,
                    UNIQUE(account_id, statement_date)
                )
            """)
            conn.execute("""
                INSERT INTO monthly_statements
                    (account_id, statement_date, ending_balance, interest_expense)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(account_id, statement_date) DO UPDATE SET
                    ending_balance = excluded.ending_balance,
                    interest_expense = excluded.interest_expense
            """, (account_id, statement_date, balance, interest))
            if is_bp:
                imported_hash = interest_hash(account_id, statement_date)
                existing = conn.execute(
                    "SELECT id FROM transactions WHERE imported_hash = ?", (imported_hash,)
                ).fetchone()
                if Decimal(interest) > 0 or existing:
                    description = "Interest Charge - Monthly Statement"
                    conn.execute("""
                        INSERT INTO transactions (account_id, transaction_date,
                            description, raw_description, transaction_type,
                            amount, balance, category, imported_hash)
                        VALUES (?, ?, ?, ?, 'debit', ?, NULL, 'Interest', ?)
                        ON CONFLICT(imported_hash) DO UPDATE SET
                            amount = excluded.amount, category = excluded.category
                    """, (account_id, statement_date, description, description,
                          interest, imported_hash))

    def delete(self, account_id, statement_date):
        with self._connect() as conn:
            if not conn.execute("""SELECT 1 FROM sqlite_master
                    WHERE type = 'table' AND name = 'monthly_statements'""").fetchone():
                raise ValueError("No saved statement for this card and date.")
            statement = conn.execute("""
                SELECT s.id, a.account_name
                FROM monthly_statements s JOIN accounts a ON a.id = s.account_id
                WHERE s.account_id = ? AND s.statement_date = ?
                    AND LOWER(TRIM(a.account_type)) = 'credit'
            """, (account_id, statement_date)).fetchone()
            if not statement:
                raise ValueError("No saved statement for this card and date.")
            if statement[1].casefold() == "bp card":
                conn.execute("""DELETE FROM transactions
                    WHERE imported_hash = ? AND account_id = ? AND transaction_date = ?""",
                    (interest_hash(account_id, statement_date), account_id, statement_date))
            conn.execute("DELETE FROM monthly_statements WHERE id = ?", (statement[0],))


def latest_statements(conn):
    # Older databases have no statements until the first manual entry is saved.
    if not conn.execute("""SELECT 1 FROM sqlite_master
                           WHERE type = 'table' AND name = 'monthly_statements'""").fetchone():
        return []
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute("""
        WITH ranked AS (
            SELECT s.account_id, a.account_name, s.statement_date, s.ending_balance,
                ROW_NUMBER() OVER (
                    PARTITION BY s.account_id ORDER BY s.statement_date DESC
                ) AS rn
            FROM monthly_statements s JOIN accounts a ON a.id = s.account_id
        )
        SELECT account_id, account_name, statement_date, ending_balance
        FROM ranked WHERE rn = 1 ORDER BY account_name
    """)]
