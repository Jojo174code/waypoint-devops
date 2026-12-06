"""HTTP API for the web frontend (web/). Thin layer over the domain modules:
every endpoint calls the same tested functions as the CLI.

Run: uv run pm-agent ui   (serves the API and the built frontend)
"""

from __future__ import annotations

import logging
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import llm
from .config import get_settings
from .models import Project, ProjectInput, RiskStatus, TaskStatus
from .store import Store

log = logging.getLogger(__name__)
_seeded = False  # demo project inserted (or already present) in this process


def _ensure_seeded() -> None:
    """Insert the Campus Events demo when PM_SEED_DEMO=1 and the database has no
    projects yet, so a deleted demo is not re-inserted on restart. Safe across
    replicas: insert_if_empty never duplicates the project."""
    global _seeded
    s = get_settings()
    if _seeded or not s.seed_demo:
        return
    try:
        project = Project.model_validate_json(s.seed_file.read_text())
    except (OSError, ValueError):
        # The seed file holds no secrets, so log the full error.
        log.warning("demo seed file %s unusable", s.seed_file, exc_info=True)
        raise
    if Store().insert_if_empty(project):
        log.info("seeded demo project %s", project.id)
    _seeded = True


def _configure_logging() -> None:
    """uvicorn only configures its own loggers; without this, pm_agent INFO
    lines (such as the seed message) never reach kubectl logs."""
    pkg = logging.getLogger("pm_agent")
    if not pkg.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
        pkg.addHandler(h)
        pkg.setLevel(logging.INFO)
        pkg.propagate = False


_CONTROL = {"Cc", "Cf", "Zl", "Zp"}


def _clip(text: str, limit: int = 300) -> str:
    """External text made safe for one log line: control/format chars blanked, capped."""
    clean = "".join(c if unicodedata.category(c) not in _CONTROL else " " for c in text)
    return clean if len(clean) <= limit else clean[:limit] + "..."


@asynccontextmanager
async def _lifespan(_: FastAPI):
    _configure_logging()
    # The DB may not be up yet: log and carry on; /ready retries the seed.
    try:
        _ensure_seeded()
    except Exception as e:
        log.warning("demo seed deferred: %s", type(e).__name__)
    yield


app = FastAPI(title="PM-Agent API", lifespan=_lifespan)

_EMOJI = __import__("re").compile(
    "[\U0001F000-\U0001FAFF\u2600-\u26FF\u2700-\u27BF\u2B50\u2B55\uFE0F\u200D]")


def no_emoji(text: str) -> str:
    """The UI never shows emoji: strip them from stored or model-written text."""
    return _EMOJI.sub("", text).replace("  ", " ")
_jobs: dict[str, dict[str, Any]] = {}
_pool = ThreadPoolExecutor(max_workers=2)
_sessions: dict[str, Any] = {}
_lock = threading.Lock()


def store() -> Store:
    return Store()


@app.exception_handler(KeyError)
async def _not_found(_: Request, e: KeyError):
    return JSONResponse({"detail": str(e).strip("'\"")}, status_code=404)


@app.exception_handler(ValueError)
async def _bad_request(_: Request, e: ValueError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(llm.MissingAPIKey)
async def _no_api_key(_: Request, e: llm.MissingAPIKey):
    return JSONResponse({"detail": str(e)}, status_code=503)


@app.exception_handler(llm.LLMError)
async def _llm_failed(_: Request, e: llm.LLMError):
    # The provider's message can echo request details: keep it in the server log.
    log.warning("AI provider request failed: %s", _clip(str(e)))
    return JSONResponse({"detail": "AI provider request failed"}, status_code=502)


# ---------------------------------------------------------------- probes

@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """Liveness: the process answers. No I/O, so a DB outage never restarts pods."""
    return {"status": "ok"}


@app.get("/ready", include_in_schema=False)
def ready():
    """Readiness: the DB answers (and the demo seed, if enabled, is in place).
    The error is logged by type only and never returned: it may name the DSN."""
    try:
        Store().ping()
        _ensure_seeded()
    except Exception as e:
        log.warning("not ready: %s", type(e).__name__)
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}


# ---------------------------------------------------------------- views

def _branches(p: Project) -> dict[str, str]:
    return {n.id: n.name for n in p.wbs}


def _task_json(p: Project, critical: set[str], work_days: dict[str, float]) -> list[dict]:
    out = []
    for t in p.tasks:
        out.append({
            "id": t.id, "name": t.name, "assignee": t.assignee, "skill": t.skill,
            "status": t.status.value, "percent": t.percent_complete,
            "effort_days": t.duration_days, "work_days": round(work_days.get(t.id, 0), 2),
            "depends_on": t.depends_on, "branch": t.id.split(".")[0],
            "early_start": t.early_start, "early_finish": t.early_finish,
            "baseline_start": t.baseline_start, "baseline_finish": t.baseline_finish,
            "actual_start": t.actual_start, "actual_finish": t.actual_finish,
            "total_float": t.total_float, "critical": t.id in critical, "notes": t.notes,
            "locked": t.assignment_locked})
    return out


def _wbs_json(nodes) -> list[dict]:
    return [{"id": n.id, "name": n.name, "description": n.description,
             "effort": n.estimate.expected if n.estimate else None,
             "children": _wbs_json(n.children)} for n in nodes]


def dashboard(p: Project, as_of: date) -> dict[str, Any]:
    from .resources import member_load, weekly_utilization
    from .risks import level_of
    from .scheduling import durations
    from .tracking import summarize

    summary = None
    milestones: list[dict] = []
    attention = {"blocked": [], "overdue": [], "slipping": [], "upcoming": []}
    if any(t.baseline_finish for t in p.tasks):
        s = summarize(p, as_of)
        summary = {
            "rag": s.rag, "percent_complete": s.percent_complete,
            "planned_percent": 100 * s.ev.pv / s.ev.bac if s.ev.bac else 0,
            "spi": s.ev.spi, "sv": s.ev.sv, "forecast_finish": s.forecast_finish,
            "baseline_finish": s.baseline_finish, "slip_workdays": s.slip_workdays,
            "deadline": s.deadline, "earned_usd": s.ev.ev * s.ev.usd_per_day,
            "counts": {"done": len(s.done), "in_progress": len(s.in_progress),
                       "blocked": len(s.blocked), "total": len(p.tasks)}}
        milestones = [{"name": m.name, "target": m.target, "forecast": m.forecast,
                       "status": m.status, "tasks_done": m.tasks_done,
                       "tasks_total": m.tasks_total} for m in s.milestones]
        attention = {"blocked": [t.id for t in s.blocked], "overdue": [t.id for t in s.overdue],
                     "slipping": [t.id for t in s.slipping], "upcoming": [t.id for t in s.upcoming]}
    elif p.charter:
        milestones = [{"name": m.name, "target": m.target_date, "forecast": None,
                       "status": "planned", "tasks_done": 0, "tasks_total": 0}
                      for m in p.charter.milestones]

    critical = set(p.schedule.critical_path) if p.schedule else set()
    loads = member_load(p, as_of)
    weeks, util = weekly_utilization(p) if p.schedule else ([], {})
    return {
        "id": p.id, "name": p.name, "as_of": as_of,
        "input": p.input.model_dump(mode="json"),
        "schedule": p.schedule.model_dump(mode="json") if p.schedule else None,
        "summary": summary, "milestones": milestones, "attention": attention,
        "branches": [{"id": k, "name": v} for k, v in _branches(p).items()],
        "tasks": _task_json(p, critical, durations(p)),
        "team": [{"name": m.name, "role": m.role, "skills": m.skills,
                  "fte": m.hours_per_week / 40, **{k: (None if v == float("inf") else v)
                                                   for k, v in loads[m.name].items()}}
                 for m in p.input.team],
        "utilization": {"weeks": weeks, "rows": util},
        "risks": [{**r.model_dump(mode="json"), "score": r.score, "level": level_of(r.score)}
                  for r in sorted(p.risks, key=lambda r: (r.status == RiskStatus.closed, -r.score))],
        "reports": [{"as_of": r.as_of, "rag": r.rag, "model": r.model,
                     "created_at": r.created_at, "issues": len(r.grounding_issues)}
                    for r in sorted(p.reports, key=lambda r: r.as_of, reverse=True)],
        "charter": p.charter.model_dump(mode="json") if p.charter else None,
        "scope": p.scope.model_dump(mode="json") if p.scope else None,
        "wbs": _wbs_json(p.wbs),
        "design": p.design.model_dump(mode="json") if p.design else None,
    }


# ---------------------------------------------------------------- projects

@app.get("/api/meta")
def meta() -> dict[str, Any]:
    return {"model": get_settings().model, "llm": llm.STATS, "today": date.today()}


@app.get("/api/projects")
def list_projects() -> list[dict[str, Any]]:
    out = []
    s = store()
    for pid, name, updated in s.list():
        p = s.get(pid)
        out.append({"id": pid, "name": name, "updated_at": updated,
                    "start": p.input.start_date, "end": p.input.end_date,
                    "tasks": len(p.tasks), "status_date": p.schedule.status_date if p.schedule else None})
    return out


@app.get("/api/projects/{pid}")
def get_project(pid: str, as_of: date | None = None) -> dict[str, Any]:
    s = store()
    p = s.get(pid)
    view = dashboard(p, as_of or date.today())
    s.save(p)
    return view


@app.get("/api/projects/{pid}/history")
def history(pid: str) -> list[dict[str, Any]]:
    """Progress over time from saved snapshots (one point per status date)."""
    from .tracking import earned_value
    points: dict[date, dict] = {}
    for _, label, snap in store().snapshots(pid):
        sd = snap.schedule.status_date if snap.schedule else None
        if sd is None:
            continue
        ev = earned_value(snap, sd)
        points[sd] = {"as_of": sd, "percent_complete": ev.percent_complete,
                      "planned_percent": 100 * ev.pv / ev.bac if ev.bac else 0,
                      "spi": ev.spi, "forecast_finish": snap.schedule.finish}
    return [points[k] for k in sorted(points)]


def _run_job(kind: str, fn, *args) -> dict[str, str]:
    jid = uuid.uuid4().hex[:10]
    _jobs[jid] = {"id": jid, "kind": kind, "status": "running", "result": None, "error": None}

    def work():
        try:
            _jobs[jid]["result"] = fn(*args)
            _jobs[jid]["status"] = "done"
        except Exception as e:  # surfaced to the UI
            _jobs[jid]["status"], _jobs[jid]["error"] = "error", str(e)

    _pool.submit(work)
    return {"job_id": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str) -> dict[str, Any]:
    return _jobs[jid]


def _plan(inp: ProjectInput, model: str | None) -> dict[str, str]:
    from .planning import plan_project
    from .resources import level
    from .scheduling import set_baseline
    p = plan_project(inp, model=model)
    level(p)
    set_baseline(p)
    s = store()
    s.save(p)
    s.snapshot(p, "baseline")
    return {"project_id": p.id}


class NewProject(BaseModel):
    input: ProjectInput
    model: str | None = None


@app.post("/api/projects")
def create_project(body: NewProject) -> dict[str, str]:
    """Starts planning in the background (2-4 minutes); poll /api/jobs/{job_id}."""
    return _run_job("plan", _plan, body.input, body.model)


@app.post("/api/projects/{pid}/copy")
def copy_project(pid: str, name: str | None = None) -> dict[str, str]:
    from .models import new_id
    s = store()
    p = s.get(pid)
    p.id = new_id()
    p.input.name = name or f"{p.input.name} (copy)"
    s.save(p)
    return {"project_id": p.id}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str) -> dict[str, bool]:
    store().get(pid)
    store().delete(pid)
    return {"ok": True}


# ---------------------------------------------------------------- tasks & resources

class TaskUpdate(BaseModel):
    as_of: date
    percent: float | None = None
    status: TaskStatus | None = None
    actual_start: date | None = None
    actual_finish: date | None = None
    note: str | None = None


@app.patch("/api/projects/{pid}/tasks/{tid}")
def patch_task(pid: str, tid: str, body: TaskUpdate) -> dict[str, Any]:
    from .tracking import update_task
    s = store()
    p = s.get(pid)
    warnings = update_task(p, tid, as_of=body.as_of, percent=body.percent, status=body.status,
                           actual_start=body.actual_start, actual_finish=body.actual_finish,
                           note=body.note)
    s.save(p)
    return {"warnings": warnings}


class Assign(BaseModel):
    member: str | None
    as_of: date | None = None


@app.post("/api/projects/{pid}/tasks/{tid}/assign")
def assign_task(pid: str, tid: str, body: Assign) -> dict[str, Any]:
    from .resources import assign, level
    s = store()
    p = s.get(pid)
    assign(p, tid, body.member)
    r = level(p, as_of=body.as_of)
    s.save(p)
    return {"finish": r.finish_after}


class AsOf(BaseModel):
    as_of: date | None = None
    refresh: bool = False
    model: str | None = None


@app.post("/api/projects/{pid}/level")
def level_project(pid: str, body: AsOf) -> dict[str, Any]:
    from .resources import level
    s = store()
    p = s.get(pid)
    r = level(p, as_of=body.as_of)
    s.save(p)
    return {"finish_before": r.finish_before, "finish_after": r.finish_after,
            "skill_gaps": [{"task": t, "skill": k, "assigned": m} for t, k, m in r.skill_gaps]}


# ---------------------------------------------------------------- risks & reports (LLM)

@app.post("/api/projects/{pid}/risks/assess")
def assess_risks(pid: str, body: AsOf) -> dict[str, int]:
    from .risks import assess
    s = store()
    p = s.get(pid)
    stats = assess(p, as_of=body.as_of if any(t.baseline_finish for t in p.tasks) else None,
                   refresh_llm=body.refresh, model=body.model)
    s.save(p)
    return stats


@app.post("/api/projects/{pid}/reports")
def create_report(pid: str, body: AsOf) -> dict[str, Any]:
    from .reporting import generate_report
    s = store()
    p = s.get(pid)
    r = generate_report(p, body.as_of or date.today(), store=s, model=body.model)
    return {**r.model_dump(mode="json"), "markdown": no_emoji(r.markdown)}


@app.get("/api/projects/{pid}/reports/{as_of}")
def get_report(pid: str, as_of: date) -> dict[str, Any]:
    for r in store().get(pid).reports:
        if r.as_of == as_of:
            return {**r.model_dump(mode="json"), "markdown": no_emoji(r.markdown)}
    raise HTTPException(404, f"No report for {as_of}")


@app.post("/api/projects/{pid}/design")
def create_design(pid: str, body: AsOf) -> dict[str, Any]:
    """Generate (or regenerate) the system design of the software being built."""
    from .design import generate_design
    s = store()
    p = s.get(pid)
    d = generate_design(p, model=body.model)
    s.save(p)
    return d.model_dump(mode="json")


# ---------------------------------------------------------------- assistant

class ChatIn(BaseModel):
    session_id: str
    message: str
    as_of: date
    model: str | None = None


@app.post("/api/projects/{pid}/chat")
def chat(pid: str, body: ChatIn) -> dict[str, Any]:
    from .agent import AgentSession
    store().get(pid)
    key = f"{pid}:{body.session_id}:{body.as_of}:{body.model}"
    with _lock:
        session = _sessions.get(key)
        if session is None:
            session = _sessions[key] = AgentSession(pid, as_of=body.as_of, model=body.model)
    n = len(session.actions)
    answer = session.ask(body.message)
    return {"answer": no_emoji(answer), "actions": session.actions[n:]}


# ---------------------------------------------------------------- frontend

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def spa(path: str):
    """Serve a built file, or index.html for client-side routes. The resolved
    path must stay inside DIST: the decoded path may contain '..'."""
    root = DIST.resolve()
    try:
        f = (root / path).resolve()
    except (ValueError, OSError):  # e.g. an embedded NUL byte from %00
        f = None
    if path and f is not None and f.is_file() and f.is_relative_to(root):
        return FileResponse(f)
    # index.html must not be cached, or browsers keep loading an old build
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
    app.get("/{path:path}", include_in_schema=False)(spa)
