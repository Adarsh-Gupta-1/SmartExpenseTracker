import csv
import io
import os
import sqlite3
from datetime import date, datetime
from flask import Flask, render_template, request, redirect, url_for, flash, make_response, abort

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("EXPENSE_DB", os.path.join(BASE_DIR, "expenses.db"))
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-key-change-before-deployment")

CATEGORIES = ["Food", "Transport", "Shopping", "Bills", "Education", "Health", "Entertainment", "Other"]

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL,
            expense_date TEXT NOT NULL,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            month TEXT NOT NULL UNIQUE,
            amount REAL NOT NULL CHECK(amount >= 0)
        );
        """)
        db.commit()
init_db()

def current_month():
    return date.today().strftime("%Y-%m")

def money(value):
    return f"₹{value:,.2f}"

@app.template_filter("inr")
def inr(value):
    return money(float(value or 0))

@app.route("/")
def dashboard():
    month = request.args.get("month", current_month())
    if not valid_month(month):
        month = current_month()
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM expenses WHERE substr(expense_date,1,7)=? ORDER BY expense_date DESC, id DESC",
            (month,)
        ).fetchall()
        total = db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM expenses WHERE substr(expense_date,1,7)=?",
            (month,)
        ).fetchone()[0]
        count = db.execute(
            "SELECT COUNT(*) FROM expenses WHERE substr(expense_date,1,7)=?", (month,)
        ).fetchone()[0]
        category_rows = db.execute(
            """SELECT category, SUM(amount) AS total FROM expenses
               WHERE substr(expense_date,1,7)=? GROUP BY category ORDER BY total DESC""",
            (month,)
        ).fetchall()
        budget_row = db.execute("SELECT amount FROM budgets WHERE month=?", (month,)).fetchone()
        budget = budget_row["amount"] if budget_row else 0
        recent = db.execute("SELECT * FROM expenses ORDER BY expense_date DESC, id DESC LIMIT 5").fetchall()
    remaining = budget - total if budget else None
    percent = min((total / budget) * 100, 100) if budget else 0
    return render_template("dashboard.html", month=month, expenses=rows, total=total,
        count=count, categories=category_rows, budget=budget, remaining=remaining,
        percent=percent, recent=recent, category_names=CATEGORIES)

def valid_month(value):
    try:
        datetime.strptime(value, "%Y-%m")
        return True
    except (ValueError, TypeError):
        return False

def form_data():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "")
    expense_date = request.form.get("expense_date", "")
    notes = request.form.get("notes", "").strip()
    try:
        amount = float(request.form.get("amount", ""))
    except (TypeError, ValueError):
        amount = 0
    if not title or len(title) > 100:
        return None, "Enter a title (maximum 100 characters)."
    if amount <= 0 or amount > 100000000:
        return None, "Enter an amount greater than ₹0."
    if category not in CATEGORIES:
        return None, "Select a valid category."
    try:
        datetime.strptime(expense_date, "%Y-%m-%d")
    except ValueError:
        return None, "Select a valid expense date."
    return (title, amount, category, expense_date, notes), None

@app.route("/add", methods=["GET", "POST"])
def add_expense():
    if request.method == "POST":
        data, error = form_data()
        if error:
            flash(error, "error")
            return render_template("expense_form.html", mode="Add", expense=request.form, categories=CATEGORIES)
        with get_db() as db:
            db.execute("INSERT INTO expenses(title,amount,category,expense_date,notes) VALUES(?,?,?,?,?)", data)
            db.commit()
        flash("Expense added successfully.", "success")
        return redirect(url_for("dashboard", month=data[3][:7]))
    return render_template("expense_form.html", mode="Add", expense={"expense_date": date.today().isoformat()}, categories=CATEGORIES)

@app.route("/edit/<int:expense_id>", methods=["GET", "POST"])
def edit_expense(expense_id):
    with get_db() as db:
        expense = db.execute("SELECT * FROM expenses WHERE id=?", (expense_id,)).fetchone()

    if expense is None:
        abort(404)

    expense = dict(expense)
    if request.method == "POST":
            data, error = form_data()
            if error:
                flash(error, "error")
                return render_template("expense_form.html", mode="Edit", expense=request.form, categories=CATEGORIES)
            db.execute("""UPDATE expenses SET title=?,amount=?,category=?,expense_date=?,notes=?
                          WHERE id=?""", data + (expense_id,))
            db.commit()
            flash("Expense updated successfully.", "success")
            return redirect(url_for("dashboard", month=data[3][:7]))
    return render_template("expense_form.html", mode="Edit", expense=expense, categories=CATEGORIES)

@app.route("/delete/<int:expense_id>", methods=["POST"])
def delete_expense(expense_id):
    with get_db() as db:
        db.execute("DELETE FROM expenses WHERE id=?", (expense_id,))
        db.commit()
    flash("Expense deleted.", "success")
    return redirect(request.referrer or url_for("dashboard"))

@app.route("/budget", methods=["POST"])
def save_budget():
    month = request.form.get("month", current_month())
    if not valid_month(month):
        flash("Invalid budget month.", "error")
        return redirect(url_for("dashboard"))
    try:
        amount = float(request.form.get("amount", ""))
        if amount < 0 or amount > 100000000:
            raise ValueError
    except ValueError:
        flash("Enter a valid budget amount (zero or more).", "error")
        return redirect(url_for("dashboard", month=month))
    with get_db() as db:
        db.execute("""INSERT INTO budgets(month,amount) VALUES(?,?)
                      ON CONFLICT(month) DO UPDATE SET amount=excluded.amount""", (month, amount))
        db.commit()
    flash("Monthly budget saved.", "success")
    return redirect(url_for("dashboard", month=month))

@app.route("/export")
def export_csv():
    month = request.args.get("month", current_month())
    if not valid_month(month):
        month = current_month()
    with get_db() as db:
        rows = db.execute("""SELECT expense_date,title,category,amount,notes FROM expenses
                             WHERE substr(expense_date,1,7)=? ORDER BY expense_date""", (month,)).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Title", "Category", "Amount (INR)", "Notes"])
    for row in rows:
        writer.writerow([row["expense_date"], row["title"], row["category"], row["amount"], row["notes"]])
    response = make_response("\\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = f"attachment; filename=expenses-{month}.csv"
    return response

@app.errorhandler(404)
def not_found(_):
    return render_template("404.html"), 404

if __name__ == "__main__":
    init_db()
    app.run(debug=True)
