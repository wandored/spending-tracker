"""Open the monthly credit card statement entry window."""

from datetime import date
from pathlib import Path
import sqlite3

from utils.monthly_statements import MonthlyStatementService, statement_date_warning


def main():
    import tkinter as tk
    from tkinter import messagebox, ttk

    service = MonthlyStatementService(
        Path(__file__).resolve().parent / "data" / "spending_tracker.db"
    )
    root = tk.Tk()
    root.title("Monthly Statement")
    root.resizable(False, False)
    try:
        accounts = service.get_accounts()
    except sqlite3.Error as error:
        messagebox.showerror("Database error", str(error), parent=root)
        root.destroy()
        return
    if not accounts:
        messagebox.showerror("No cards", "No credit card accounts were found.", parent=root)
        root.destroy()
        return

    form = ttk.Frame(root, padding=20)
    form.grid()
    selected = tk.StringVar(value=accounts[0]["account_name"])
    statement_date = tk.StringVar(value=date.today().isoformat())
    balance = tk.StringVar()
    interest = tk.StringVar(value="0.00")
    ttk.Label(form, text="Account").grid(row=0, column=0, sticky="w", pady=6)
    account_select = ttk.Combobox(form, textvariable=selected, state="readonly",
                                values=[account["account_name"] for account in accounts])
    account_select.grid(row=0, column=1, sticky="ew", pady=6)
    ttk.Label(form, text="Statement date (YYYY-MM-DD)").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=6)
    date_entry = ttk.Entry(form, textvariable=statement_date)
    date_entry.grid(row=1, column=1, sticky="ew", pady=6)
    ttk.Label(form, text="Ending balance ($)").grid(row=2, column=0, sticky="w", pady=6)
    ttk.Entry(form, textvariable=balance).grid(row=2, column=1, sticky="ew", pady=6)
    interest_label = ttk.Label(form, text="Interest expense ($)")
    interest_label.grid(row=3, column=0, sticky="w", pady=6)
    interest_entry = ttk.Entry(form, textvariable=interest)
    interest_entry.grid(row=3, column=1, sticky="ew", pady=6)
    loaded_key = None

    def show_interest(_event=None):
        for widget in (interest_label, interest_entry):
            if selected.get().casefold() == "bp card":
                widget.grid()
            else:
                widget.grid_remove()

    def load_statement(_event=None):
        nonlocal loaded_key
        show_interest()
        account = next(account for account in accounts if account["account_name"] == selected.get())
        key = (account["id"], statement_date.get())
        if key == loaded_key:
            return
        try:
            statement = service.get_statement(*key)
        except sqlite3.Error as error:
            messagebox.showerror("Database error", str(error), parent=root)
            return
        loaded_key = key
        balance.set(f"{statement['ending_balance']:.2f}" if statement else "")
        interest.set(f"{statement['interest_expense'] or 0:.2f}" if statement else "0.00")

    def save():
        account = next(account for account in accounts if account["account_name"] == selected.get())
        warning = statement_date_warning(account["account_name"], statement_date.get())
        if warning and not messagebox.askyesno("Confirm statement date", warning, parent=root):
            return
        try:
            service.save(account["id"], statement_date.get(), balance.get(),
                         interest.get() if selected.get().casefold() == "bp card" else None)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("Unable to save", str(error), parent=root)
            return
        messagebox.showinfo("Statement saved", "Statement saved. Refresh the dashboard to see it.", parent=root)

    account_select.bind("<<ComboboxSelected>>", load_statement)
    date_entry.bind("<FocusOut>", load_statement)
    load_statement()
    ttk.Label(form, text="Saving the same card and date updates that statement.").grid(
        row=4, column=0, columnspan=2, sticky="w", pady=(12, 6))
    ttk.Button(form, text="Save statement", command=save).grid(row=5, column=1, sticky="e", pady=6)
    root.mainloop()


if __name__ == "__main__":
    main()
