import base64

import pytest
from cryptography.fernet import Fernet

from locus.config import Settings
from locus.crypto import _derive_fernet_key


def test_derive_keeps_valid_fernet_key():
    key = Fernet.generate_key().decode()
    assert _derive_fernet_key(key) == key.encode()


def test_derive_transcodes_standard_base64_key():
    raw = b"\xff" * 32  # base64 of this contains "/", so a plain Fernet key rejects it
    assert base64.urlsafe_b64decode(_derive_fernet_key(base64.b64encode(raw).decode())) == raw


@pytest.mark.parametrize("key", ['"' + Fernet.generate_key().decode() + '"', "not a key", ""])
def test_derive_always_returns_valid_key(key):
    Fernet(_derive_fernet_key(key))


def test_settings_strip_quotes_from_keys():
    settings = Settings(_env_file=None, SECRET_KEY='"s"', ENCRYPTION_KEY='"e"')
    assert settings.SECRET_KEY == "s"
    assert settings.ENCRYPTION_KEY == "e"
