from datetime import date, timedelta
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from utils.metrics import FinancialReportService
from utils.monthly_statements import MonthlyStatementService, latest_statements, statement_date_warning


class MonthlyStatementTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "tracker.db"
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE accounts (id INTEGER PRIMARY KEY, account_name TEXT, account_type TEXT DEFAULT 'checking');
                INSERT INTO accounts (id, account_name) VALUES
                    (1, 'BP Card'), (2, 'Citi Card'), (3, 'AMEX'), (4, 'Checking');
                UPDATE accounts SET account_type = 'credit' WHERE id IN (1, 2, 3);
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL,
                    transaction_date TEXT NOT NULL, description TEXT NOT NULL,
                    transaction_type TEXT NOT NULL, amount NUMERIC NOT NULL,
                    balance NUMERIC, category TEXT NOT NULL DEFAULT 'Misc',
                    imported_hash TEXT UNIQUE, raw_description TEXT
                );
            """)
        self.service = MonthlyStatementService(self.path)
        self.today = date.today().isoformat()

    def rows(self, table):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]

    @contextmanager
    def dashboard_client(self):
        from web.app import app
        with patch('web.app.report_service', FinancialReportService(str(self.path))):
            with app.test_client() as client:
                yield client

    def statement_form(self, **changes):
        from web.app import statement_token
        return dict(account_id='1', statement_date=self.today, ending_balance='100.00',
                    interest_expense='10.00', statement_token=statement_token,
                    statement_date_confirmed='1') | changes

    def test_standard_statement_dates_and_weekend_adjustments(self):
        for name, day in (('AMEX', 2), ('Citi Card', 21), ('BP Card', 26)):
            self.assertIsNone(statement_date_warning(name, f'2020-01-{day:02d}'))
            warning = statement_date_warning(name, f'2020-01-{day + 1:02d}')
            self.assertIn(f'day {day}', warning)
            self.assertIn('weekend adjustment', warning)
        self.assertIsNone(statement_date_warning('AMEX', 'invalid'))

    def test_new_database_credit_account_is_available_without_code_changes(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""INSERT INTO accounts (id, account_name, account_type)
                            VALUES (5, 'New Card', 'credit')""")
        accounts = self.service.get_accounts()
        self.assertEqual(len(accounts), 4)
        new_card = next(account for account in accounts if account['id'] == 5)
        self.assertIsNone(new_card['statement_day'])
        self.assertIsNone(statement_date_warning('New Card', '2020-02-05'))
        report = FinancialReportService(str(self.path)).get_report_data()
        new_report = next(card for card in report['credit_cards'] if card['account_name'] == 'New Card')
        self.assertEqual(len(new_report['monthly']), 12)
        self.assertTrue(all(month['net_change'] == 0 for month in new_report['monthly']))
        self.service.save(5, '2020-02-05', '50')
        self.assertEqual(self.service.get_statement(5, '2020-02-05')['ending_balance'], 50)
        self.assertNotIn('New Card', [row['account_name'] for row in
                                     self.service.get_missing_statements(date(2020, 3, 28))])
        with self.dashboard_client() as client:
            html = client.get('/').get_data(as_text=True)
            self.assertIn('value="5" data-statement-day=""', html)
            self.assertIn('New Card', html)
        self.service.delete(5, '2020-02-05')
        self.assertIsNone(self.service.get_statement(5, '2020-02-05'))

    def test_monthly_balance_requires_statements_for_all_database_credit_accounts(self):
        self.service.save(1, '2020-01-26', '100', '0')
        self.service.save(2, '2020-01-21', '200')
        self.service.save(3, '2020-01-02', '300')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""INSERT INTO accounts (id, account_name, account_type)
                            VALUES (5, 'New Card', 'credit')""")
            totals = FinancialReportService(str(self.path))._monthly_card_balances(conn, ['2020-02'])
        self.assertIsNone(totals['2020-02'])
        self.service.save(5, '2020-02-05', '50')
        with closing(sqlite3.connect(self.path)) as conn:
            totals = FinancialReportService(str(self.path))._monthly_card_balances(conn, ['2020-02'])
        self.assertEqual(totals['2020-02'], 650)

    def test_account_type_controls_card_eligibility_even_for_known_name(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE accounts SET account_type='checking' WHERE id=3")
        self.assertNotIn('AMEX', [row['account_name'] for row in self.service.get_accounts()])
        with self.assertRaisesRegex(ValueError, 'Select a credit card account'):
            self.service.save(3, '2020-02-02', '100')
        report = FinancialReportService(str(self.path)).get_report_data()
        self.assertNotIn('AMEX', [row['account_name'] for row in report['credit_cards']])

    def test_missing_statements_appear_only_after_standard_day(self):
        for day, expected in (
            (1, []), (2, []), (3, ['AMEX']),
            (21, ['AMEX']), (22, ['AMEX', 'Citi Card']),
            (26, ['AMEX', 'Citi Card']), (27, ['AMEX', 'Citi Card', 'BP Card']),
        ):
            with self.subTest(day=day):
                missing = self.service.get_missing_statements(date(2020, 2, day))
                self.assertEqual([row['account_name'] for row in missing], expected)

    def test_missing_statements_accept_adjusted_dates_zero_and_credit_balances(self):
        self.service.save(3, '2020-02-03', '0')
        self.service.save(2, '2020-02-24', '-20')
        self.service.save(1, '2020-01-26', '100', '0')
        missing = self.service.get_missing_statements(date(2020, 2, 28))
        self.assertEqual([row['account_name'] for row in missing], ['BP Card'])
        self.assertEqual(missing[0]['expected_date'], '2020-02-26')
        self.service.save(1, '2020-02-26', '100', '0')
        self.assertEqual(self.service.get_missing_statements(date(2020, 2, 28)), [])
        self.service.delete(3, '2020-02-03')
        self.assertEqual([row['account_name'] for row in
                          self.service.get_missing_statements(date(2020, 2, 28))], ['AMEX'])
        self.assertEqual(self.service.get_missing_statements(date(2020, 3, 1)), [])
        self.assertEqual([row['account_name'] for row in
                          self.service.get_missing_statements(date(2020, 3, 3))], ['AMEX'])

    def test_dashboard_shows_and_clears_missing_statement_notice(self):
        with self.dashboard_client() as client:
            with patch('web.app.date', wraps=date) as mocked_date:
                mocked_date.today.return_value = date(2020, 2, 28)
                response = client.get('/')
                self.assertIn(b'Missing monthly statements', response.data)
                self.assertIn(b'No statement balance entered for February 2020', response.data)
                self.assertIn(b'Standard closing date: 2020-02-02', response.data)
                self.service.save(3, '2020-02-03', '0')
                self.service.save(2, '2020-02-21', '100')
                self.service.save(1, '2020-02-26', '100', '0')
                response = client.get('/')
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(b'Missing monthly statements', response.data)

    def test_sidebar_requires_confirmation_for_nonstandard_statement_date(self):
        with self.dashboard_client() as client:
            form = self.statement_form(account_id='3', statement_date='2020-02-03',
                                       interest_expense='', statement_date_confirmed='')
            response = client.post('/', data=form)
            self.assertEqual(response.status_code, 400)
            self.assertIn(b'AMEX normally closes on day 2', response.data)
            self.assertIsNone(self.service.get_statement(3, '2020-02-03'))
            response = client.post('/', data=form | {'statement_date_confirmed': '1'})
            self.assertEqual(response.status_code, 303)
            self.assertIsNotNone(self.service.get_statement(3, '2020-02-03'))
            response = client.post('/', data=form | {'statement_date': '2020-03-02'})
            self.assertEqual(response.status_code, 303)

    def test_bp_save_updates_statement_and_interest_without_duplicates(self):
        self.assertIsNone(self.service.get_statement(1, self.today))
        self.service.save(1, self.today, '1250.25', '20.50')
        self.service.save(1, self.today, '1200.00', '15.25')
        statements = self.rows('monthly_statements')
        transactions = self.rows('transactions')
        self.assertEqual(len(statements), 1)
        self.assertEqual(statements[0]['ending_balance'], 1200)
        self.assertEqual(self.service.get_statement(1, self.today),
                         {'ending_balance': 1200, 'interest_expense': 15.25})
        self.assertIsNone(self.service.get_statement(2, self.today))
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]['amount'], 15.25)
        self.assertEqual(transactions[0]['category'], 'Interest')
        self.assertEqual(transactions[0]['transaction_type'], 'debit')
        self.assertIsNone(transactions[0]['balance'])
        report = FinancialReportService(str(self.path)).get_report_data()
        bp = next(card for card in report['credit_cards'] if card['account_name'] == 'BP Card')
        self.assertEqual(bp['monthly'][0]['interest'], 15.25)
        self.assertEqual(bp['monthly'][0]['net_change'], 15.25)
        self.assertEqual(bp['statement_balance'], 1200)
        current_bp = next(row for row in report['current_account_balances']
                          if row['account_name'] == 'BP Card')
        self.assertEqual(current_bp['balance'], 1200)  # Statement-day interest is already included.

    def test_current_card_balance_uses_latest_statement_and_later_transactions(self):
        self.service.save(2, '2020-02-21', '1000')
        self.service.save(2, '2020-01-21', '9999')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany("""INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type, amount, category)
                VALUES (2, ?, 'Example', ?, ?, ?)""", [
                    ('2020-02-20', 'debit', 500, 'Misc'),
                    ('2020-02-21', 'debit', 300, 'Interest'),
                    ('2020-02-22', 'debit', 100, 'Fees'),
                    ('2020-02-23', 'credit', 250, 'Transfer'),
                    ('2020-02-24', 'credit', 10, 'Misc'),
                    ((date.today() + timedelta(days=1)).isoformat(), 'debit', 999, 'Misc'),
                ])
        report = FinancialReportService(str(self.path)).get_report_data()
        citi = next(row for row in report['current_account_balances']
                    if row['account_name'] == 'Citi Card')
        self.assertEqual(citi['balance'], 840)
        self.assertEqual(citi['balance_date'], '2020-02-24')

    def test_current_balances_list_banks_first_and_use_latest_imported_snapshot(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE accounts SET account_name = 'CapitalOne Checking' WHERE id = 4")
            conn.execute("INSERT INTO accounts (id, account_name) VALUES (5, 'CapitalOne Savings')")
            conn.executemany("""INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type, amount, category, balance)
                VALUES (?, ?, 'Example', 'credit', 10, 'Misc', ?)""", [
                    (4, '2020-02-01', 1000), (4, '2020-02-02', 1500),
                    (4, '2020-02-02', 1600), (5, '2020-02-01', 0),
                    (4, (date.today() + timedelta(days=1)).isoformat(), 9999),
                ])
        report = FinancialReportService(str(self.path)).get_report_data()
        rows = report['current_account_balances']
        self.assertEqual([row['account_name'] for row in rows],
                         ['CapitalOne Checking', 'CapitalOne Savings', 'AMEX', 'BP Card', 'Citi Card'])
        self.assertEqual((rows[0]['balance'], rows[0]['balance_date']), (1600, '2020-02-02'))
        self.assertEqual(rows[1]['balance'], 0)
        self.assertIsNone(rows[2]['balance'])
        with self.dashboard_client() as client:
            html = client.get('/').get_data(as_text=True)
            sidebar = html.split('<aside class="dashboard-sidebar"')[1].split('</aside>')[0]
            self.assertLess(sidebar.index('Account Balances'), sidebar.index('Monthly Statement'))
            self.assertLess(sidebar.index('CapitalOne Checking'), sidebar.index('CapitalOne Savings'))
            self.assertLess(sidebar.index('CapitalOne Savings'), sidebar.index('AMEX'))
            self.assertIn('$1,600.00', sidebar)
            self.assertIn('Not available', sidebar)

    def test_current_card_balances_handle_zero_credit_balances_and_deletion(self):
        self.service.save(3, '2020-02-02', '0')
        self.service.save(2, '2020-02-21', '-12.50')
        report = FinancialReportService(str(self.path)).get_report_data()
        rows = {row['account_name']: row for row in report['current_account_balances']}
        self.assertEqual(rows['AMEX']['balance'], 0)
        self.assertEqual(rows['AMEX']['balance_date'], '2020-02-02')
        self.assertEqual(rows['Citi Card']['balance'], -12.5)
        self.service.delete(3, '2020-02-02')
        report = FinancialReportService(str(self.path)).get_report_data()
        self.assertIsNone(next(row for row in report['current_account_balances']
                               if row['account_name'] == 'AMEX')['balance'])

    def test_monthly_balance_uses_historical_statements_and_month_end_activity(self):
        self.service.save(1, '2020-01-26', '100', '5')
        self.service.save(2, '2020-01-21', '200')
        self.service.save(3, '2020-02-02', '300')
        self.service.save(2, '2020-03-21', '50')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany("""INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type, amount, category)
                VALUES (?, ?, 'Example', ?, ?, ?)""", [
                    (1, '2020-02-29', 'debit', 20, 'Fees'),
                    (1, '2020-03-01', 'credit', 10, 'Transfer'),
                    (3, '2020-02-02', 'debit', 999, 'Misc'),
                    (4, '2020-02-15', 'debit', 999, 'Misc'),
                ])
            totals = FinancialReportService(str(self.path))._monthly_card_balances(
                conn, ['2020-01', '2020-02', '2020-03'])
        self.assertIsNone(totals['2020-01'])  # AMEX has no statement yet.
        self.assertEqual(totals['2020-02'], 620)
        self.assertEqual(totals['2020-03'], 460)

    def test_current_month_balance_line_matches_sidebar_total(self):
        self.service.save(1, '2020-01-26', '0', '0')
        self.service.save(2, '2020-01-21', '-10')
        self.service.save(3, '2020-01-02', '100')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type, amount, category)
                VALUES (3, ?, 'Future charge', 'debit', 999, 'Misc')""",
                ((date.today() + timedelta(days=1)).isoformat(),))
        report = FinancialReportService(str(self.path)).get_report_data()
        total = sum(row['balance'] for row in report['current_account_balances']
                    if row['account_name'] in ('BP Card', 'Citi Card', 'AMEX'))
        self.assertEqual(report['credit_cards'][-1]['monthly'][0]['total_balance'], total)
        self.assertEqual(total, 90)

    def test_zero_interest_creates_no_charge_and_can_correct_existing_charge(self):
        self.service.save(1, self.today, '100', '0')
        self.assertEqual(self.rows('transactions'), [])
        self.service.save(1, self.today, '100', '10')
        self.service.save(1, self.today, '100', '0')
        self.assertEqual(len(self.rows('transactions')), 1)
        self.assertEqual(self.rows('transactions')[0]['amount'], 0)

    def test_other_cards_save_only_balance_and_allow_credit_balance(self):
        self.service.save(2, self.today, '0')
        self.service.save(3, self.today, '-12.50')
        self.assertEqual(self.rows('transactions'), [])
        self.assertEqual(self.rows('monthly_statements')[1]['ending_balance'], -12.5)
        with self.assertRaises(ValueError):
            self.service.save(2, self.today, '100', '5')

    def test_latest_statement_is_selected_by_date_not_entry_order(self):
        self.service.save(1, self.today, '100', '0')
        self.service.save(1, '2020-01-01', '200', '0')
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(latest_statements(conn)[0]['ending_balance'], 100)

    def test_validation_rejects_bad_accounts_dates_and_amounts_without_writes(self):
        for account, day, balance, interest in (
            (4, self.today, '100', '0'), (999, self.today, '100', '0'),
            (1, '2026-02-30', '100', '0'),
            (1, (date.today() + timedelta(days=1)).isoformat(), '100', '0'),
            (1, self.today, '', '0'), (1, self.today, 'NaN', '0'),
            (1, self.today, 'Infinity', '0'), (1, self.today, '1.234', '0'),
            (1, self.today, '100', '-1'), (1, self.today, '100', ''),
        ):
            with self.subTest(account=account, day=day, balance=balance, interest=interest):
                with self.assertRaises(ValueError):
                    self.service.save(account, day, balance, interest)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(latest_statements(conn), [])
        self.assertEqual(self.rows('transactions'), [])

    def test_statement_and_interest_are_saved_atomically(self):
        self.service.save(1, self.today, '100', '5')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TRIGGER reject_interest BEFORE UPDATE ON transactions
                            BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.save(1, self.today, '200', '10')
        self.assertEqual(self.rows('monthly_statements')[0]['ending_balance'], 100)
        self.assertEqual(self.rows('transactions')[0]['amount'], 5)

    def test_account_options_and_dashboard_render_saved_balance(self):
        self.assertEqual({row['account_name'] for row in self.service.get_accounts()},
                         {'BP Card', 'Citi Card', 'AMEX'})
        self.service.save(1, self.today, '1234.50', '10')
        from web.app import app
        with patch('web.app.report_service', FinancialReportService(str(self.path))):
            with app.test_client() as client:
                response = client.get('/')
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'$1,234.50', response.data)
                self.assertIn(b'Account Balances', response.data)
                self.assertNotIn(b'Latest Statement Balances', response.data)
                self.assertNotIn(b'Fees Paid', response.data)

    def test_sidebar_saves_and_updates_bp_statement_and_refreshes_dashboard(self):
        with self.dashboard_client() as client:
            response = client.get('/')
            self.assertIn(b'<section class="statement-sidebar card"', response.data)
            self.assertIn(b'name="statement_token"', response.data)
            response = client.post('/', data=self.statement_form(), follow_redirects=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Statement saved. Balances and charts updated.', response.data)
            self.assertIn(b'$100.00', response.data)
            response = client.post('/', data=self.statement_form(
                ending_balance='150.00', interest_expense='15.00'))
            self.assertEqual(response.status_code, 303)
        self.assertEqual(len(self.rows('monthly_statements')), 1)
        self.assertEqual(len(self.rows('transactions')), 1)
        self.assertEqual(self.rows('transactions')[0]['amount'], 15)

    def test_sidebar_other_card_saves_no_interest_and_lookup_loads_existing(self):
        with self.dashboard_client() as client:
            form = self.statement_form(account_id='2')
            del form['interest_expense']
            response = client.post('/', data=form)
            self.assertEqual(response.status_code, 303)
            response = client.get('/monthly-statement', query_string={
                'account_id': '2', 'statement_date': self.today})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json, {'ending_balance': 100, 'interest_expense': None})
            self.assertIsNone(client.get('/monthly-statement', query_string={
                'account_id': '3', 'statement_date': self.today}).json)
            for query in ({'account_id': '4', 'statement_date': self.today},
                          {'account_id': '2', 'statement_date': 'invalid'}):
                self.assertEqual(client.get('/monthly-statement', query_string=query).status_code, 400)
        self.assertEqual(self.rows('transactions'), [])

    def test_sidebar_validation_preserves_values_and_rejects_bad_token(self):
        with self.dashboard_client() as client:
            response = client.post('/', data=self.statement_form(interest_expense='-1'))
            self.assertEqual(response.status_code, 400)
            self.assertIn(b'Interest expense cannot be negative.', response.data)
            self.assertIn(b'name="ending_balance" value="100.00"', response.data)
            self.assertNotIn(b'id="statement-interest-field" hidden', response.data)
            self.assertEqual(client.post('/', data=self.statement_form(account_id='4')).status_code, 400)
            self.assertEqual(client.post('/', data=self.statement_form(statement_token='invalid')).status_code, 400)
            form = self.statement_form()
            del form['statement_token']
            self.assertEqual(client.post('/', data=form).status_code, 400)
        self.assertEqual(self.rows('transactions'), [])
        self.assertIsNone(self.service.get_statement(1, self.today))

    def test_sidebar_database_failure_keeps_form_values(self):
        with self.dashboard_client() as client:
            with patch.object(MonthlyStatementService, 'save', side_effect=sqlite3.OperationalError):
                response = client.post('/', data=self.statement_form())
            self.assertEqual(response.status_code, 503)
            self.assertIn(b'Unable to save the statement.', response.data)
            self.assertIn(b'name="ending_balance" value="100.00"', response.data)

    def test_delete_amex_statement_preserves_other_statements_and_transactions(self):
        self.service.save(3, self.today, '999')
        self.service.save(3, '2020-01-01', '200')
        self.service.save(1, self.today, '100', '5')
        with self.dashboard_client() as client:
            response = client.post('/', data=self.statement_form(
                account_id='3', statement_action='delete', delete_confirmed='1',
                ending_balance='', interest_expense=''), follow_redirects=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Statement deleted. Balances and charts updated.', response.data)
            self.assertIn(b'$200.00', response.data)
        self.assertIsNone(self.service.get_statement(3, self.today))
        self.assertEqual(len(self.rows('monthly_statements')), 2)
        self.assertEqual(len(self.rows('transactions')), 1)

    def test_delete_bp_removes_only_linked_manual_interest(self):
        self.service.save(1, self.today, '100', '5')
        self.service.save(1, '2020-01-01', '200', '10')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""INSERT INTO transactions
                (account_id, transaction_date, description, transaction_type,
                 amount, category, imported_hash)
                VALUES (1, ?, 'Imported interest', 'debit', 20, 'Interest', 'imported')""",
                (self.today,))
        self.service.delete(1, self.today)
        self.assertIsNone(self.service.get_statement(1, self.today))
        self.assertEqual(len(self.rows('transactions')), 2)
        self.assertEqual({row['amount'] for row in self.rows('transactions')}, {10, 20})

    def test_delete_requires_confirmation_token_and_existing_statement(self):
        self.service.save(3, self.today, '100')
        with self.dashboard_client() as client:
            form = self.statement_form(account_id='3', statement_action='delete')
            response = client.post('/', data=form)
            self.assertEqual(response.status_code, 400)
            self.assertIn(b'Confirm deletion', response.data)
            response = client.post('/', data=form | {'delete_confirmed': '1', 'statement_token': 'bad'})
            self.assertEqual(response.status_code, 400)
            response = client.post('/', data=form | {'delete_confirmed': '1', 'account_id': '2'})
            self.assertEqual(response.status_code, 400)
            self.assertIn(b'No saved statement', response.data)
        self.assertIsNotNone(self.service.get_statement(3, self.today))

    def test_delete_rolls_back_both_statement_and_interest_on_failure(self):
        self.service.save(1, self.today, '100', '5')
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TRIGGER reject_statement_delete
                BEFORE DELETE ON monthly_statements
                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.delete(1, self.today)
        self.assertIsNotNone(self.service.get_statement(1, self.today))
        self.assertEqual(len(self.rows('transactions')), 1)


if __name__ == '__main__':
    unittest.main()
