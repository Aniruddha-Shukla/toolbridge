"""Step 1 of the pipeline: turns the API key in the Authorization header into a user + role.

Called by gateway.main (the API-key gate in front of /mcp) and by the approvals CLI.
Users live in config/users.yaml, which stores only a SHA-256 hash of each key, never
the key itself (ADR 0007). New keys are made with:

    uv run python -m gateway.auth new-key <user> --role viewer|sales|admin

which saves the hash and prints the key once.
"""

import argparse
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

import yaml

from gateway.settings import DEFAULT_USERS_FILE

KEY_PREFIX = "tb_"
# The roles config/policies.yaml gives rules to. Used only to stop typos in the CLI;
# the policy is what decides what a role may do.
KNOWN_ROLES = ["viewer", "sales", "admin"]
HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")

USERS_FILE_HEADER = """\
# Gateway users: name, role and the SHA-256 hash of their API key (never the key itself).
# Read by gateway/auth.py. Add or replace a user with:
#   uv run python -m gateway.auth new-key <user> --role viewer|sales|admin
# which prints the new key once. All names are made-up demo users.
"""


class UsersFileError(ValueError):
    """config/users.yaml is missing or malformed. The gateway refuses to start."""


@dataclass(frozen=True)
class Caller:
    """Who is making a call. Passed through the pipeline; never sent to the target system."""

    user: str
    role: str


@dataclass(frozen=True)
class UserRecord:
    name: str
    role: str
    key_sha256: str


def hash_key(api_key: str) -> str:
    """SHA-256 of the key, as hex. Keys are long random strings, so a plain hash is enough
    (no slow password hash needed: there is nothing short to guess)."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def make_key() -> str:
    """A new random API key: "tb_" plus 43 URL-safe characters (256 bits)."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def load_users(path: Path) -> list[UserRecord]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise UsersFileError(f"Cannot read {path}: {error}") from error
    if not isinstance(raw, dict) or not isinstance(raw.get("users"), list):
        raise UsersFileError(f"{path} must have a top-level 'users' list")

    users = []
    for entry in raw["users"]:
        if not isinstance(entry, dict) or set(entry) != {"name", "role", "key_sha256"}:
            raise UsersFileError(f"Each user needs exactly name, role, key_sha256: {entry!r}")
        if not HEX_SHA256.match(str(entry["key_sha256"])):
            raise UsersFileError(f"{entry['name']}: key_sha256 must be 64 lowercase hex digits")
        users.append(UserRecord(str(entry["name"]), str(entry["role"]), entry["key_sha256"]))

    names = [user.name for user in users]
    if len(names) != len(set(names)):
        raise UsersFileError(f"{path} lists the same user name twice")
    return users


class Authenticator:
    def __init__(self, users: list[UserRecord]):
        self.users = users

    @classmethod
    def from_file(cls, path: Path) -> "Authenticator":
        return cls(load_users(path))

    def authenticate(self, authorization_header: str | None) -> Caller | None:
        """Return the caller for "Bearer <key>", or None for a missing or unknown key."""
        if not authorization_header or not authorization_header.startswith("Bearer "):
            return None
        presented = hash_key(authorization_header.removeprefix("Bearer ").strip())

        # Compare with every user, without stopping early, using compare_digest, so the
        # time taken does not hint at how close a guessed key came to a real one.
        match = None
        for user in self.users:
            if hmac.compare_digest(presented, user.key_sha256):
                match = user
        return Caller(match.name, match.role) if match else None


def save_new_key(path: Path, user_name: str, role: str) -> str:
    """Add (or replace) a user in the users file with a fresh key. Returns the raw key."""
    users = load_users(path) if path.exists() else []
    key = make_key()
    users = [user for user in users if user.name != user_name]
    users.append(UserRecord(user_name, role, hash_key(key)))
    entries = [{"name": u.name, "role": u.role, "key_sha256": u.key_sha256} for u in users]
    body = yaml.safe_dump({"users": entries}, sort_keys=False)
    path.write_text(USERS_FILE_HEADER + body, encoding="utf-8")
    return key


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage gateway API keys.")
    commands = parser.add_subparsers(dest="command", required=True)
    new_key = commands.add_parser("new-key", help="create or replace a user's API key")
    new_key.add_argument("user")
    new_key.add_argument("--role", required=True, choices=KNOWN_ROLES)
    new_key.add_argument("--file", type=Path, default=DEFAULT_USERS_FILE)
    args = parser.parse_args()

    key = save_new_key(args.file, args.user, args.role)
    print(f"API key for {args.user} ({args.role}). It is shown only once; store it safely:")
    print(key)


if __name__ == "__main__":
    main()
