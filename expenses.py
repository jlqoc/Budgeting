"""
expenses.py
Read and update expenses.json programmatically.
Also used by daily_check.py to load the full expense list.
"""

import json
from pathlib import Path
from datetime import date, timedelta
from typing import Optional

EXPENSES_FILE = Path(__file__).parent / "expenses.json"


def load() -> dict:
    return json.loads(EXPENSES_FILE.read_text())


def save(data: dict):
    EXPENSES_FILE.write_text(json.dumps(data, indent=2))


def total_monthly_fixed(data: dict) -> float:
    """Sum all fixed monthly obligations."""
    total = 0.0
    for category in ["housing", "utilities", "insurance", "loans", "subscriptions"]:
        for item in data.get(category, []):
            total += item.get("amount", 0) or 0
    for cc in data.get("credit_cards", []):
        total += cc.get("minimum_payment", 0) or 0
    food = data.get("food", {})
    total += (food.get("groceries_monthly_budget", 0) or 0)
    total += (food.get("dining_out_monthly_budget", 0) or 0)
    for goal in data.get("savings_goals", []):
        total += goal.get("monthly_contribution", 0) or 0
    return total


def bills_due_soon(data: dict, days_ahead: int = 14) -> list:
    """Return bills with due dates within the next N days."""
    today = date.today()
    upcoming = []

    all_bills = (
        data.get("housing", []) +
        data.get("utilities", []) +
        data.get("insurance", []) +
        data.get("loans", []) +
        data.get("credit_cards", []) +
        data.get("subscriptions", []) +
        data.get("other", [])
    )

    for bill in all_bills:
        due_day = bill.get("due_day")
        if not due_day:
            continue
        # Find next occurrence of due_day
        candidate = today.replace(day=due_day)
        if candidate < today:
            # Roll to next month
            if today.month == 12:
                candidate = candidate.replace(year=today.year + 1, month=1)
            else:
                candidate = candidate.replace(month=today.month + 1)
        days_until = (candidate - today).days
        if days_until <= days_ahead:
            amount = bill.get("amount") or bill.get("minimum_payment") or 0
            upcoming.append({
                "name": bill["name"],
                "amount": amount,
                "due_date": candidate.isoformat(),
                "days_until": days_until,
                "autopay": bill.get("autopay", False),
                "account": bill.get("account"),
            })

    return sorted(upcoming, key=lambda x: x["days_until"])


def monthly_income(data: dict) -> float:
    total = 0.0
    for item in data.get("income", []):
        amt = item.get("amount", 0) or 0
        freq = item.get("frequency", "monthly")
        if freq == "biweekly":
            total += amt * 26 / 12
        elif freq == "weekly":
            total += amt * 52 / 12
        elif freq == "monthly":
            total += amt
        elif freq == "semimonthly":
            total += amt * 2
    return total


def print_summary(data: dict):
    income = monthly_income(data)
    fixed = total_monthly_fixed(data)
    remaining = income - fixed
    upcoming = bills_due_soon(data)

    print(f"\n📊 Monthly Summary")
    print(f"   Income:      ${income:>10,.2f}")
    print(f"   Fixed costs: ${fixed:>10,.2f}")
    print(f"   Remaining:   ${remaining:>10,.2f}\n")

    if upcoming:
        print(f"📅 Bills due in next 14 days:")
        for b in upcoming:
            auto = " [autopay]" if b["autopay"] else ""
            print(f"   {b['due_date']} — {b['name']}: ${b['amount']:,.2f}{auto}")
    else:
        print("   No bills due in the next 14 days.")


if __name__ == "__main__":
    data = load()
    print_summary(data)
