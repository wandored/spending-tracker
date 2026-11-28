# Spending Tracker

## Overview

Spending Tracker is a personal finance application written in Python that imports transactions from multiple financial institutions into a single SQLite database. Once imported, the data is normalized, categorized, and summarized for reporting through a web dashboard.

The project was designed to solve a common problem: every bank exports transaction data in a different format. Spending Tracker converts those exports into a single, consistent schema that can be queried and analyzed.

## Features

* Import transactions from multiple financial institutions
* Normalize transaction descriptions
* Automatically categorize transactions using configurable YAML rules
* Prevent duplicate imports using transaction hashes
* Maintain a local SQLite database
* Generate financial summary metrics
* Display reports through a local web dashboard
* Produce an import audit showing newly imported transactions

## Current Supported Banks

* CapitalOne
* American Express
* Citi

Additional importers can be added by implementing a new importer class.

---

## Project Structure

```text
spending-tracker/
├── config/
│   ├── accounts.yaml          # Account definitions
│   ├── categories.yaml        # Category matching rules
│   └── descriptions.yaml      # Description normalization rules
│
├── data/
│   ├── spending_tracker.db
│   ├── importers.py
│   └── metrics.py
│
├── utils/
│   ├── category_manager.py
│   └── description_cleaner.py
│
├── web/
│   ├── app.py
│   ├── templates/
│   └── static/
│
└── spending_tracker.py
```

---

## Database

The application stores all transactions in a local SQLite database.

### Accounts

Stores information about each financial account.

| Column       | Description                     |
| ------------ | ------------------------------- |
| id           | Primary key                     |
| account_name | Friendly account name           |
| account_type | checking, savings, credit, etc. |
| institution  | Financial institution           |

### Transactions

Stores every imported transaction.

| Column           | Description                            |
| ---------------- | -------------------------------------- |
| account_id       | Account reference                      |
| transaction_date | Transaction date                       |
| description      | Normalized description                 |
| transaction_type | credit or debit                        |
| amount           | Positive transaction amount            |
| balance          | Running account balance (if available) |
| category         | User assigned category                 |
| imported_hash    | Duplicate detection hash               |

---

## Configuration

### accounts.yaml

Defines the accounts to import.

Example:

```yaml
accounts:
  - account_id: 1
    account_name: Capital One Checking
    importer: CapitalOneImporter
    file: CapitalOne_Checking.csv
```

---

### categories.yaml

Contains automatic category assignment rules.

Example:

```yaml
categories:
  default: Misc

  rules:

    Transfer:
      - Emergency Savings
      - Household Acct

    Debts:
      - Rocket Mortgage
      - Ally
```

For credit card reporting, merge the `Interest` and `Fees` rules from
[`examples/credit_card_categories.yaml`](examples/credit_card_categories.yaml)
into the existing `categories.rules` mapping in `config/categories.yaml`.
Keep these specific rules before broader matching rules. The importer applies
the rules to new transactions and synchronizes existing categories when run.
Local configuration under `config/` is excluded from Git.

The dashboard shows the last 12 calendar months of interest and monthly debits
minus credits stacked by card for BP Card, Citi Card, and AMEX, in two charts
displayed side by side on larger screens. The activity chart's line shows the
combined credit card balance at each month-end, or through today for the current
month. It uses each card's latest statement on or before that date plus subsequent
debits minus credits. Months missing a starting statement for any card show a gap.
Payments categorized as transfers count toward card credits.
Interest and fee refunds reduce their respective totals. Zero activity means
no transactions were imported for that month, and does not confirm that a
statement was fully imported. The card CSV importers do not supply balances;
an amount owed requires a statement or starting balance plus subsequent activity.

Use the **Monthly Statement** sidebar on the dashboard to select a card,
statement date, and ending balance. Selecting an existing card/date loads its
saved values. BP Card also shows an interest expense field. Save to update the
database and refresh the dashboard. On smaller screens, the form appears above
the dashboard.

Standard statement dates are AMEX on the 2nd, Citi Card on the 21st, and BP Card
on the 26th. Saving a different date prompts for confirmation in the dashboard
and desktop popup, allowing weekend adjustments without changing the date.
After a card's standard closing day has passed, the dashboard shows a notice
if no statement has been entered for that card in the current calendar month.
Any statement dated within the month counts, including weekend adjustments and
zero balances. The notice clears when the statement is saved and returns if
that month's only statement is deleted.

The sidebar's **Account Balances** card lists CapitalOne Checking, CapitalOne
Savings, then the credit cards. Bank balances come from the latest imported
running balance. Each estimated credit card balance starts with its most recent
statement ending balance and adds debits minus credits dated after the statement
through today, including payments and transfers. Transactions on the statement
date are treated as included in that ending balance. Each balance shows its
latest activity date; accounts without a starting balance show **Not available**.

To remove an incorrect entry, select its card and statement date in the sidebar.
Once the saved statement loads, click **Delete statement** and confirm.
Deletion removes that statement and any BP interest manually entered with it;
CSV-imported transactions are preserved. You can also correct the values and
save again instead of deleting the statement.

Alternatively, run `uv run python monthly_statement.py` on your desktop to open the monthly
statement popup (Python's Tkinter support is required). Select a card, enter
the statement date as `YYYY-MM-DD` and ending balance, then save. Negative
ending balances represent a credit on the account. For BP Card, also enter
interest expense, or zero if none was charged. Enter amounts without `$` or commas.

Statements are saved in a separate `monthly_statements` table. Saving the same
card and date updates the statement. BP interest is saved as a debit in the
`Interest` category, updating the existing manual charge on repeated saves.
Use this field only for interest missing from the CSV to avoid counting it twice.
Ending balances are snapshots and do not create spending transactions.
Refresh the dashboard to see the latest statement balances and updated charts.

---

### descriptions.yaml

Normalizes vendor descriptions before categorization.

Example:

```yaml
cleanup:

  prefixes:
    - withdrawal from
    - electronic payment to

  normalize:

    Rocket Mortgage:
      - rocket mortgage
      - nsm dbamr
```

This allows multiple vendor names to be grouped together in reports.

---

## Import Process

Each import follows the same workflow:

1. Read CSV export
2. Parse institution-specific format
3. Normalize transaction description
4. Assign category
5. Generate transaction hash
6. Insert new transactions into SQLite
7. Skip duplicate transactions
8. Display import audit

---

## Duplicate Detection

Duplicate imports are prevented using a SHA-256 hash generated from:

* Transaction date
* Description
* Transaction type
* Amount

Repeated imports safely ignore previously imported transactions.

---

## Reporting

Current metrics include:

* Current Cash Balance
* Monthly Average Income
* Monthly Average Expenses
* Current Month Net Income
* Current Quarter Net Income
* Current Year Net Income
* Last 12 Months Net Income
* Top Spending Categories
* Top Spending Vendors

Transfers are excluded from spending calculations.

---

## Web Dashboard

The web dashboard displays:

* Account balances
* Financial summary
* Monthly income vs. expenses
* Top spending vendors
* Top spending categories

The dashboard is intended for day-to-day review while the command-line importer serves as the audit process.

---

## Running

Import transactions:

```bash
python -m spending_tracker
```

Start the dashboard:

```bash
python web/app.py
```

---

## Future Enhancements

* Investment account support
* Loan tracking
* Merchant normalization improvements
* Budget tracking
* Net worth reporting
* Monthly financial snapshots
* Cash flow forecasting
* CSV/Excel report exports

---

## License

This project is intended for personal use.
