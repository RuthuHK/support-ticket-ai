from dataclasses import replace

import pytest

from app import main
from app.config import load_settings


@pytest.fixture(autouse=True)
def temporary_database(monkeypatch, tmp_path):
    """Keep API tests away from data/tickets.db, which a running app may be using."""
    monkeypatch.setattr(main, "load_settings",
                        lambda: replace(load_settings(), db_path=tmp_path / "tickets.db"))
