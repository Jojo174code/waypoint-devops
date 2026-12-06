"""Risk management (objective 5).

Two sources feed one risk register:
- Rules (code): measurable problems in the schedule, staffing and progress
  (deadline overrun, overallocation, skill gaps, single points of failure,
  slipping critical work, low SPI, blocked tasks, late milestones). Re-running
  updates them, and closes them when the condition clears.
- LLM: project-specific risks from the description, charter and plan, plus a
  mitigation and owner for every open risk.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, Field

from . import llm
from .models import Project, Risk, RiskStatus, TaskStatus
from .planning import describe
from .resources import member_load
from .scheduling import EPS
from .tracking import ProgressSummary, summarize

# ---------- rule-based detection ----------

@dataclass
class Finding:
    key: str            # stable id, e.g. "overallocated:Dev"
    rule: str
    title: str
    category: str
    probability: int
    impact: int
    evidence: str


def detect(project: Project, progress: ProgressSummary | None = None) -> list[Finding]:
    found: list[Finding] = []
    s = project.schedule
    team_skills = {sk.lower() for m in project.input.team for sk in m.skills}
    critical = set(s.critical_path) if s else set()
    open_tasks = [t for t in project.tasks if t.status != TaskStatus.done]

    # 1. Deadline overrun
    if s and s.overrun_workdays > EPS:
        pct = s.overrun_workdays / max(s.duration_workdays - s.overrun_workdays, 1)
        found.append(Finding(
            "deadline", "deadline_overrun", "Schedule finishes after the deadline", "schedule",
            5, 5 if pct > 0.1 else 4 if pct > 0.03 else 3,
            f"Forecast finish {s.finish} is {s.overrun_workdays:g} working days after the "
            f"deadline {project.input.end_date}."))

    # 2. Over-allocated people (remaining effort vs capacity to the deadline)
    for name, L in member_load(project).items():
        effort, cap, ratio = L["remaining"], L["capacity"], L["load"]
        if effort > 0 and ratio > 0.9:
            found.append(Finding(
                f"overallocated:{name}", "overallocated_member",
                f"{name} is over-allocated" if ratio > 1 else f"{name} is near full capacity",
                "resources", 4 if ratio > 1 else 3, 4 if ratio > 1 else 3,
                f"{name} has {effort:.1f} person-days of remaining work against "
                f"{cap:.1f} available before the deadline"
                + (f" ({ratio:.0%})." if cap else " (no capacity left).")))

    # 3. Skills nobody on the team has
    gaps = Counter(t.skill for t in open_tasks if t.skill and t.skill.lower() not in team_skills)
    for skill, n in gaps.items():
        ids = [t.id for t in open_tasks if t.skill == skill]
        found.append(Finding(
            f"skill_gap:{skill}", "skill_gap", f"No team member has '{skill}' skills",
            "resources", 3, 4 if n >= 4 or critical & set(ids) else 3,
            f"{n} open task(s) need {skill}: {', '.join(ids[:8])}"
            + (" …" if len(ids) > 8 else "") + "."))

    # 4. Single point of failure: a critical-path skill only one person has
    holders: dict[str, list[str]] = defaultdict(list)
    for m in project.input.team:
        for sk in m.skills:
            holders[sk.lower()].append(m.name)
    crit_skills = Counter(t.skill.lower() for t in open_tasks if t.id in critical and t.skill)
    for skill, n in crit_skills.items():
        if len(holders.get(skill, [])) == 1:
            who = holders[skill][0]
            found.append(Finding(
                f"spof:{skill}", "single_point_of_failure",
                f"Only {who} can do '{skill}' work on the critical path", "resources",
                2, 4 if n >= 3 else 3,
                f"{n} critical task(s) need {skill}; {who} is the only team member with it."))

    # 5. Near-critical fragility
    near = [t for t in open_tasks if t.total_float is not None and EPS < t.total_float < 2]
    if len(near) >= 5:
        found.append(Finding(
            "near_critical", "near_critical_tasks", "Many tasks have almost no slack",
            "schedule", 3, 3,
            f"{len(near)} open tasks have less than 2 working days of float in addition to "
            f"{len(critical)} critical tasks."))

    if progress is not None:
        # 6. Low schedule performance
        spi = progress.ev.spi
        if spi is not None and spi < 0.9:
            found.append(Finding(
                "low_spi", "low_spi", "Work is behind plan", "schedule",
                4, 4 if spi < 0.8 else 3,
                f"SPI is {spi:.2f} as of {progress.as_of}: earned {progress.ev.ev:.1f} of "
                f"{progress.ev.pv:.1f} planned person-days."))
        # 7. Critical tasks slipping
        slipping_crit = [t for t in progress.slipping if t.id in critical]
        if slipping_crit:
            found.append(Finding(
                "critical_slip", "critical_tasks_slipping", "Critical-path tasks are slipping",
                "schedule", 4, 4,
                f"{len(slipping_crit)} critical task(s) forecast to finish after baseline, e.g. "
                + ", ".join(f"{t.id} ({t.early_finish} vs {t.baseline_finish})"
                            for t in slipping_crit[:3]) + "."))
        # 8. Blocked work
        for t in progress.blocked:
            found.append(Finding(
                f"blocked:{t.id}", "blocked_task", f"Task {t.id} is blocked", "execution",
                4, 4 if t.id in critical else 2,
                f"{t.id} {t.name} is blocked"
                + (f": {t.notes.splitlines()[-1]}" if t.notes else "") + "."))
        # 9. Milestones late or missed
        for m in progress.milestones:
            if m.status in ("late", "missed"):
                found.append(Finding(
                    f"milestone:{m.name}", "milestone_" + m.status,
                    f"Milestone '{m.name}' is {m.status}", "schedule",
                    5 if m.status == "missed" else 4, 3,
                    f"Target {m.target}, forecast {m.forecast}; "
                    f"{m.tasks_done}/{m.tasks_total} tasks done."))
    return found


def update_register(project: Project, findings: list[Finding], today: date) -> tuple[int, int]:
    """Merge rule findings into project.risks. Returns (new, closed)."""
    by_id = {r.id: r for r in project.risks}
    seen, new = set(), 0
    for f in findings:
        rid = "R:" + f.key
        seen.add(rid)
        r = by_id.get(rid)
        if r is None:
            project.risks.append(Risk(id=rid, title=f.title, description=f.evidence,
                                      category=f.category, probability=f.probability,
                                      impact=f.impact, source=f.rule, evidence=f.evidence,
                                      updated=today))
            new += 1
        else:
            r.title, r.category, r.evidence, r.description = f.title, f.category, f.evidence, f.evidence
            r.probability, r.impact, r.updated = f.probability, f.impact, today
            if r.status == RiskStatus.closed:
                r.status = RiskStatus.open
    closed = 0
    for r in project.risks:
        if r.source != "llm" and r.id not in seen and r.status != RiskStatus.closed:
            r.status, r.updated = RiskStatus.closed, today
            r.evidence = f"Condition cleared as of {today}. " + r.evidence
            closed += 1
    return new, closed


# ---------- LLM: project-specific risks + mitigations ----------

class Mitigation(BaseModel):
    risk_id: str
    mitigation: str = Field(description="Concrete actions, 1-3 sentences")
    owner: str


class RiskDraft(BaseModel):
    title: str
    description: str = Field(description="Cause -> event -> effect on the project")
    category: str = Field(description="technical | schedule | resources | scope | external | "
                                      "security | quality | budget")
    probability: int = Field(ge=1, le=5)
    impact: int = Field(ge=1, le=5)
    mitigation: str
    owner: str


class RiskAssessment(BaseModel):
    mitigations: list[Mitigation]
    new_risks: list[RiskDraft]


def _owners(project: Project) -> list[str]:
    return [m.name for m in project.input.team] + ["Project Manager", "Project Sponsor"]


def check_assessment(a: RiskAssessment, need_ids: set[str], owners: list[str],
                     want_new: bool) -> list[str]:
    issues = []
    got = {m.risk_id for m in a.mitigations}
    if missing := need_ids - got:
        issues.append(f"Missing mitigations for: {', '.join(sorted(missing))}")
    if extra := got - need_ids:
        issues.append(f"Unknown risk_id(s): {', '.join(sorted(extra))}")
    allowed = {o.lower() for o in owners}
    for item in [*a.mitigations, *a.new_risks]:
        if item.owner.lower() not in allowed:
            issues.append(f"Owner {item.owner!r} is not one of: {', '.join(owners)}")
    if want_new and not 4 <= len(a.new_risks) <= 10:
        issues.append(f"Provide 4-10 new project-specific risks (got {len(a.new_risks)}).")
    return issues


def assess(project: Project, *, as_of: date | None = None, use_llm: bool = True,
           refresh_llm: bool = False, model: str | None = None) -> dict[str, int]:
    """Update the risk register. Rule risks always; LLM adds project-specific
    risks the first time (or with refresh_llm) and writes missing mitigations."""
    today = as_of or date.today()
    progress = None
    if as_of and any(t.baseline_finish for t in project.tasks):
        progress = summarize(project, as_of)
    new, closed = update_register(project, detect(project, progress), today)
    stats = {"rule_new": new, "rule_closed": closed, "llm_new": 0, "mitigated": 0}
    if not use_llm:
        return stats

    if refresh_llm:
        project.risks = [r for r in project.risks if r.source != "llm"]
    want_new = not any(r.source == "llm" for r in project.risks)
    need = [r for r in project.risks if r.status != RiskStatus.closed and not r.mitigation]
    if not need and not want_new:
        return stats

    owners = _owners(project)
    sched = project.schedule
    plan_facts = (f"Schedule: finish {sched.finish}, deadline {project.input.end_date}, "
                  f"{len(sched.critical_path)} critical tasks.\n" if sched else "")
    if project.charter:
        plan_facts += ("Assumptions:\n" + "\n".join(f"- {a}" for a in project.charter.assumptions)
                       + "\nConstraints:\n" + "\n".join(f"- {c}" for c in project.charter.constraints))
    if project.scope:
        plan_facts += "\nIn scope:\n" + "\n".join(f"- {i}" for i in project.scope.in_scope)
    existing = "\n".join(f"- [{r.id}] {r.title} (P{r.probability} I{r.impact}): {r.evidence or r.description}"
                         for r in project.risks if r.status != RiskStatus.closed) or "(none)"
    prompt = llm.load_prompt(
        "risks.md", project=describe(project.input), plan=plan_facts, existing=existing,
        need_ids=", ".join(r.id for r in need) or "(none)", owners=", ".join(owners),
        new_instruction=("Also identify 4-10 NEW project-specific risks not already listed."
                         if want_new else "Return an empty new_risks list."))
    msgs = [{"role": "system", "content": llm.load_prompt("system_pm.md")},
            {"role": "user", "content": prompt}]
    a = llm.structured(msgs, RiskAssessment, model=model, tag="risks",
                       check=lambda x: check_assessment(x, {r.id for r in need}, owners, want_new))

    canon = {o.lower(): o for o in owners}
    by_id = {r.id: r for r in project.risks}
    for m in a.mitigations:
        r = by_id[m.risk_id]
        r.mitigation, r.owner = m.mitigation, canon[m.owner.lower()]
        stats["mitigated"] += 1
    for d in a.new_risks:
        project.risks.append(Risk(title=d.title, description=d.description, category=d.category,
                                  probability=d.probability, impact=d.impact,
                                  mitigation=d.mitigation, owner=canon[d.owner.lower()],
                                  source="llm", updated=today))
        stats["llm_new"] += 1
    return stats


# ---------- rendering ----------

def level_of(score: int) -> str:
    return "high" if score >= 15 else "medium" if score >= 8 else "low"


def heatmap_markdown(risks: list[Risk]) -> str:
    grid = Counter((r.probability, r.impact) for r in risks)
    lines = ["| Probability ↓ / Impact → | 1 | 2 | 3 | 4 | 5 |", "|---|---|---|---|---|---|"]
    for p in range(5, 0, -1):
        cells = []
        for i in range(1, 6):
            n = grid.get((p, i), 0)
            lvl = "H" if p * i >= 15 else "M" if p * i >= 8 else "L"
            cells.append(f"{n} ({lvl})" if n else "·")
        lines.append(f"| **{p}** | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def register_markdown(project: Project, include_closed: bool = False) -> str:
    risks = sorted((r for r in project.risks if include_closed or r.status != RiskStatus.closed),
                   key=lambda r: (-r.score, r.id))
    if not risks:
        return "## Risk register\n\n_No open risks._"
    lines = ["## Risk register", "",
             f"{len(risks)} open risks · "
             + " · ".join(f"{sum(level_of(r.score) == lv for r in risks)} {lv}"
                          for lv in ("high", "medium", "low")), "",
             heatmap_markdown(risks), "",
             "| Score | Risk | Category | Source | Owner | Mitigation |",
             "|------:|------|----------|--------|-------|------------|"]
    for r in risks:
        src = "AI" if r.source == "llm" else f"rule: {r.source}"
        detail = r.evidence or r.description
        lines.append(f"| {r.score} ({level_of(r.score)}) | **{r.title}** — {detail} | "
                     f"{r.category} | {src} | {r.owner or '—'} | {r.mitigation or '—'} |")
    return "\n".join(lines)
