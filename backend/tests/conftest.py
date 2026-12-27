"""Release each test's pooled SQLite connections before the next event loop."""
import asyncio

import pytest


@pytest.fixture(autouse=True)
def close_test_databases(monkeypatch):
    from app.models import db

    engines = []
    create_engine = db.create_async_engine

    def track_engine(*args, **kwargs):
        engine = create_engine(*args, **kwargs)
        engines.append(engine)
        return engine

    monkeypatch.setattr(db, "create_async_engine", track_engine)
    yield
    for engine in engines:
        asyncio.run(engine.dispose())
