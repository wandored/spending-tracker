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

- Credit cards are loaded from `accounts` where `account_type` is `credit`.
- Merge the `Interest` and `Fees` rules from
  [the example](examples/credit_card_categories.yaml) into `config/categories.yaml`.
  Imports categorize new transactions and synchronize existing categories.
- Charts show 12 months of interest and debits minus credits, including payments.
  The balance line uses statements plus later activity; missing starting balances
  produce gaps. Zero activity does not guarantee a complete import.
- Sidebar balances list Checking, Savings, then cards. Bank balances use imported
  running balances; cards add subsequent debits minus credits to their latest
  statement. Closing-day transactions are already included in that statement.
- Use **Monthly Statement** to enter or update a card/date. **Delete statement**
  removes that entry and its manual BP interest after confirmation, preserving imports.
- BP interest missing from the CSV is entered separately and saved as an `Interest`
  debit. Ending balances are snapshots, not spending transactions.
- Standard closing days are AMEX 2, Citi 21, and BP 26. Other dates require confirmation;
  missing current-month statements trigger reminders after the standard day.
  Cards without a configured closing day have no date warnings or reminders.
- Desktop entry: `uv run python monthly_statement.py` (requires Tkinter).
  Use `YYYY-MM-DD` dates and amounts without currency symbols or commas;
  negative ending balances represent credit balances.
- Statements are stored in `monthly_statements`. Local data and configuration stay
  outside Git; refresh the dashboard after desktop entry.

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
