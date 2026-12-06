"""Weekly status reports (objective 6).

Code computes every fact (this week vs the previous snapshot); the LLM only
writes the narrative from those facts. A grounding check rejects narrative
that mentions a number or date not present in the facts, and the model is
asked to correct it. RAG status is computed by code, never by the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel, Field

from . import llm
from .config import get_settings
from .models import Project, RiskStatus, StatusReport, Task, TaskStatus
from .risks import level_of
from .scheduling import WorkCalendar
from .store import Store
from .tracking import ProgressSummary, summarize

# ---------- facts ----------

@dataclass
class ReportFacts:
    project: Project
    now: ProgressSummary
    prev: ProgressSummary | None
    prev_label: str
    completed: list[Task] = field(default_factory=list)
    started: list[Task] = field(default_factory=list)
    newly_blocked: list[Task] = field(default_factory=list)
    next_week: list[Task] = field(default_factory=list)
    new_risks: list = field(default_factory=list)
    closed_risks: list = field(default_factory=list)

    def text(self) -> str:
        """Plain-text fact sheet: the only source the LLM may use."""
        p, n, v = self.project, self.now, self.prev
        spi = f"{n.ev.spi:.2f}" if n.ev.spi is not None else "n/a"
        lines = [
            f"Project: {p.name}", f"Status date: {n.as_of}", f"Overall status (RAG): {n.rag}",
            f"Percent complete: {n.percent_complete:.1f}%",
            f"Planned percent complete by now: {100 * n.ev.pv / n.ev.bac if n.ev.bac else 0:.1f}%",
            f"SPI: {spi}",
            f"Schedule variance: {n.ev.sv:+.1f} person-days",
            f"Forecast finish: {n.forecast_finish}",
            f"Baseline finish: {n.baseline_finish}",
            f"Slip vs baseline: {n.slip_workdays} working days",
            f"Deadline: {n.deadline}",
            f"Working days forecast past deadline: "
            f"{max(0, p.schedule.overrun_workdays if p.schedule else 0):g}",
            f"Tasks: {len(n.done)} done, {len(n.in_progress)} in progress, "
            f"{len(n.blocked)} blocked, {len(p.tasks)} total",
            f"Budget: ${p.input.budget:,.0f}; earned value ${n.ev.ev * n.ev.usd_per_day:,.0f}",
        ]
        if v:
            vspi = f"{v.ev.spi:.2f}" if v.ev.spi is not None else "n/a"
            lines += [f"Previous report ({self.prev_label}, status date {v.as_of}): "
                      f"{v.percent_complete:.1f}% complete, SPI {vspi}, forecast finish "
                      f"{v.forecast_finish}, RAG {v.rag}",
                      f"Change in percent complete: {n.percent_complete - v.percent_complete:+.1f} points"]
        else:
            lines.append("Previous report: none (first report)")

        def tasks(title: str, ts: list[Task], fmt) -> None:
            lines.append(f"{title} ({len(ts)}):")
            lines.extend(f"  - {fmt(t)}" for t in ts) if ts else lines.append("  - none")

        def who(t: Task) -> str:
            return f" [{t.assignee}]" if t.assignee else ""

        tasks("Completed since previous report", self.completed,
              lambda t: f"{t.id} {t.name}{who(t)}, finished {t.actual_finish}"
              + (f" (baseline {t.baseline_finish})" if t.baseline_finish else ""))
        tasks("Started since previous report", self.started,
              lambda t: f"{t.id} {t.name}{who(t)}, {t.percent_complete:g}% done")
        tasks("In progress", n.in_progress,
              lambda t: f"{t.id} {t.name}{who(t)}, {t.percent_complete:g}% done, "
                        f"forecast finish {t.early_finish}")
        tasks("Blocked", n.blocked,
              lambda t: f"{t.id} {t.name}{who(t)}"
              + (f": {t.notes.splitlines()[-1]}" if t.notes else ""))
        tasks("Overdue (past baseline finish, not done)", n.overdue,
              lambda t: f"{t.id} {t.name}{who(t)}, baseline finish {t.baseline_finish}, "
                        f"{t.percent_complete:g}% done")
        tasks("Scheduled for the next 5 working days", self.next_week,
              lambda t: f"{t.id} {t.name}{who(t)}, {t.early_start} to {t.early_finish}")
        lines.append("Milestones:")
        lines.extend(f"  - {m.name}: target {m.target}, forecast {m.forecast or 'n/a'}, "
                     f"{m.status}, {m.tasks_done}/{m.tasks_total} tasks done"
                     for m in n.milestones)
        open_risks = sorted((r for r in p.risks if r.status != RiskStatus.closed),
                            key=lambda r: -r.score)
        lines.append(f"Open risks ({len(open_risks)}), highest first:")
        lines.extend(f"  - {r.title} (score {r.score}, {level_of(r.score)}; owner "
                     f"{r.owner or 'unassigned'}): {r.evidence or r.description}"
                     + (f" Mitigation: {r.mitigation}" if r.mitigation else "")
                     for r in open_risks[:8])
        lines.append("New risks since previous report: "
                     + (", ".join(r.title for r in self.new_risks) or "none"))
        lines.append("Risks closed since previous report: "
                     + (", ".join(r.title for r in self.closed_risks) or "none"))
        return "\n".join(lines)


def previous_snapshot(store: Store, project_id: str, as_of: date) -> tuple[Project | None, str]:
    """Latest snapshot with a status date before `as_of`, else the baseline."""
    best, label_best, baseline, label_base = None, "", None, ""
    for _, label, snap in store.snapshots(project_id):
        sd = snap.schedule.status_date if snap.schedule else None
        if sd and sd < as_of and (best is None or sd >= best.schedule.status_date):
            best, label_best = snap, label
        if label.startswith("baseline"):
            baseline, label_base = snap, label
    return (best, label_best) if best else (baseline, label_base)


def gather(project: Project, as_of: date, prev: Project | None, prev_label: str = "") -> ReportFacts:
    now = summarize(project, as_of)
    prev_sum = None
    if prev is not None and prev.schedule and prev.schedule.status_date:
        prev_sum = summarize(prev, prev.schedule.status_date)
    before = {t.id: t for t in prev.tasks} if prev else {}

    def was(tid: str, status: TaskStatus) -> bool:
        return tid in before and before[tid].status == status

    cal = WorkCalendar(project.input.start_date, project.input.holidays)
    horizon = cal.day(cal.index_of(as_of) + 5)
    prev_open = {r.id for r in prev.risks if r.status != RiskStatus.closed} if prev else set()
    cur_open = {r.id for r in project.risks if r.status != RiskStatus.closed}
    return ReportFacts(
        project=project, now=now, prev=prev_sum, prev_label=prev_label,
        completed=[t for t in now.done if not was(t.id, TaskStatus.done)],
        started=[t for t in project.tasks if t.status == TaskStatus.in_progress
                 and (not before or was(t.id, TaskStatus.not_started))],
        newly_blocked=[t for t in now.blocked if not was(t.id, TaskStatus.blocked)],
        next_week=sorted([t for t in project.tasks if t.status != TaskStatus.done
                          and t.early_start and t.early_start < horizon],
                         key=lambda t: (t.early_start, t.id)),
        new_risks=[r for r in project.risks if r.id in cur_open - prev_open] if prev else [],
        closed_risks=[r for r in project.risks if r.id in prev_open - cur_open],
    )


# ---------- grounding ----------

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MDAY = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", re.I)
_NUM = re.compile(r"(?<![\w.])[$]?\d[\d,]*(?:\.\d+)?%?")
_TASK_ID = re.compile(r"\b\d+(?:\.\d+)+\b")


def _numbers(text: str) -> set[float]:
    out = set()
    for tok in _NUM.findall(text):
        try:
            out.add(float(tok.strip("$%").replace(",", "")))
        except ValueError:
            pass
    return out


def grounding_issues(narrative: str, facts: str) -> list[str]:
    """Numbers, dates and task ids in the narrative that the facts don't support."""
    fact_dates = {(int(m), int(d)) for _, m, d in _ISO.findall(facts)}
    fact_ids = set(_TASK_ID.findall(facts))
    fact_nums = set()
    for x in _numbers(_ISO.sub(" ", facts)):
        fact_nums |= {x, round(x), round(x, 1), abs(x), round(abs(x)), round(abs(x), 1)}
    issues = []
    for y, m, d in _ISO.findall(narrative):
        if (int(m), int(d)) not in fact_dates:
            issues.append(f"date {y}-{m}-{d} is not in the facts")
    for mon, d in _MDAY.findall(narrative):
        if (_MONTHS[mon.lower()[:3]], int(d)) not in fact_dates:
            issues.append(f"date '{mon} {d}' is not in the facts")
    for tid in _TASK_ID.findall(narrative):
        if tid not in fact_ids and not _is_plain_number(tid):
            issues.append(f"task id {tid} is not in the facts")
    rest = _MDAY.sub(" ", _ISO.sub(" ", narrative))
    rest = _TASK_ID.sub(lambda m: m.group(0) if _is_plain_number(m.group(0)) else " ", rest)
    for x in _numbers(rest):
        if x not in fact_nums and x not in (0, 1):
            issues.append(f"number {x:g} is not in the facts")
    return sorted(set(issues))


def _is_plain_number(tok: str) -> bool:
    return tok.count(".") == 1


# ---------- narrative ----------

class StatusNarrative(BaseModel):
    executive_summary: str = Field(description="3-5 sentences for the sponsor")
    accomplishments: list[str]
    issues: list[str] = Field(description="Problems and risks that need attention")
    decisions_needed: list[str] = Field(description="Decisions the sponsor must make; may be empty")
    next_steps: list[str]

    def all_text(self) -> str:
        return "\n".join([self.executive_summary, *self.accomplishments, *self.issues,
                          *self.decisions_needed, *self.next_steps])


def write_narrative(facts_text: str, *, model: str | None = None) -> tuple[StatusNarrative, list[str]]:
    msgs = [{"role": "system", "content": llm.load_prompt("system_pm.md")},
            {"role": "user", "content": llm.load_prompt("status_report.md", facts=facts_text)}]
    return llm.structured_with_issues(
        msgs, StatusNarrative, model=model, tag="status_report", retries=2,
        check=lambda n: grounding_issues(n.all_text(), facts_text), accept_failed_check=True)


# ---------- assembly ----------

_RAG = {"red": "RED", "amber": "AMBER", "green": "GREEN"}


def render(f: ReportFacts, n: StatusNarrative, model: str, issues: list[str]) -> str:
    p, now, prev = f.project, f.now, f.prev

    def spi(s):
        return f"{s.ev.spi:.2f}" if s and s.ev.spi is not None else "—"

    rows = [("% complete", f"{now.percent_complete:.1f}%",
             f"{prev.percent_complete:.1f}%" if prev else "—"),
            ("SPI", spi(now), spi(prev)),
            ("Forecast finish", str(now.forecast_finish), str(prev.forecast_finish) if prev else "—"),
            ("Slip vs baseline (working days)", f"{now.slip_workdays:+d}",
             f"{prev.slip_workdays:+d}" if prev else "—"),
            ("Tasks done", f"{len(now.done)}/{len(p.tasks)}",
             f"{len(prev.done)}/{len(p.tasks)}" if prev else "—"),
            ("Open risks (high)",
             f"{sum(r.status != RiskStatus.closed for r in p.risks)} "
             f"({sum(r.status != RiskStatus.closed and r.score >= 15 for r in p.risks)})", "—")]
    out = [f"# Weekly status report — {p.name}", "",
           f"**Status date:** {now.as_of} · **Overall:** {_RAG[now.rag]} · "
           f"**Deadline:** {now.deadline}", "",
           "| Metric | This report | Previous |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    out += ["", "## Summary", "", n.executive_summary, "",
            "## Accomplishments", ""] + [f"- {x}" for x in n.accomplishments]
    if f.completed:
        out += ["", "| Completed | Task | Assignee | Finished | Baseline |", "|---|---|---|---|---|"]
        out += [f"| {t.id} | {t.name} | {t.assignee or '—'} | {t.actual_finish} | "
                f"{t.baseline_finish or '—'} |" for t in f.completed]
    out += ["", "## Issues and risks", ""] + [f"- {x}" for x in n.issues]
    top = sorted((r for r in p.risks if r.status != RiskStatus.closed), key=lambda r: -r.score)[:5]
    if top:
        out += ["", "| Score | Risk | Owner | Mitigation |", "|---:|---|---|---|"]
        out += [f"| {r.score} | {r.title} | {r.owner or '—'} | {r.mitigation or '—'} |" for r in top]
    if n.decisions_needed:
        out += ["", "## Decisions needed", ""] + [f"- {x}" for x in n.decisions_needed]
    out += ["", "## Next week", ""] + [f"- {x}" for x in n.next_steps]
    if f.next_week:
        out += ["", "| Task | Assignee | Start | Finish |", "|---|---|---|---|"]
        out += [f"| {t.id} {t.name} | {t.assignee or '—'} | {t.early_start} | {t.early_finish} |"
                for t in f.next_week[:15]]
    out += ["", "## Milestones", "", "| Milestone | Target | Forecast | Status |", "|---|---|---|---|"]
    out += [f"| {m.name} | {m.target} | {m.forecast or '—'} | {m.status.replace('_', ' ')} |"
            for m in now.milestones]
    out += ["", "---",
            f"_Figures and RAG status are computed from project data. Narrative written by "
            f"{model} from those figures and checked for unsupported numbers and dates._"]
    if issues:
        out.append("_Note: unverified in narrative: " + "; ".join(issues) + "._")
    return "\n".join(out)


def generate_report(project: Project, as_of: date, *, store: Store | None = None,
                    model: str | None = None, assess_risks: bool = True) -> StatusReport:
    """Full weekly report: refresh risks, gather facts, write and check the narrative,
    save the report and a snapshot."""
    store = store or Store()
    prev, label = previous_snapshot(store, project.id, as_of)
    if assess_risks:
        from .risks import assess
        assess(project, as_of=as_of, model=model)
    facts = gather(project, as_of, prev, label)
    narrative, issues = write_narrative(facts.text(), model=model)
    used = model or get_settings().model
    report = StatusReport(as_of=as_of, rag=facts.now.rag, model=used, grounding_issues=issues,
                          markdown=render(facts, narrative, used, issues))
    project.reports = [r for r in project.reports if r.as_of != as_of] + [report]
    store.save(project)
    store.snapshot(project, f"report {as_of}")
    return report
