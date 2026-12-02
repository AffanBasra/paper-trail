import os

import pytest

from paper_trail import db


@pytest.fixture
def conn():
    """A fresh, migrated test database. Skips if TEST_DATABASE_URL is not set.

    Uses a separate database so tests never wipe your dev data.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    with db.connect(url) as connection:
        db.reset(connection)
        yield connection
