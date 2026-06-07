"""OAuth + token store for the Schwab Trader API via schwab-py.

Phase 0 deliverable: `make auth` runs this module interactively, saves a token,
then `make smoke` verifies the token by listing account numbers.

Token lives at SCHWAB_TOKEN_PATH (default ~/.tos/schwab_token.json).
schwab-py handles OAuth refresh automatically on every client call.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
import schwab

load_dotenv()

_DEFAULT_TOKEN_PATH = Path.home() / ".tos" / "schwab_token.json"


def _resolve_token_path() -> Path:
    raw = os.environ.get("SCHWAB_TOKEN_PATH", str(_DEFAULT_TOKEN_PATH))
    path = Path(raw).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _creds() -> tuple[str, str, str]:
    api_key = os.environ.get("SCHWAB_API_KEY", "")
    app_secret = os.environ.get("SCHWAB_APP_SECRET", "")
    callback_url = os.environ.get("SCHWAB_CALLBACK_URL", "https://127.0.0.1")
    if not api_key or not app_secret:
        sys.exit(
            "SCHWAB_API_KEY and SCHWAB_APP_SECRET must be set.\n"
            "Copy .env.example → .env and fill in your credentials from developer.schwab.com."
        )
    return api_key, app_secret, callback_url


def get_client() -> schwab.client.Client:
    """Return an authenticated, token-refreshing Schwab client.

    On the first call (no token file), schwab-py opens a browser for OAuth.
    On subsequent calls it loads the stored token and auto-refreshes if needed.
    """
    api_key, app_secret, callback_url = _creds()
    token_path = _resolve_token_path()
    return schwab.auth.easy_client(api_key, app_secret, callback_url, str(token_path))


def run_initial_auth() -> None:
    """Interactive first-time OAuth flow (triggered by `make auth`)."""
    token_path = _resolve_token_path()
    if token_path.exists():
        print(f"Token already exists at {token_path}. Run `make smoke` to verify it.")
        print("Delete the file and re-run `make auth` to force a new login.")
        return

    print("Starting Schwab OAuth flow...")
    print("A browser window will open. Log in and approve access, then paste the redirect URL back.")
    client = get_client()
    _smoke_test(client)


def _smoke_test(client: schwab.client.Client | None = None) -> None:
    if client is None:
        client = get_client()
    resp = client.get_account_numbers()
    resp.raise_for_status()
    accounts = resp.json()
    print(f"\nAuth OK — {len(accounts)} account(s) found:")
    for acct in accounts:
        # hashValue is what the API uses for orders; accountNumber is display only
        print(f"  account: {acct['accountNumber']}  hash: {acct['hashValue']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Schwab OAuth management")
    parser.add_argument("--smoke", action="store_true", help="Verify token with an account-list call")
    args = parser.parse_args()

    if args.smoke:
        _smoke_test()
    else:
        run_initial_auth()


if __name__ == "__main__":
    main()
