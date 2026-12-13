"""Tests for gateway/auth.py: API key -> user + role, keys stored only as hashes."""

import pytest

from gateway.auth import (
    Authenticator,
    Caller,
    UsersFileError,
    hash_key,
    load_users,
    make_key,
    save_new_key,
)


@pytest.fixture
def users_file(tmp_path):
    return tmp_path / "users.yaml"


def test_new_key_is_stored_only_as_a_hash(users_file):
    key = save_new_key(users_file, "vani", "viewer")
    text = users_file.read_text()
    assert key not in text
    assert hash_key(key) in text
    assert key.startswith("tb_") and len(key) > 40


def test_valid_key_gives_user_and_role(users_file):
    key = save_new_key(users_file, "vani", "viewer")
    auth = Authenticator.from_file(users_file)
    assert auth.authenticate(f"Bearer {key}") == Caller("vani", "viewer")


@pytest.mark.parametrize(
    "header",
    [None, "", "Bearer", "Bearer ", "Basic abc", "Bearer tb_wrong-key", "tb_no-bearer-prefix"],
)
def test_missing_or_wrong_key_gives_no_caller(users_file, header):
    save_new_key(users_file, "vani", "viewer")
    assert Authenticator.from_file(users_file).authenticate(header) is None


def test_new_key_replaces_the_old_one(users_file):
    old_key = save_new_key(users_file, "vani", "viewer")
    new_key = save_new_key(users_file, "vani", "sales")
    auth = Authenticator.from_file(users_file)
    assert auth.authenticate(f"Bearer {old_key}") is None
    assert auth.authenticate(f"Bearer {new_key}") == Caller("vani", "sales")
    assert len(load_users(users_file)) == 1


def test_keys_are_random():
    assert len({make_key() for _ in range(100)}) == 100


@pytest.mark.parametrize(
    "content",
    [
        "users: not-a-list",
        "people: []",
        "users:\n  - {name: a, role: viewer}",
        "users:\n  - {name: a, role: viewer, key_sha256: plain-text-key}",
        "users:\n  - {name: a, role: viewer, key_sha256: " + "a" * 64 + ", extra: 1}",
        f"users:\n  - {{name: a, role: viewer, key_sha256: {'a' * 64}}}\n"
        f"  - {{name: a, role: admin, key_sha256: {'b' * 64}}}",
        "users: [",
    ],
)
def test_malformed_users_file_is_an_error(users_file, content):
    users_file.write_text(content)
    with pytest.raises(UsersFileError):
        load_users(users_file)


def test_missing_users_file_is_an_error(tmp_path):
    with pytest.raises(UsersFileError):
        load_users(tmp_path / "nope.yaml")
