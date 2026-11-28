from dataclasses import dataclass
from contextlib import closing
import sqlite3

from utils.monthly_statements import credit_card_accounts, latest_statements


@dataclass
class FinancialSummary:
    current_week_expense: float
    current_monthly_expense: float
    current_year_expense: float
    last_12_month_expense: float
    avg_monthly_income: float
    avg_monthly_expense: float
    month_net: float
    quarter_net: float
    year_net: float
    trailing_12_month_net: float


class FinancialReportService:
    def __init__(self, db_path: str):
        self.db_path = db_path

    def _query(self, conn, sql: str):
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql)]

    def _scalar(self, conn, sql: str):
        result = conn.execute(sql).fetchone()[0]
        return round(result or 0, 2)

    def _credit_card_report(self, conn):
        monthly = self._query(
            conn,
            """
            WITH RECURSIVE months(month) AS (
                SELECT date('now', 'start of month', '-11 months')
                UNION ALL
                SELECT date(month, '+1 month') FROM months
                WHERE month < date('now', 'start of month')
            ), cards AS (
                SELECT id AS account_id, account_name FROM accounts
                WHERE LOWER(TRIM(account_type)) = 'credit'
            ), charges AS (
                SELECT t.*, a.account_name
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
            ), monthly_activity AS (
            SELECT cards.account_id, cards.account_name, strftime('%Y-%m', months.month) AS month,
                ROUND(COALESCE(SUM(CASE WHEN t.category = 'Interest'
                    THEN CASE WHEN t.transaction_type = 'debit' THEN t.amount
                        ELSE -t.amount END ELSE 0 END), 0), 2) AS interest,
                ROUND(COALESCE(SUM(CASE WHEN t.category = 'Fees'
                    THEN CASE WHEN t.transaction_type = 'debit' THEN t.amount
                        ELSE -t.amount END ELSE 0 END), 0), 2) AS fees,
                ROUND(COALESCE(SUM(CASE WHEN t.transaction_type = 'credit'
                    THEN t.amount ELSE 0 END), 0), 2) AS credits,
                ROUND(COALESCE(SUM(CASE WHEN t.transaction_type = 'debit'
                    THEN t.amount ELSE 0 END), 0), 2) AS debits,
                ROUND(COALESCE(SUM(CASE WHEN t.transaction_type = 'debit'
                    THEN t.amount WHEN t.transaction_type = 'credit'
                    THEN -t.amount ELSE 0 END), 0), 2) AS net_change
            FROM cards CROSS JOIN months
            LEFT JOIN charges t ON t.account_id = cards.account_id
                AND t.transaction_date >= months.month
                AND t.transaction_date < date(months.month, '+1 month')
                AND t.transaction_date <= date('now')
            GROUP BY cards.account_id, cards.account_name, months.month
            )
            SELECT * FROM monthly_activity
            ORDER BY month DESC, account_name
            """,
        )
        cards = []
        fields = ("interest", "fees", "credits", "debits", "net_change")
        for account in credit_card_accounts(conn):
            rows = [row for row in monthly if row["account_id"] == account["id"]]
            cards.append({"account_name": account["account_name"], "monthly": rows})

        totals = []
        for month in dict.fromkeys(row["month"] for row in monthly):
            rows = [row for row in monthly if row["month"] == month]
            totals.append({
                "month": month,
                **{field: round(sum(row[field] for row in rows), 2) for field in fields},
            })
        monthly_balances = self._monthly_card_balances(conn, [row["month"] for row in totals])
        for row in totals:
            row["total_balance"] = monthly_balances[row["month"]]
        cards.append({"account_name": "All Cards", "monthly": totals})
        return cards

    def _monthly_card_balances(self, conn, months):
        balances = dict.fromkeys(months)
        card_count = len(credit_card_accounts(conn))
        if not card_count:
            return balances
        if not conn.execute("""SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'monthly_statements'""").fetchone():
            return balances
        for month in months:
            cutoff = conn.execute("""SELECT MIN(
                date(? || '-01', '+1 month', '-1 day'), date('now'))""", (month,)).fetchone()[0]
            count, total = conn.execute("""
                WITH latest AS (
                    SELECT s.*, ROW_NUMBER() OVER (
                        PARTITION BY s.account_id ORDER BY s.statement_date DESC
                    ) AS rn
                    FROM monthly_statements s
                    WHERE s.statement_date <= ?
                ), card_balances AS (
                    SELECT s.ending_balance + COALESCE((
                        SELECT SUM(CASE WHEN t.transaction_type = 'debit' THEN t.amount
                            WHEN t.transaction_type = 'credit' THEN -t.amount ELSE 0 END)
                        FROM transactions t
                        WHERE t.account_id = s.account_id
                            AND t.transaction_date > s.statement_date
                            AND t.transaction_date <= ?
                    ), 0) AS balance
                    FROM latest s JOIN accounts a ON a.id = s.account_id
                    WHERE s.rn = 1 AND LOWER(TRIM(a.account_type)) = 'credit'
                )
                SELECT COUNT(*), ROUND(SUM(balance), 2) FROM card_balances
            """, (cutoff, cutoff)).fetchone()
            if count == card_count:
                balances[month] = total
        return balances

    def get_report_data(self):

        with closing(sqlite3.connect(self.db_path)) as conn:
            credit_cards = self._credit_card_report(conn)
            statements = latest_statements(conn)
            for card in credit_cards[:-1]:
                statement = next((row for row in statements
                                  if row["account_name"].casefold() == card["account_name"].casefold()), None)
                card["statement_balance"] = statement["ending_balance"] if statement else None
                card["statement_date"] = statement["statement_date"] if statement else None
            latest_checking_date = conn.execute(
                """
                SELECT MAX(t.transaction_date)
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                WHERE a.account_name COLLATE NOCASE IN (?, ?)
                """,
                ("CapitalOne Checking", "Capital One Checking"),
            ).fetchone()[0]

            # -------------------------
            # Summary Metrics
            # -------------------------

            summary = FinancialSummary(
                current_week_expense=self._scalar(
                    conn,
                    """
                    SELECT COALESCE(SUM(amount), 0)
                    FROM transactions
                    WHERE transaction_type = 'debit'
                      AND category <> 'Transfer'
                      AND transaction_date >= date('now', '-6 days', 'weekday 1')
                      AND transaction_date < date('now', '+1 day', 'weekday 1')
                    """,
                ),
                current_monthly_expense=self._scalar(
                    conn,
                    """
                    SELECT COALESCE(SUM(amount), 0)
                    FROM transactions
                    WHERE transaction_type = 'debit'
                      AND category <> 'Transfer'
                      AND strftime('%Y-%m', transaction_date) = strftime('%Y-%m', 'now')
                    """,
                ),
                current_year_expense=self._scalar(
                    conn,
                    """
                    SELECT COALESCE(SUM(amount), 0)
                    FROM transactions
                    WHERE transaction_type = 'debit'
                      AND category <> 'Transfer'
                      AND strftime('%Y', transaction_date) = strftime('%Y', 'now')
                    """,
                ),
                last_12_month_expense=self._scalar(
                    conn,
                    """
                    SELECT COALESCE(SUM(amount), 0)
                    FROM transactions
                    WHERE transaction_type = 'debit'
                      AND category <> 'Transfer'
                      AND transaction_date >= date('now', '-12 months')
                    """,
                ),
                avg_monthly_income=self._scalar(
                    conn,
                    """
                    WITH monthly_income AS (
                        SELECT
                            strftime('%Y-%m', transaction_date) AS month,
                            SUM(amount) AS income
                        FROM transactions
                        WHERE transaction_type = 'credit'
                          AND category <> 'Transfer'
                        GROUP BY month
                    )
                    SELECT AVG(income)
                    FROM monthly_income
                    """,
                ),
                avg_monthly_expense=self._scalar(
                    conn,
                    """
                    WITH monthly_expense AS (
                        SELECT
                            strftime('%Y-%m', transaction_date) AS month,
                            SUM(amount) AS expense
                        FROM transactions
                        WHERE transaction_type = 'debit'
                          AND category <> 'Transfer'
                        GROUP BY month
                    )
                    SELECT AVG(expense)
                    FROM monthly_expense
                    """,
                ),
                month_net=self._scalar(
                    conn,
                    """
                    SELECT SUM(
                        CASE
                            WHEN transaction_type='credit'
                            THEN amount
                            ELSE -amount
                        END
                    )
                    FROM transactions
                    WHERE category <> 'Transfer'
                      AND strftime('%Y-%m', transaction_date)
                          = strftime('%Y-%m', 'now')
                    """,
                ),
                quarter_net=self._scalar(
                    conn,
                    """
                    WITH current_quarter AS (
                        SELECT
                            CAST(strftime('%Y', 'now') AS INTEGER) AS yr,
                            ((CAST(strftime('%m', 'now') AS INTEGER)-1)/3) AS qtr
                    )
                    SELECT SUM(
                        CASE
                            WHEN t.transaction_type='credit'
                            THEN t.amount
                            ELSE -t.amount
                        END
                    )
                    FROM transactions t
                    CROSS JOIN current_quarter cq
                    WHERE category <> 'Transfer'
                      AND CAST(strftime('%Y', t.transaction_date) AS INTEGER)=cq.yr
                      AND ((CAST(strftime('%m', t.transaction_date) AS INTEGER)-1)/3)=cq.qtr
                    """,
                ),
                year_net=self._scalar(
                    conn,
                    """
                    SELECT SUM(
                        CASE
                            WHEN transaction_type='credit'
                            THEN amount
                            ELSE -amount
                        END
                    )
                    FROM transactions
                    WHERE category <> 'Transfer'
                      AND strftime('%Y', transaction_date)
                          = strftime('%Y', 'now')
                    """,
                ),
                trailing_12_month_net=self._scalar(
                    conn,
                    """
                    SELECT SUM(
                        CASE
                            WHEN transaction_type='credit'
                            THEN amount
                            ELSE -amount
                        END
                    )
                    FROM transactions
                    WHERE category <> 'Transfer'
                      AND transaction_date >= date('now', '-12 months')
                    """,
                ),
            )

            # -------------------------
            # Monthly Trend Chart
            # -------------------------

            monthly_trend = self._query(
                conn,
                """
                WITH monthly_totals AS (
                    SELECT
                        strftime('%Y-%m', transaction_date) AS month,
                        SUM(
                            CASE
                                WHEN transaction_type='credit'
                                THEN amount
                                ELSE 0
                            END
                        ) AS income,
                        SUM(
                            CASE
                                WHEN transaction_type='debit'
                                THEN amount
                                ELSE 0
                            END
                        ) AS expense
                    FROM transactions
                    WHERE category <> 'Transfer'
                    GROUP BY month
                ),
                displayed_months AS (
                    SELECT * FROM monthly_totals
                    ORDER BY month DESC
                    LIMIT 12
                )
                SELECT
                    month,
                    ROUND(income, 2) AS income,
                    ROUND(expense, 2) AS expense,
                    ROUND(income - expense, 2) AS net,
                    ROUND((
                        SELECT SUM(history.income - history.expense) / 12.0
                        FROM monthly_totals history
                        WHERE history.month BETWEEN
                            strftime('%Y-%m', current.month || '-01', '-11 months')
                            AND current.month
                    ), 2) AS average_net_income,
                    ROUND((
                        SELECT SUM(history.expense) / 12.0
                        FROM monthly_totals history
                        WHERE history.month BETWEEN
                            strftime('%Y-%m', current.month || '-01', '-11 months')
                            AND current.month
                    ), 2) AS average_monthly_expense
                FROM displayed_months current
                ORDER BY month
                """,
            )

            # -------------------------
            # Account Balances
            # -------------------------

            account_balances = self._query(
                conn,
                """
                WITH latest_balance AS (
                    SELECT
                        t.account_id,
                        a.account_name,
                        t.balance,
                        t.transaction_date,
                        ROW_NUMBER() OVER (
                            PARTITION BY t.account_id
                            ORDER BY t.transaction_date DESC, t.id DESC
                        ) AS rn
                    FROM transactions t
                    JOIN accounts a
                        ON a.id = t.account_id
                    WHERE t.balance IS NOT NULL
                        AND t.transaction_date <= date('now')
                )
                SELECT
                    account_id,
                    account_name,
                    balance,
                    transaction_date
                FROM latest_balance
                WHERE rn = 1
                ORDER BY account_name
                """,
            )

            current_account_balances = self._current_account_balances(
                conn, statements, account_balances
            )

            # -------------------------
            # Top Descriptions
            # -------------------------

            top_descriptions = self._query(
                conn,
                """
                SELECT
                    description,
                    ROUND(SUM(amount), 2) AS total,
                    COUNT(*) AS count,
                    ROUND(SUM(amount)/COUNT(*), 2) AS transaction_average
                FROM transactions
                WHERE transaction_type='debit'
                  AND category <> 'Transfer'
                AND transaction_date >= date('now', '-12 months')
                GROUP BY description
                ORDER BY total DESC
                LIMIT 10
                """,
            )

            # -------------------------
            # Top Accounts
            # -------------------------

            top_accounts = self._query(
                conn,
                """
                SELECT
                    a.account_name,
                    ROUND(SUM(t.amount), 2) AS total,
                    COUNT(*) AS count,
                    ROUND(AVG(t.amount), 2) AS transaction_average
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                WHERE t.transaction_type='debit'
                  AND t.category <> 'Transfer'
                  AND t.transaction_date >= date('now', '-12 months')
                GROUP BY a.id, a.account_name
                ORDER BY total DESC, a.account_name
                """,
            )

            # -------------------------
            # Top Categories
            # -------------------------

            top_categories = self._query(
                conn,
                """
                SELECT
                    category,
                    ROUND(SUM(amount), 2) AS total,
                    COUNT(*) AS count,
                    ROUND(
                        SUM(amount) * 100.0 / 
                        (
                            SELECT SUM(amount) 
                            FROM transactions 
                            WHERE transaction_type='debit' 
                                AND category <> 'Transfer' 
                                AND transaction_date >= date('now', '-12 months')
                        ),
                        1
                    ) AS percentage_of_total
                FROM transactions
                WHERE transaction_type='debit'
                    AND category <> 'Transfer'
                    AND transaction_date >= date('now', '-12 months')
                GROUP BY category
                ORDER BY total DESC
                """,
            )

        return {
            "current_account_balances": current_account_balances,
            "credit_cards": credit_cards,
            "latest_checking_date": latest_checking_date,
            "summary": summary,
            "account_balances": account_balances,
            "monthly_trend": monthly_trend,
            "top_descriptions": top_descriptions,
            "top_accounts": top_accounts,
            "top_categories": top_categories,
        }

    def _current_account_balances(self, conn, statements, imported_balances):
        statements_by_account = {row["account_id"]: row for row in statements}
        imported_by_account = {row["account_id"]: row for row in imported_balances}
        accounts = self._query(conn, "SELECT id, account_name FROM accounts")
        balances = []
        for account in accounts:
            statement = statements_by_account.get(account["id"])
            imported = imported_by_account.get(account["id"])
            balance = None
            balance_date = None
            if statement:
                activity = conn.execute("""
                    SELECT COALESCE(SUM(CASE
                        WHEN transaction_type = 'debit' THEN amount
                        WHEN transaction_type = 'credit' THEN -amount
                        ELSE 0 END), 0), MAX(transaction_date)
                    FROM transactions
                    WHERE account_id = ? AND transaction_date > ?
                        AND transaction_date <= date('now')
                """, (account["id"], statement["statement_date"])).fetchone()
                balance = round(statement["ending_balance"] + activity[0], 2)
                balance_date = activity[1] or statement["statement_date"]
            elif imported:
                balance = imported["balance"]
                balance_date = imported["transaction_date"]
            balances.append({
                "account_name": account["account_name"],
                "balance": balance,
                "balance_date": balance_date,
            })

        def account_order(account):
            name = account["account_name"].casefold().replace(" ", "")
            rank = {"capitalonechecking": 0, "capitalonesavings": 1}.get(name, 2)
            return rank, account["account_name"].casefold()

        return sorted(balances, key=account_order)
