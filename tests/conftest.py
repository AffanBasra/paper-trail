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


@pytest.fixture(scope="session")
def generated(tmp_path_factory):
    """The 200 synthetic documents and ground truth for seed 42, made once per test run."""
    from paper_trail.synth.generate import generate

    out = tmp_path_factory.mktemp("gen")
    generate(out, seed=42)
    return out


@pytest.fixture
def loaded(conn, generated):
    """Master data, ground truth and the match's review routing, as `generate` + `load-truth`."""
    from paper_trail.load import load_truth
    from paper_trail.match import three_way_match
    from paper_trail.pipeline import route_match
    from paper_trail.synth.generate import seed_master_data
    from paper_trail.synth.scenario import build_scenario

    seed_master_data(conn, build_scenario(42))
    load_truth(conn, generated)
    route_match(conn, three_way_match(conn))
    return conn
