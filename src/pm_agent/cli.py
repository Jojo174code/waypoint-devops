"""Command-line interface. Grows a command per phase."""

from __future__ import annotations

import json
from datetime import date

import typer

from . import llm
from .config import get_settings
from .store import Store

app = typer.Typer(help="PM-Agent: AI project manager for software projects.",
                  no_args_is_help=True)


def full_markdown(project) -> str:
    from .gantt import mermaid
    from .planning import project_markdown
    from .scheduling import schedule_markdown

    md = project_markdown(project)
    if project.schedule:
        md += "\n" + schedule_markdown(project) + "\n\n### Gantt chart\n\n" + mermaid(project) + "\n"
    if any(t.assignee for t in project.tasks):
        from .resources import workload_markdown
        md += "\n" + workload_markdown(project) + "\n"
    return md


@app.command()
def schedule(project_id: str,
             html: str = typer.Option(None, help="Write an interactive Gantt chart (HTML)"),
             out: str = typer.Option(None, help="Write schedule + Mermaid Gantt as Markdown")) -> None:
    """(Re)compute the CPM schedule and render the Gantt chart."""
    from .gantt import mermaid, write_html
    from .scheduling import schedule_markdown, schedule_project

    store = Store()
    project = store.get(project_id)
    s = schedule_project(project)
    store.save(project)
    md = schedule_markdown(project) + "\n\n" + mermaid(project) + "\n"
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    if html:
        write_html(project, html)
        typer.echo(f"Wrote {html}")
    if not (out or html):
        typer.echo(md)
    typer.echo(f"Finish {s.finish} ({s.duration_workdays:g} working days), "
               f"{len(s.critical_path)} critical tasks, overrun {s.overrun_workdays:g} days.")


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


@app.command()
def baseline(project_id: str) -> None:
    """Freeze the current plan as the baseline for planned-vs-actual tracking."""
    from .scheduling import schedule_project, set_baseline

    store = Store()
    project = store.get(project_id)
    schedule_project(project)
    set_baseline(project)
    store.save(project)
    store.snapshot(project, "baseline")
    typer.echo(f"Baseline set: finish {project.schedule.baseline_finish}.")


@app.command()
def update(project_id: str, task_id: str,
           pct: float = typer.Option(None, "--pct", help="Percent complete 0-100"),
           status: str = typer.Option(None, help="not_started | in_progress | blocked | done"),
           start: str = typer.Option(None, help="Actual start date YYYY-MM-DD"),
           finish: str = typer.Option(None, help="Actual finish date YYYY-MM-DD"),
           note: str = typer.Option(None, help="Free-text note"),
           as_of: str = typer.Option(None, help="Status date (default: today)")) -> None:
    """Record progress on a task."""
    from .tracking import update_task

    store = Store()
    project = store.get(project_id)
    when = _date(as_of) or date.today()
    for w in update_task(project, task_id, as_of=when, percent=pct, status=status,
                         actual_start=_date(start), actual_finish=_date(finish), note=note):
        typer.secho(f"warning: {w}", fg="yellow")
    store.save(project)
    t = project.task(task_id)
    typer.echo(f"{t.id} {t.name}: {t.status.value}, {t.percent_complete:g}%")


@app.command()
def progress(project_id: str,
             as_of: str = typer.Option(None, help="Status date (default: today)"),
             out: str = typer.Option(None, help="Write Markdown to this file"),
             snapshot: bool = typer.Option(False, help="Also save a snapshot for weekly reports")) -> None:
    """Forecast from actual progress: % complete, SPI, milestones, slipping tasks."""
    from .tracking import progress_markdown, summarize

    store = Store()
    project = store.get(project_id)
    when = _date(as_of) or date.today()
    md = progress_markdown(project, summarize(project, when))
    store.save(project)
    if snapshot:
        store.snapshot(project, f"status {when}")
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(md)


@app.command("level")
def level_cmd(project_id: str,
              as_of: str = typer.Option(None, help="Status date: re-level remaining work only"),
              rebaseline: bool = typer.Option(False, help="Make the leveled plan the new baseline"),
              html: str = typer.Option(None, help="Write Gantt + utilization charts (HTML)"),
              out: str = typer.Option(None, help="Write the allocation report as Markdown")) -> None:
    """Assign tasks to team members by skill and level workloads (one task at a time each)."""
    from .resources import level, workload_markdown
    from .scheduling import set_baseline

    store = Store()
    project = store.get(project_id)
    result = level(project, as_of=_date(as_of))
    if rebaseline:
        set_baseline(project)
        store.snapshot(project, "baseline (leveled)")
    store.save(project)
    md = workload_markdown(project, result)
    if html:
        _write_charts(project, html)
        typer.echo(f"Wrote {html}")
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    if not (html or out):
        typer.echo(md)
    typer.echo(f"Leveled: finish {result.finish_before} -> {result.finish_after}; "
               f"{len(result.skill_gaps)} skill gaps.")


@app.command("assign")
def assign_cmd(project_id: str, task_id: str,
               member: str = typer.Argument(None, help="Team member (omit to unassign)")) -> None:
    """Manually assign a task (kept on re-leveling), then re-level."""
    from .resources import assign, level

    store = Store()
    project = store.get(project_id)
    assign(project, task_id, member)
    result = level(project, as_of=project.schedule.status_date if project.schedule else None)
    store.save(project)
    t = project.task(task_id)
    typer.echo(f"{t.id} -> {t.assignee}; finish now {result.finish_after}.")


@app.command()
def risks(project_id: str,
          as_of: str = typer.Option(None, help="Status date (adds progress-based rules)"),
          refresh: bool = typer.Option(False, help="Regenerate AI-identified risks"),
          no_llm: bool = typer.Option(False, "--no-llm", help="Rule-based detection only"),
          model: str = typer.Option(None, help="OpenRouter model slug"),
          out: str = typer.Option(None, help="Write the register as Markdown")) -> None:
    """Update and show the risk register (rules + AI risks and mitigations)."""
    from .risks import assess, register_markdown

    store = Store()
    project = store.get(project_id)
    stats = assess(project, as_of=_date(as_of), use_llm=not no_llm, refresh_llm=refresh,
                   model=model)
    store.save(project)
    md = register_markdown(project)
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(md)
    typer.echo(f"Rules: {stats['rule_new']} new, {stats['rule_closed']} closed · "
               f"AI: {stats['llm_new']} new risks, {stats['mitigated']} mitigations · "
               f"LLM ${llm.STATS['cost_usd']:.4f}")


@app.command()
def design(project_id: str,
           refresh: bool = typer.Option(False, help="Regenerate even if a design exists"),
           model: str = typer.Option(None, help="OpenRouter model slug"),
           out: str = typer.Option(None, help="Write the Mermaid flowchart to a file")) -> None:
    """System design of the software the project builds, as a Mermaid flowchart."""
    from .design import design_mermaid, generate_design

    store = Store()
    project = store.get(project_id)
    if project.design is None or refresh:
        generate_design(project, model=model)
        store.save(project)
    d = project.design
    assert d is not None
    md = f"{d.summary}\n\n```mermaid\n{design_mermaid(d)}\n```\n"
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(md)
    typer.echo(f"{len(d.components)} components, {len(d.connections)} connections · "
               f"LLM ${llm.STATS['cost_usd']:.4f}")


@app.command()
def report(project_id: str,
           as_of: str = typer.Option(None, help="Status date (default: today)"),
           model: str = typer.Option(None, help="OpenRouter model slug"),
           out: str = typer.Option(None, help="Write the report as Markdown")) -> None:
    """Generate the weekly status report (facts from data, narrative by the LLM)."""
    from .reporting import generate_report

    store = Store()
    project = store.get(project_id)
    r = generate_report(project, _date(as_of) or date.today(), store=store, model=model)
    if out:
        with open(out, "w") as f:
            f.write(r.markdown)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(r.markdown)
    note = f", {len(r.grounding_issues)} unverified claims" if r.grounding_issues else ""
    typer.echo(f"Status {r.rag.upper()}{note} · LLM {llm.STATS['calls']:.0f} calls, "
               f"${llm.STATS['cost_usd']:.4f}")


@app.command()
def chat(project_id: str,
         message: str = typer.Argument(None, help="One-shot question (omit for interactive)"),
         as_of: str = typer.Option(None, help="Status date (default: today)"),
         model: str = typer.Option(None, help="OpenRouter model slug")) -> None:
    """Talk to the PM agent about a project (natural-language updates and questions)."""
    from .agent import AgentSession

    session = AgentSession(project_id, as_of=_date(as_of) or date.today(), model=model)
    if message:
        typer.echo(session.ask(message))
        return
    typer.echo(f"PM-Agent on {session._load().name}, status date {session.as_of}. "
               "Ctrl-D to quit.")
    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text:
            typer.echo("\n" + session.ask(text))
    typer.echo(f"\nLLM: {llm.STATS['calls']:.0f} calls, ${llm.STATS['cost_usd']:.4f}")


@app.command()
def ui(port: int = typer.Option(None, help="Port (default: first free from 8501)"),
       build: bool = typer.Option(False, help="Rebuild the frontend first (needs Node/npm)")) -> None:
    """Open the web app (FastAPI + React frontend)."""
    import socket
    import subprocess
    import threading
    import webbrowser
    from pathlib import Path

    import uvicorn

    web = Path(__file__).resolve().parents[2] / "web"
    if build or not (web / "dist" / "index.html").exists():
        typer.echo("Building the frontend…")
        if not (web / "node_modules").exists():
            subprocess.run(["npm", "ci"], cwd=web, check=True)
        subprocess.run(["npm", "run", "build"], cwd=web, check=True)

    def free(p: int) -> bool:
        for fam, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            with socket.socket(fam, socket.SOCK_STREAM) as sock:
                if sock.connect_ex((host, p)) == 0:
                    return False
        return True

    if port is None:
        port = next(p for p in range(8501, 8600) if free(p))
    elif not free(port):
        raise typer.BadParameter(f"port {port} is already in use")
    url = f"http://localhost:{port}"
    typer.echo(f"PM-Agent: {url}")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("pm_agent.api:app", host="127.0.0.1", port=port, log_level="warning")


def _write_charts(project, path: str) -> None:
    import html as _html

    from .gantt import plotly_figure
    from .resources import utilization_figure

    with open(path, "w") as f:
        f.write(f"<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{_html.escape(project.name)}</title></head><body>")
        f.write(plotly_figure(project).to_html(include_plotlyjs="cdn", full_html=False))
        f.write(utilization_figure(project).to_html(include_plotlyjs=False, full_html=False))
        f.write("</body></html>")


@app.command()
def ping(model: str = typer.Option(None, help="OpenRouter model slug")) -> None:
    """Smoke test: one round trip to OpenRouter."""
    msg = llm.chat([{"role": "user", "content": "Reply with exactly: pong"}],
                   model=model, max_tokens=20, tag="ping")
    typer.echo(f"{model or get_settings().model}: {msg['content'].strip()}")
    typer.echo(json.dumps(llm.STATS))


@app.command()
def new(input_file: str = typer.Argument(..., help="Project input JSON (see examples/)"),
        model: str = typer.Option(None, help="OpenRouter model slug"),
        out: str = typer.Option(None, help="Also write the plan as Markdown to this file")) -> None:
    """Plan a new project: charter, scope statement and WBS."""
    from .planning import load_input, plan_project

    inp = load_input(input_file)
    typer.echo(f"Planning {inp.name!r} with {model or get_settings().model} ...")
    project = plan_project(inp, model=model)
    from .resources import level
    from .scheduling import set_baseline
    level(project)
    set_baseline(project)
    store = Store()
    store.save(project)
    store.snapshot(project, "baseline")
    md = full_markdown(project)
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(md)
    typer.echo(f"\nSaved as project {project.id}.  "
               f"LLM: {llm.STATS['calls']:.0f} calls, ${llm.STATS['cost_usd']:.4f}")


@app.command()
def show(project_id: str, out: str = typer.Option(None, help="Write Markdown to this file")) -> None:
    """Show a saved project's charter, scope and WBS."""
    md = full_markdown(Store().get(project_id))
    if out:
        with open(out, "w") as f:
            f.write(md)
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(md)


@app.command()
def copy(project_id: str, name: str = typer.Option(None, help="Name for the copy")) -> None:
    """Duplicate a project (e.g. to try what-if changes or run a simulation)."""
    from .models import new_id

    store = Store()
    project = store.get(project_id)
    project.id = new_id()
    project.input.name = name or f"{project.input.name} (copy)"
    store.save(project)
    typer.echo(f"Copied to {project.id}: {project.name}")


@app.command("list")
def list_projects() -> None:
    """List saved projects."""
    rows = Store().list()
    if not rows:
        typer.echo("No projects yet.")
    for pid, name, updated in rows:
        typer.echo(f"{pid}  {name}  (updated {updated[:16]})")


if __name__ == "__main__":
    app()
