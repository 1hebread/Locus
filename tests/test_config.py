import logging

import pytest

from locus.config import Settings


@pytest.mark.parametrize("key", ["", "   "])
def test_production_warns_without_encryption_key(caplog, key):
    with caplog.at_level(logging.WARNING, logger="locus.config"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="s" * 40,
            ENCRYPTION_KEY=key,
        )

    assert any("ENCRYPTION_KEY" in record.getMessage() for record in caplog.records)


def test_production_does_not_warn_with_encryption_key(caplog):
    with caplog.at_level(logging.WARNING, logger="locus.config"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="s" * 40,
            ENCRYPTION_KEY="e" * 44,
        )

    assert not any("ENCRYPTION_KEY" in record.getMessage() for record in caplog.records)
