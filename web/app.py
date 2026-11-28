from datetime import date
import secrets
import sqlite3

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for
from utils.metrics import FinancialReportService
from utils.monthly_statements import MonthlyStatementService, statement_date_warning

app = Flask(__name__)

report_service = FinancialReportService("data/spending_tracker.db")
statement_token = secrets.token_urlsafe(32)


@app.route("/", methods=["GET", "POST"])
def dashboard():
    today = date.today()
    statements = MonthlyStatementService(report_service.db_path)
    accounts = statements.get_accounts()
    form = {
        "account_id": str(accounts[0]["id"]) if accounts else "",
        "statement_date": today.isoformat(),
        "ending_balance": "",
        "interest_expense": "0.00",
    }
    error = None
    status = 200
    if request.method == "POST":
        if not secrets.compare_digest(
            request.form.get("statement_token", "").encode(), statement_token.encode()
        ):
            abort(400, "The form expired. Reload the dashboard and try again.")
        form = {field: request.form.get(field, "") for field in form}
        action = request.form.get("statement_action", "save")
        try:
            account_id = request.form.get("account_id", type=int)
            if account_id not in {account["id"] for account in accounts}:
                raise ValueError("Select a credit card account.")
            if action == "delete":
                if request.form.get("delete_confirmed") != "1":
                    raise ValueError("Confirm deletion before removing a statement.")
                statements.delete(account_id, form["statement_date"])
            elif action == "save":
                account = next(account for account in accounts if account["id"] == account_id)
                warning = statement_date_warning(account["account_name"], form["statement_date"])
                if warning and request.form.get("statement_date_confirmed") != "1":
                    raise ValueError(warning)
                statements.save(account_id, form["statement_date"], form["ending_balance"],
                                form["interest_expense"] or None)
            else:
                raise ValueError("Choose save or delete.")
        except ValueError as exc:
            error = str(exc)
            status = 400
        except sqlite3.Error:
            error = f"Unable to {'delete' if action == 'delete' else 'save'} the statement. Please try again."
            status = 503
        else:
            result = {"statement_deleted" if action == "delete" else "statement_saved": 1}
            return redirect(url_for("dashboard", **result, _anchor="credit-cards"), code=303)

    report = report_service.get_report_data()
    latest_transaction_label = None
    if report["latest_checking_date"]:
        latest_date = date.fromisoformat(report["latest_checking_date"])
        latest_transaction_label = (
            f"{latest_date:%A, %B} {latest_date.day} {latest_date.year}"
        )

    return render_template(
        "dashboard.html",
        report=report,
        latest_transaction_label=latest_transaction_label,
        statement_accounts=accounts,
        missing_statements=statements.get_missing_statements(today),
        statement_month=today.strftime("%B %Y"),
        statement_form=form,
        statement_is_bp=any(str(account["id"]) == form["account_id"]
                            and account["account_name"].casefold() == "bp card"
                            for account in accounts),
        statement_error=error,
        statement_saved=request.args.get("statement_saved") == "1" and not error,
        statement_deleted=request.args.get("statement_deleted") == "1" and not error,
        statement_token=statement_token,
        today=today.isoformat(),
    ), status


@app.get("/monthly-statement")
def monthly_statement():
    statements = MonthlyStatementService(report_service.db_path)
    account_id = request.args.get("account_id", type=int)
    statement_date = request.args.get("statement_date", "")
    if account_id not in {account["id"] for account in statements.get_accounts()}:
        abort(400, "Select a credit card account.")
    try:
        if date.fromisoformat(statement_date).isoformat() != statement_date:
            raise ValueError
    except ValueError:
        abort(400, "Enter a valid statement date.")
    return jsonify(statements.get_statement(account_id, statement_date))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        use_reloader=True,
    )
