"""
daily_check.py
Runs every day at 3am. Pulls live balances from all linked bank accounts,
reviews upcoming bills, and generates a payment advisory report.

Usage:
    python daily_check.py [--vault-password PASSWORD]
"""

import os
import sys
import json
import argparse
import base64
import getpass
from pathlib import Path
from datetime import date, datetime
from dotenv import load_dotenv

load_dotenv()

# ── Paths ───────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
TOKENS_DIR = BASE_DIR / "tokens"
TOKENS_FILE = TOKENS_DIR / "tokens.enc"
REPORT_FILE = BASE_DIR / "reports" / f"report_{date.today().isoformat()}.md"

# ── Plaid setup ─────────────────────────────────────────────────────────────
import plaid
from plaid.api import plaid_api
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.accounts_balance_get_request import AccountsBalanceGetRequest

PLAID_ENV = os.getenv("PLAID_ENV", "sandbox")
CLIENT_ID = os.getenv("PLAID_CLIENT_ID")

if PLAID_ENV == "production":
    SECRET = os.getenv("PLAID_PRODUCTION_SECRET")
    host = plaid.Environment.Production
else:
    SECRET = os.getenv("PLAID_SANDBOX_SECRET")
    host = plaid.Environment.Sandbox

configuration = plaid.Configuration(
    host=host,
    api_key={"clientId": CLIENT_ID, "secret": SECRET},
)
api_client = plaid.ApiClient(configuration)
client = plaid_api.PlaidApi(api_client)


# ── Token decryption ─────────────────────────────────────────────────────────
def _get_key(password: str) -> bytes:
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes

    salt_file = TOKENS_DIR / "salt.bin"
    if not salt_file.exists():
        raise FileNotFoundError("No token vault found. Run connect_banks.py first.")
    salt = salt_file.read_bytes()
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480000)
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def load_tokens(password: str) -> dict:
    from cryptography.fernet import Fernet, InvalidToken

    if not TOKENS_FILE.exists():
        return {}
    key = _get_key(password)
    f = Fernet(key)
    try:
        return json.loads(f.decrypt(TOKENS_FILE.read_bytes()))
    except InvalidToken:
        print("❌ Wrong vault password.")
        sys.exit(1)


# ── Balance fetching ─────────────────────────────────────────────────────────
def fetch_all_balances(tokens: dict) -> list:
    """Pull current balances for all linked accounts."""
    all_accounts = []
    for bank_name, token_data in tokens.items():
        access_token = token_data["access_token"]
        try:
            req = AccountsBalanceGetRequest(access_token=access_token)
            resp = client.accounts_balance_get(req)
            for acct in resp["accounts"]:
                bal = acct["balances"]
                all_accounts.append({
                    "bank": bank_name,
                    "name": acct["name"],
                    "official_name": acct.get("official_name", ""),
                    "type": str(acct["type"]),
                    "subtype": str(acct.get("subtype", "")),
                    "current_balance": bal.get("current") or 0,
                    "available_balance": bal.get("available") or bal.get("current") or 0,
                    "limit": bal.get("limit"),
                    "currency": bal.get("iso_currency_code", "USD"),
                })
        except Exception as e:
            all_accounts.append({
                "bank": bank_name,
                "name": "ERROR",
                "type": "error",
                "subtype": "",
                "current_balance": 0,
                "available_balance": 0,
                "limit": None,
                "currency": "USD",
                "error": str(e),
            })
    return all_accounts


# ── Advisory logic ───────────────────────────────────────────────────────────
def generate_advisory(accounts: list, expenses: dict) -> str:
    from expenses import bills_due_soon, total_monthly_fixed, monthly_income

    today = date.today()

    # Separate checking/savings from credit cards
    liquid = [a for a in accounts if a["type"] in ("depository",)]
    credit = [a for a in accounts if a["type"] in ("credit",)]

    total_liquid = sum(a["available_balance"] for a in liquid)
    total_credit_balance = sum(a["current_balance"] for a in credit)

    monthly_fixed = total_monthly_fixed(expenses)
    income = monthly_income(expenses)
    upcoming_bills = bills_due_soon(expenses, days_ahead=14)
    urgent_bills = [b for b in upcoming_bills if b["days_until"] <= 3 and not b["autopay"]]
    amount_due_soon = sum(b["amount"] for b in upcoming_bills if not b["autopay"])

    # Overdraft risk assessment
    projected_balance = total_liquid - amount_due_soon
    overdraft_risk = projected_balance < 200  # <$200 buffer is a warning

    lines = [
        f"# 💰 Daily Budget Report — {today.strftime('%A, %B %d, %Y')}",
        "",
        "## Account Balances",
    ]

    for acct in liquid:
        emoji = "🏦" if acct["subtype"] == "checking" else "💵"
        err = f" ⚠️ {acct.get('error','')}" if acct.get("error") else ""
        lines.append(
            f"- {emoji} **{acct['bank']} — {acct['name']}**: "
            f"${acct['available_balance']:,.2f} available / ${acct['current_balance']:,.2f} current{err}"
        )

    for acct in credit:
        utilization = ""
        if acct["limit"]:
            pct = (acct["current_balance"] / acct["limit"]) * 100
            utilization = f" ({pct:.0f}% utilized)"
        lines.append(
            f"- 💳 **{acct['bank']} — {acct['name']}**: "
            f"${acct['current_balance']:,.2f} balance / ${acct['limit'] or 0:,.2f} limit{utilization}"
        )

    lines += [
        "",
        f"**Total liquid available: ${total_liquid:,.2f}**",
        f"**Total credit card debt: ${total_credit_balance:,.2f}**",
        "",
        "## Upcoming Bills (next 14 days)",
    ]

    if upcoming_bills:
        for b in upcoming_bills:
            auto = " ✅ autopay" if b["autopay"] else " ⚡ ACTION NEEDED"
            acct_note = f" from {b['account']}" if b.get("account") else ""
            lines.append(
                f"- **{b['due_date']}** ({b['days_until']}d) — {b['name']}: "
                f"${b['amount']:,.2f}{acct_note}{auto}"
            )
    else:
        lines.append("- No bills due in the next 14 days.")

    lines += ["", "## Advisory"]

    if overdraft_risk:
        lines.append(
            f"⚠️ **OVERDRAFT RISK**: After paying upcoming bills, projected balance "
            f"is **${projected_balance:,.2f}**. Consider transferring funds before bills hit."
        )
    else:
        lines.append(
            f"✅ After upcoming bills (${amount_due_soon:,.2f}), projected balance: "
            f"**${projected_balance:,.2f}** — you're in good shape."
        )

    if urgent_bills:
        lines.append("\n⚡ **Pay these NOW (due within 3 days, no autopay):**")
        for b in urgent_bills:
            lines.append(f"  - {b['name']}: ${b['amount']:,.2f} due {b['due_date']}")

    # Monthly snapshot
    lines += [
        "",
        "## Monthly Snapshot",
        f"- Estimated monthly income: ${income:,.2f}",
        f"- Fixed monthly expenses:   ${monthly_fixed:,.2f}",
        f"- Discretionary budget:     ${income - monthly_fixed:,.2f}",
    ]

    lines += [
        "",
        "---",
        f"*Generated {datetime.now().strftime('%Y-%m-%d %H:%M')} by Budget Tool*",
        "",
        "> Open Claude and ask: **'What should I pay today?'** or **'Can I afford $X?'**",
    ]

    return "\n".join(lines)


# ── Main ─────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Daily budget check")
    parser.add_argument("--vault-password", help="Token vault password (or set VAULT_PASSWORD env var)")
    args = parser.parse_args()

    password = (
        args.vault_password
        or os.getenv("VAULT_PASSWORD")
        or getpass.getpass("Vault password: ")
    )

    print(f"[{datetime.now().isoformat()}] Starting daily budget check...")

    # Load tokens and fetch balances
    tokens = load_tokens(password)
    if not tokens:
        print("No bank accounts linked. Run connect_banks.py first.")
        sys.exit(0)

    print(f"  Fetching balances from {len(tokens)} linked institution(s)...")
    accounts = fetch_all_balances(tokens)

    # Load expenses
    sys.path.insert(0, str(BASE_DIR))
    import expenses as exp_module
    expenses = exp_module.load()

    # Generate report
    report = generate_advisory(accounts, expenses)

    # Save report
    REPORT_FILE.parent.mkdir(exist_ok=True)
    REPORT_FILE.write_text(report)
    print(f"  ✅ Report saved: {REPORT_FILE}")

    # Print to stdout (captured by scheduler / Claude session)
    print("\n" + "=" * 60)
    print(report)
    print("=" * 60)


if __name__ == "__main__":
    main()
