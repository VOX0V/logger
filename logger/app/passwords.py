"""Password policy and hashing.

- Hashing: Argon2id with explicit parameters (RFC 9106 "low memory" profile).
- Old Werkzeug hashes (pbkdf2/scrypt) remain verifiable; they are replaced by an
  Argon2id hash after the first successful login (see accounts.verify_password).
- No arbitrary composition rule: minimum length, passphrases and pasting allowed.
"""
import re
import secrets

from argon2 import PasswordHasher, Type
from argon2 import exceptions as argon2_errors
from werkzeug.security import check_password_hash

MIN_LENGTH = 15
MAX_LENGTH = 256

_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)
_dummy_hash = None

#  Notoriously weak passwords that would still pass the minimum length.
_COMMON = {
    "passwordpassword", "password1234567", "password12345678", "1234567890123456", "12345678901234567890",
    "qwertyuiopasdfgh", "qwertyuiopasdfghjkl", "azertyuiopqsdfgh", "azertyuiopqsdfghjklm",
    "abcdefghijklmnop", "administrator1234", "administratorpassword", "changemechangeme",
    "changemetoalongrandomvalue", "devchangeme", "motdepassemotdepasse", "iloveyouiloveyou",
    "letmeinletmeinletmein", "welcomewelcomewelcome", "0123456789abcdef",
}
_WEAK_PREFIXES = ("password", "motdepasse", "azerty", "qwerty", "admin", "changeme", "letmein",
                  "welcome", "bonjour", "soleil", "football", "iloveyou")


def _alnum(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def policy_errors(password, username=None):
    """List of reasons why the password is refused (empty = accepted)."""
    errors = []
    if not isinstance(password, str) or password == "":
        return ["Password required."]
    if len(password) < MIN_LENGTH:
        errors.append(f"The password must contain at least {MIN_LENGTH} characters (a passphrase works very well).")
    if len(password) > MAX_LENGTH:
        errors.append(f"The password must not exceed {MAX_LENGTH} characters.")
    if errors:
        return errors
    flat = _alnum(password)
    if len(set(password)) < 6:
        errors.append("This password is too repetitive.")
    if flat in _COMMON or any(flat.startswith(p) and len(flat) <= len(p) + 8 for p in _WEAK_PREFIXES):
        errors.append("This password is too common or predictable.")
    if username and len(username) >= 3 and _alnum(username) and _alnum(username) in flat:
        errors.append("The password must not contain the username.")
    return errors


def check_policy(password, username=None):
    errors = policy_errors(password, username)
    if errors:
        raise ValueError(" ".join(errors))


def hash_password(password):
    return _HASHER.hash(password)


def verify(stored_hash, password):
    """True if the password matches (Argon2id or old Werkzeug hash)."""
    if not stored_hash or not isinstance(password, str) or len(password) > MAX_LENGTH:
        burn(password if isinstance(password, str) else "")
        return False
    try:
        if stored_hash.startswith("$argon2"):
            return _HASHER.verify(stored_hash, password)
        return check_password_hash(stored_hash, password)
    except (argon2_errors.VerifyMismatchError, argon2_errors.VerificationError,
            argon2_errors.InvalidHashError, ValueError):
        return False


def needs_rehash(stored_hash):
    if not stored_hash or not stored_hash.startswith("$argon2id$"):
        return True
    try:
        return _HASHER.check_needs_rehash(stored_hash)
    except argon2_errors.InvalidHashError:
        return True


def burn(password=""):
    """Spend the same time as a real verification (unknown account) so its existence is not revealed."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _HASHER.hash(secrets.token_urlsafe(24))
    try:
        _HASHER.verify(_dummy_hash, (password or "")[:MAX_LENGTH])
    except argon2_errors.Argon2Error:
        pass


def generate_password():
    """Strong random password (24 characters) for CLI initialisation and recovery."""
    return secrets.token_urlsafe(18)
