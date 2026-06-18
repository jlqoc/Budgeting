"""
export_for_dashboard.py
Run after daily_check.py to export account + expense data as JSON
that the dashboard can ingest. Output is saved to reports/latest.json.

Usage:
    python export_for_dashboard.py --vault-password PASSWORD
"""

import os, sys, json, argparse, base64, getpass
from pathlib import Path
from datetime import date
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

import plaid
from plaid.api import plaid_api
from plaid.model.accounts_balance_get_request import AccountsBalanceGetRequest

PLAID_ENV = os.getenv("PLAID_ENV", "sandbox")
CLIENT_ID = os.getenv("PLAID_CLIENT_ID")
SECRET = os.getenv("PLAID_PRODUCTION_SECRET" if PLAID_ENV == "production" else "PLAID_SANDBOX_SECRET")
host = plaid.Environment.Production if PLAID_ENV == "production" else plaid.Environment.Sandbox

configuration = plaid.Configuration(host=host, api_key={"clientId": CLIENT_ID, "secret": SECRET})
api_client = plaid.ApiClient(configuration)
client = plaid_api.PlaidApi(api_client)


def load_tokens(password):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes

    tokens_dir = BASE_DIR / "tokens"
    salt = (tokens_dir / "salt.bin").read_bytes()
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480000)
    key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
    f = Fernet(key)
    return json.loads(f.decrypt((tokens_dir / "tokens.enc").read_bytes()))


def fetch_balances(tokens):
    accounts = []
    for bank_name, td in tokens.items():
        try:
            req = AccountsBalanceGetRequest(access_token=td["access_token"])
            resp = client.accounts_balance_get(req)
            for a in resp["accounts"]:
                bal = a["balances"]
                accounts.append({
                    "bank": bank_name,
                    "name": a["name"],
                    "type": str(a["type"]),
                    "subtype": str(a.get("subtype", "")),
                    "current_balance": bal.get("current") or 0,
                    "available_balance": bal.get("available") or bal.get("current") or 0,
                    "limit": bal.get("limit"),
                })
        except Exception as e:
            print(f"  ⚠️ Error fetching {bank_name}: {e}")
    return accounts


def bills_due_soon(expenses, days=14):
    from datetime import date, timedelta
    today = date.today()
    upcoming = []
    all_bills = (
        expenses.get("housing", []) + expenses.get("utilities", []) +
        expenses.get("insurance", []) + expenses.get("loans", []) +
        expenses.get("credit_cards", []) + expenses.get("subscriptions", []) +
        expenses.get("other", [])
    )
    for b in all_bills:
        due_day = b.get("due_day")
        if not due_day:
            continue
        candidate = today.replace(day=due_day)
        if candidate < today:
            month = today.month % 12 + 1
            year = today.year + (1 if today.month == 12 else 0)
            candidate = candidate.replace(year=year, month=month)
        days_until = (candidate - today).days
        if days_until <= days:
            upcoming.append({
                "name": b["name"],
                "amount": b.get("amount") or b.get("minimum_payment") or 0,
                "due_date": candidate.isoformat(),
                "days_until": days_until,
                "autopay": b.get("autopay", False),
                "account": b.get("account"),
            })
    return sorted(upcoming, key=lambda x: x["days_until"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault-password")
    args = parser.parse_args()
    password = args.vault_password or os.getenv("VAULT_PASSWORD") or getpass.getpass("Vault password: ")

    tokens = load_tokens(password)
    accounts = fetch_balances(tokens)

    import expenses as exp_mod
    expenses = exp_mod.load()
    bills = bills_due_soon(expenses)

    output = {
        "generated": date.today().isoformat(),
        "accounts": accounts,
        "expenses": expenses,
        "bills": bills,
    }

    out_file = BASE_DIR / "reports" / "latest.json"
    out_file.parent.mkdir(exist_ok=True)
    out_file.write_text(json.dumps(output, indent=2))
    print(f"✅ Dashboard data exported to {out_file}")
    print(f"   {len(accounts)} accounts, {len(bills)} upcoming bills")


if __name__ == "__main__":
    main()
