"""Store behaviour that must hold on both backends (SQLite always; Postgres
when TEST_DATABASE_URL is set)."""

import os
import threading
import time
import uuid
from datetime import datetime

import pytest

from pm_agent import store as store_mod
from pm_agent.models import Project
from pm_agent.store import Store


def _project(project_input, name=None) -> Project:
    inp = project_input.model_copy(update={"name": name} if name else {})
    return Project(input=inp)


@pytest.fixture(params=["sqlite", "postgres"])
def store(request, monkeypatch):
    if request.param == "postgres":
        url = os.environ.get("TEST_DATABASE_URL")
        if not url:
            pytest.skip("TEST_DATABASE_URL not set")
        import psycopg
        # A fresh schema per test, selected through search_path, so the suite
        # never touches existing tables in whatever database the URL names.
        schema = f"waypoint_test_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(f'CREATE SCHEMA "{schema}"')
        sep = "&" if "?" in url else "?"
        monkeypatch.setenv("DATABASE_URL", f"{url}{sep}options=-csearch_path%3D{schema}")
        store_mod._pg_ready.clear()
        yield Store()  # creates the tables inside the new schema
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(f'DROP SCHEMA "{schema}" CASCADE')
        return
    yield Store()


def test_save_get_round_trips_including_datetimes(store, project_input):
    p = _project(project_input)
    saved = store.save(p)
    got = store.get(p.id)
    assert got.model_dump() == saved.model_dump()
    assert isinstance(got.updated_at, datetime)


def test_list_returns_str_tuples_newest_first(store, project_input):
    a = _project(project_input, "first")
    b = _project(project_input, "second")
    store.save(a)
    time.sleep(0.01)  # distinct updated_at; save() stamps datetime.now()
    store.save(b)
    rows = list(store.list())
    assert [r[0] for r in rows] == [b.id, a.id]
    assert all(isinstance(x, str) for r in rows for x in r)
    assert [r[1] for r in rows] == ["second", "first"]


def test_delete_cascades_snapshots(store, project_input):
    p = _project(project_input)
    store.save(p)
    store.snapshot(p, "w1")
    store.delete(p.id)
    assert store.snapshots(p.id) == []
    with pytest.raises(KeyError):
        store.get(p.id)


def test_snapshots_oldest_first_with_datetime_and_label(store, project_input):
    p = _project(project_input)
    store.save(p)
    store.snapshot(p, "one")
    time.sleep(0.01)
    store.snapshot(p, "two")
    snaps = store.snapshots(p.id)
    assert [lbl for _, lbl, _ in snaps] == ["one", "two"]
    assert all(isinstance(t, datetime) for t, _, _ in snaps)
    assert snaps[0][0] <= snaps[1][0]
    assert snaps[0][2].id == p.id


def test_get_missing_id_raises_key_error(store):
    with pytest.raises(KeyError):
        store.get("nope")


def test_insert_if_absent_is_idempotent(store, project_input):
    p = _project(project_input)
    assert store.insert_if_absent(p) is True
    assert store.insert_if_absent(p) is False
    assert len(store.list()) == 1


def test_concurrent_store_init_and_insert_yield_one_row(store, project_input):
    p = _project(project_input)
    if os.environ.get("DATABASE_URL"):
        store_mod._pg_ready.clear()  # force both threads through schema init
    barrier = threading.Barrier(2)
    results, errors = [], []

    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(Store().insert_if_absent(p))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    assert sorted(results) == [False, True]
    assert len(store.list()) == 1


def test_insert_if_empty_only_seeds_an_empty_table(store, project_input):
    first, second = _project(project_input, "a"), _project(project_input, "b")
    assert store.insert_if_empty(first) is True
    assert store.insert_if_empty(first) is False
    assert store.insert_if_empty(second) is False
    assert [r[0] for r in store.list()] == [first.id]


def test_concurrent_insert_if_empty_yields_one_row(store, project_input):
    p = _project(project_input)
    barrier = threading.Barrier(4)
    results, errors = [], []

    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(Store().insert_if_empty(p))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    assert sorted(results) == [False, False, False, True]
    assert len(store.list()) == 1
