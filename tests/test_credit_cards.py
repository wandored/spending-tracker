import sqlite3
import unittest
from pathlib import Path

import yaml

from utils.category_manager import CategoryManager
from utils.metrics import FinancialReportService


class CreditCardReportTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, account_name TEXT, account_type TEXT DEFAULT 'checking');
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY, account_id INTEGER, transaction_date TEXT,
                description TEXT, transaction_type TEXT, amount REAL, category TEXT
            );
            INSERT INTO accounts (id, account_name) VALUES
                (1, 'BP Card'), (2, 'Citi Card'), (3, 'AMEX'), (4, 'Checking');
                UPDATE accounts SET account_type = 'credit' WHERE id IN (1, 2, 3);
        """)
        self.today = self.conn.execute("SELECT date('now')").fetchone()[0]
        self.service = FinancialReportService(":memory:")
        rules_path = Path(__file__).resolve().parents[1] / "examples/credit_card_categories.yaml"
        with rules_path.open() as file:
            self.categories = CategoryManager(":memory:", yaml.safe_load(file)["categories"])

    def add_transaction(self, account, description, kind, amount, category="Misc", day=None):
        self.conn.execute(
            """INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type, amount, category)
                VALUES (?, ?, ?, ?, ?, ?)""",
            (account, day or self.today, description, kind, amount, category),
        )

    def report(self):
        return {card["account_name"]: card["monthly"]
                for card in self.service._credit_card_report(self.conn)}

    def test_payments_transfers_and_refunds_contribute_to_net_change(self):
        self.add_transaction(1, "Purchase", "debit", 100)
        self.add_transaction(1, "Payment", "credit", 150, "Transfer")
        self.add_transaction(1, "Refund", "credit", 10, None)
        row = self.report()["BP Card"][0]
        self.assertEqual((row["credits"], row["debits"], row["net_change"]), (160, 100, -60))

    def test_interest_fees_and_reversals_exclude_merchant_purchases(self):
        for account, description, kind, amount in (
            (3, "Interest Charge on Purchases", "debit", 20),
            (3, "Interest Charge on Promotional Balances", "credit", 2),
            (3, "LATE FEE", "debit", 10),
            (3, "RETURN PAYMENT FEE", "credit", 3),
            (3, "THE COFFEE MILL", "debit", 5),
            (3, "TN SERV FEE CCU TUITION", "debit", 6),
            (2, "INTEREST CHARGED TO BALTRNOFFER", "debit", 12),
            (2, "BALANCE TRANSFER FEE", "debit", 8),
            (2, "MEMBERSHIP FEE MAR 26-FEB 27", "debit", 9),
        ):
            self.add_transaction(account, description, kind, amount,
                                 self.categories.get_category(description))
        report = self.report()
        self.assertEqual((report["AMEX"][0]["interest"], report["AMEX"][0]["fees"]), (18, 7))
        self.assertEqual((report["Citi Card"][0]["interest"], report["Citi Card"][0]["fees"]), (12, 17))
        self.assertEqual(report["All Cards"][0]["interest"], 30)
        self.assertEqual(report["All Cards"][0]["fees"], 24)

    def test_report_uses_assigned_categories(self):
        self.add_transaction(1, "Custom issuer charge", "debit", 5, "Fees")
        self.add_transaction(1, "Custom finance charge", "debit", 15, "Interest")
        self.add_transaction(1, "LATE FEE", "debit", 9, "Misc")
        row = self.report()["BP Card"][0]
        self.assertEqual((row["interest"], row["fees"]), (15, 5))

    def test_calendar_window_and_totals_exclude_other_accounts(self):
        oldest, outside, previous, future = self.conn.execute("""
            SELECT date('now', 'start of month', '-11 months'),
                date('now', 'start of month', '-11 months', '-1 day'),
                date('now', 'start of month', '-1 day'), date('now', '+1 day')
        """).fetchone()
        self.add_transaction(1, "Old purchase", "debit", 11, day=oldest)
        self.add_transaction(1, "Outside window", "debit", 999, day=outside)
        self.add_transaction(1, "Future purchase", "debit", 999, day=future)
        self.add_transaction(1, "Last month", "debit", 7, day=previous)
        self.add_transaction(2, "Purchase", "debit", 20)
        self.add_transaction(3, "Payment", "credit", 30, "Transfer")
        self.add_transaction(4, "INTEREST CHARGE", "debit", 999)
        report = self.report()
        self.assertEqual(len(report["All Cards"]), 12)
        self.assertEqual(report["BP Card"][-1]["debits"], 11)
        self.assertEqual(report["BP Card"][1]["debits"], 7)
        for index, total in enumerate(report["All Cards"]):
            for field in ("interest", "fees", "credits", "debits", "net_change"):
                self.assertEqual(total[field], sum(report[name][index][field]
                                 for name in ("BP Card", "Citi Card", "AMEX")))
        self.assertEqual(sum(row["debits"] for row in report["All Cards"]), 38)

    def test_empty_or_missing_card_accounts_show_twelve_zero_months(self):
        for rows in self.report().values():
            self.assertEqual(len(rows), 12)
            self.assertTrue(all(row["net_change"] == 0 for row in rows))
        self.conn.execute("DELETE FROM accounts WHERE id = 1")
        self.assertNotIn("BP Card", self.report())

    def test_monthly_balance_is_unknown_without_statement_table(self):
        self.assertTrue(all(row["total_balance"] is None
                            for row in self.report()["All Cards"]))


if __name__ == "__main__":
    unittest.main()
