import os

import pytest

from paper_trail import db
from paper_trail.cli import load_dotenv

load_dotenv()  # so a local `uv run pytest` picks up TEST_DATABASE_URL from .env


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
