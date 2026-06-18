"""
connect_banks.py
Run this once per bank account to link it via Plaid.
Access tokens are stored encrypted in tokens/tokens.enc

Usage:
    python connect_banks.py
"""

import os
import json
import base64
import getpass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ── Plaid client setup ──────────────────────────────────────────────────────
import plaid
from plaid.api import plaid_api
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.products import Products
from plaid.model.country_code import CountryCode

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

# ── Encrypted token storage ─────────────────────────────────────────────────
TOKENS_DIR = Path(__file__).parent / "tokens"
TOKENS_FILE = TOKENS_DIR / "tokens.enc"
KEY_FILE = TOKENS_DIR / "key.key"


def _get_or_create_key(password: str) -> bytes:
    """Derive an encryption key from the user's password."""
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    import hashlib

    TOKENS_DIR.mkdir(exist_ok=True)
    salt_file = TOKENS_DIR / "salt.bin"

    if salt_file.exists():
        salt = salt_file.read_bytes()
    else:
        salt = os.urandom(16)
        salt_file.write_bytes(salt)

    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480000)
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def _load_tokens(password: str) -> dict:
    from cryptography.fernet import Fernet, InvalidToken

    if not TOKENS_FILE.exists():
        return {}
    key = _get_or_create_key(password)
    f = Fernet(key)
    try:
        data = f.decrypt(TOKENS_FILE.read_bytes())
        return json.loads(data)
    except InvalidToken:
        print("❌ Wrong password — cannot decrypt token store.")
        raise SystemExit(1)


def _save_tokens(tokens: dict, password: str):
    from cryptography.fernet import Fernet

    TOKENS_DIR.mkdir(exist_ok=True)
    key = _get_or_create_key(password)
    f = Fernet(key)
    encrypted = f.encrypt(json.dumps(tokens).encode())
    TOKENS_FILE.write_bytes(encrypted)


# ── Plaid Link flow (sandbox shortcut) ─────────────────────────────────────
def create_link_token(user_id: str = "budget-tool-user") -> str:
    req = LinkTokenCreateRequest(
        products=[Products("transactions"), Products("auth")],
        client_name="Budget Tool",
        country_codes=[CountryCode("US")],
        language="en",
        user=LinkTokenCreateRequestUser(client_user_id=user_id),
    )
    resp = client.link_token_create(req)
    return resp["link_token"]


def exchange_public_token(public_token: str) -> dict:
    req = ItemPublicTokenExchangeRequest(public_token=public_token)
    resp = client.item_public_token_exchange(req)
    return {"access_token": resp["access_token"], "item_id": resp["item_id"]}


# ── Sandbox helper: create test public token without a browser ──────────────
def sandbox_create_public_token(institution_id: str = "ins_109508") -> str:
    """Sandbox only — creates a fake public token for testing."""
    from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest

    req = SandboxPublicTokenCreateRequest(
        institution_id=institution_id,
        initial_products=[Products("transactions"), Products("auth")],
    )
    resp = client.sandbox_public_token_create(req)
    return resp["public_token"]


# ── Main flow ───────────────────────────────────────────────────────────────
def main():
    print("\n╔══════════════════════════════════════╗")
    print("║   Budget Tool — Bank Account Linker  ║")
    print("╚══════════════════════════════════════╝\n")

    password = getpass.getpass("Enter your token vault password (new users: choose one now): ")

    tokens = _load_tokens(password)
    print(f"\nCurrently linked accounts: {len(tokens)}")
    for name in tokens:
        print(f"  ✓ {name}")

    print("\nOptions:")
    print("  1. Add a bank account")
    print("  2. Remove a bank account")
    print("  3. List linked accounts")
    print("  4. Exit")
    choice = input("\nChoice: ").strip()

    if choice == "1":
        nickname = input("Nickname for this bank (e.g. 'Chase Checking'): ").strip()

        if PLAID_ENV == "sandbox":
            print("\n[SANDBOX MODE] Creating test bank connection...")
            print("Available sandbox institutions:")
            print("  ins_109508 — First Platypus Bank (checking + savings)")
            print("  ins_109509 — First Gingham Credit Union")
            print("  ins_109510 — Tartan Bank (credit card)")
            inst = input("Institution ID [ins_109508]: ").strip() or "ins_109508"
            public_token = sandbox_create_public_token(inst)
        else:
            print("\n[PRODUCTION MODE]")
            print("Visit: https://cdn.plaid.com/link/v2/stable/link.html")
            print(f"Use link token: {create_link_token()}")
            print("\nAfter linking, Plaid redirects with ?public_token=...")
            public_token = input("Paste the public_token here: ").strip()

        result = exchange_public_token(public_token)
        tokens[nickname] = result
        _save_tokens(tokens, password)
        print(f"\n✅ '{nickname}' linked and saved securely.")

    elif choice == "2":
        if not tokens:
            print("No accounts linked yet.")
        else:
            names = list(tokens.keys())
            for i, n in enumerate(names, 1):
                print(f"  {i}. {n}")
            idx = int(input("Remove which? ")) - 1
            removed = names[idx]
            del tokens[removed]
            _save_tokens(tokens, password)
            print(f"✅ '{removed}' removed.")

    elif choice == "3":
        if not tokens:
            print("No accounts linked yet.")
        else:
            for name, data in tokens.items():
                print(f"  ✓ {name} (item_id: {data['item_id']})")

    print()


if __name__ == "__main__":
    main()
