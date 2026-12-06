"""Operational endpoints: probes, demo seeding, missing-API-key handling."""

import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pm_agent import api, llm
from pm_agent.models import Project
from pm_agent.store import Store

FIXTURE = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "campus_sim.json"
SEED_ID = "afca6e81"


@pytest.fixture
def client():
    return TestClient(api.app)


@pytest.fixture(autouse=True)
def fresh_seed_flag(monkeypatch):
    """Each test starts unseeded; monkeypatch restores the flag afterwards."""
    monkeypatch.setattr(api, "_seeded", False)


def _reset_seeded_flag():
    """Reset the process-level 'already seeded' flag (name not fixed by the plan)."""
    for name in ("_seeded", "_SEEDED", "_seed_done", "_seed_attempted"):
        if hasattr(api, name):
            setattr(api, name, False)


def test_healthz_ok_even_when_store_is_broken(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(api, "Store", boom)
    r = client.get("/healthz")
    assert r.status_code == 200


def test_ready_ok_on_sqlite(client):
    assert client.get("/ready").status_code == 200


def test_ready_503_on_unreachable_postgres_without_leaking_password(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:s3cret@127.0.0.1:1/x")
    r = client.get("/ready")
    assert r.status_code == 503
    assert "s3cret" not in r.text


def test_seed_is_idempotent_across_calls_and_flag_resets(monkeypatch):
    monkeypatch.setenv("PM_SEED_DEMO", "1")
    monkeypatch.setenv("PM_SEED_FILE", str(FIXTURE))
    api._ensure_seeded()
    api._ensure_seeded()
    _reset_seeded_flag()
    api._ensure_seeded()
    rows = Store().list()
    assert [r[0] for r in rows] == [SEED_ID]


def test_missing_key_returns_503_and_app_stays_healthy(client, monkeypatch, project_input):
    monkeypatch.setattr(llm, "_client", None)
    p = Project(input=project_input)
    Store().save(p)
    r = client.post(f"/api/projects/{p.id}/design", json={})
    assert r.status_code == 503
    assert "no OpenRouter API key configured" in r.json()["detail"]
    assert client.get("/healthz").status_code == 200


def test_llm_log_is_written_under_pm_data_dir(tmp_path):
    llm._log({"tag": "t", "model": "m"})
    log = tmp_path / "llm_calls.jsonl"
    assert log.exists()
    assert json.loads(log.read_text().splitlines()[-1])["tag"] == "t"


def _seed_env(monkeypatch, seed_file=FIXTURE):
    monkeypatch.setenv("PM_SEED_DEMO", "1")
    monkeypatch.setenv("PM_SEED_FILE", str(seed_file))


def test_seed_skipped_when_projects_already_exist(monkeypatch, project_input):
    other = Project(input=project_input)
    Store().save(other)
    _seed_env(monkeypatch)
    api._ensure_seeded()
    assert [r[0] for r in Store().list()] == [other.id]


def test_deleted_demo_is_not_reinserted_on_restart(monkeypatch, project_input):
    _seed_env(monkeypatch)
    api._ensure_seeded()
    Store().save(Project(input=project_input))
    Store().delete(SEED_ID)
    _reset_seeded_flag()  # a restarted process
    api._ensure_seeded()
    assert SEED_ID not in [r[0] for r in Store().list()]


def test_first_seed_fails_then_ready_seeds(client, monkeypatch):
    _seed_env(monkeypatch)
    real_store = api.Store

    def down(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(api, "Store", down)
    with pytest.raises(RuntimeError):
        api._ensure_seeded()
    assert client.get("/ready").status_code == 503
    assert api._seeded is False
    monkeypatch.setattr(api, "Store", real_store)
    assert client.get("/ready").status_code == 200
    assert api._seeded is True
    assert [r[0] for r in Store().list()] == [SEED_ID]


def test_bad_seed_file_is_logged_in_full_and_ready_503(client, monkeypatch, tmp_path, caplog):
    bad = tmp_path / "bad_seed.json"
    bad.write_text("{not json")
    _seed_env(monkeypatch, bad)
    with caplog.at_level(logging.WARNING, logger="pm_agent"):
        assert client.get("/ready").status_code == 503
    rec = next(r for r in caplog.records if "demo seed file" in r.getMessage())
    assert str(bad) in rec.getMessage()
    assert rec.exc_info is not None


def test_seed_message_is_logged_at_info(monkeypatch, caplog):
    _seed_env(monkeypatch)
    with caplog.at_level(logging.INFO, logger="pm_agent"):
        api._ensure_seeded()
    assert any(f"seeded demo project {SEED_ID}" in r.getMessage() for r in caplog.records)


def test_llm_error_returns_generic_502_and_logs_detail(client, monkeypatch, project_input,
                                                       caplog):
    from pm_agent import design

    def fail(*a, **k):
        raise llm.LLMError("provider said: key sk-or-XYZ rejected")
    monkeypatch.setattr(design, "generate_design", fail)
    p = Project(input=project_input)
    Store().save(p)
    with caplog.at_level(logging.WARNING, logger="pm_agent"):
        r = client.post(f"/api/projects/{p.id}/design", json={})
    assert r.status_code == 502
    assert r.json() == {"detail": "AI provider request failed"}
    assert "sk-or-XYZ" not in r.text
    assert any("sk-or-XYZ" in rec.getMessage() for rec in caplog.records)


def test_clip_strips_control_and_format_chars_and_caps_length():
    out = api._clip("a\nb\u202ec\u2028d" + "x" * 500, limit=20)
    assert "\n" not in out and "\u202e" not in out and "\u2028" not in out
    assert len(out) == 23 and out.endswith("...")


# ---------------------------------------------------------------- SPA catch-all

@pytest.fixture
def spa_client(tmp_path, monkeypatch):
    """The real spa() handler over a fake build, so the test runs without web/dist."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>index</title>")
    (dist / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("TOP-SECRET")
    monkeypatch.setattr(api, "DIST", dist)
    app = FastAPI()
    app.get("/{path:path}")(api.spa)
    return TestClient(app)


def test_spa_serves_files_and_falls_back_to_index(spa_client):
    assert spa_client.get("/favicon.svg").text == "<svg/>"
    r = spa_client.get("/projects/abc")
    assert "index" in r.text
    assert r.headers["cache-control"] == "no-cache"


UP = 30  # more '..' than any tmp_path is deep, so the walk reaches /


@pytest.mark.parametrize("raw", [
    "/%2e%2e/secret.txt",
    "/" + "%2e%2e/" * UP + "etc/passwd",
    "/..%2fsecret.txt",
    "/" + "..%2f" * UP + "etc%2fpasswd",
    "/assets/..%2f..%2fsecret.txt",
])
def test_spa_rejects_path_traversal(spa_client, raw):
    # httpx would collapse literal dot segments, so send the raw target as-is.
    r = spa_client.get(raw)
    assert r.status_code == 200
    assert "TOP-SECRET" not in r.text
    assert "root:" not in r.text
    assert "index" in r.text


@pytest.mark.parametrize("raw", ["/%00", "/x%00y.js"])
def test_spa_nul_byte_falls_back_to_index(spa_client, raw):
    r = spa_client.get(raw)
    assert r.status_code == 200
    assert "index" in r.text


@pytest.mark.parametrize("path", ["../secret.txt", "../" * UP + "etc/passwd", "/etc/passwd"])
def test_spa_handler_confines_decoded_paths(spa_client, path):
    r = api.spa(path)
    assert Path(r.path).resolve() == (api.DIST / "index.html").resolve()
