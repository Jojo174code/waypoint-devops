"""Resource allocation and leveling (objective 7). Pure code, no LLM.

Algorithm: serial schedule generation scheme (SGS), the standard priority-rule
heuristic for resource-constrained project scheduling:

1. Priority = CPM late start (least slack first), ignoring resources.
2. Repeatedly take the highest-priority task whose predecessors are placed.
3. Candidates = members with the task's skill (all members if nobody has it,
   which is reported as a skill gap). A manually locked assignee is kept.
4. For each candidate find the earliest gap in their calendar, at or after the
   predecessors finish, long enough for effort / FTE; pick the earliest finish.
5. Each member works one task at a time. Consecutive tasks of a member are
   chained (Task.resource_after) so CPM, forecasting and the Gantt chart all
   respect resource limits from then on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .models import Member, Project, Task, TaskStatus
from .scheduling import (
    EPS,
    ScheduleError,
    WorkCalendar,
    compute_times,
    cpm,
    durations,
    progress_pins,
    schedule_project,
)


class ResourceError(ValueError):
    pass


# ---------- skills ----------

def _tokens(s: str) -> set[str]:
    return {w for w in re.split(r"[\s/_\-.,]+", s.lower()) if w}


def skill_score(member: Member, skill: str) -> int:
    """2 = exact skill, 1 = shares a word with a skill or the role, 0 = none."""
    if not skill:
        return 1
    want = skill.lower().strip()
    have = [s.lower().strip() for s in member.skills]
    if want in have:
        return 2
    words = _tokens(want)
    if any(words & _tokens(h) for h in have) or words & _tokens(member.role):
        return 1
    return 0


# ---------- leveling ----------

def _find_slot(busy: list[tuple[float, float]], earliest: float, length: float) -> float:
    """Earliest start >= earliest where [start, start+length) fits between busy intervals."""
    start = earliest
    for s, e in sorted(busy):
        if e <= start + EPS:
            continue
        if s >= start + length - EPS:
            break
        start = max(start, e)
    return start


@dataclass
class LevelResult:
    finish_before: date          # resource-unconstrained CPM finish
    finish_after: date           # leveled finish
    peak_load_before: dict[str, float]   # max concurrent tasks per member, unleveled
    skill_gaps: list[tuple[str, str, str]] = field(default_factory=list)  # (task, skill, assigned)
    effort_by_member: dict[str, float] = field(default_factory=dict)      # person-days


def level(project: Project, as_of: date | None = None) -> LevelResult:
    """Assign every task to a member and level the schedule. Tasks already
    started keep their assignee and actual timing."""
    inp = project.input
    if not project.tasks:
        raise ResourceError("Project has no tasks.")
    members = {m.name: m for m in inp.team}
    fte = {m.name: m.hours_per_week / 40 for m in inp.team}
    for t in project.tasks:
        if t.assignee and t.assignee not in members:
            if t.assignment_locked or t.status != TaskStatus.not_started:
                raise ResourceError(f"{t.id} is assigned to unknown member {t.assignee!r}.")
            t.assignee = None
    cal = WorkCalendar(inp.start_date, inp.holidays)
    floor = float(cal.index_of(as_of)) if as_of else 0.0

    # Priorities from resource-free CPM on full-time effort.
    base = cpm(project.tasks, resource_links=False)
    by_id = {t.id: t for t in project.tasks}

    busy: dict[str, list[tuple[float, float]]] = {m: [] for m in members}
    effort: dict[str, float] = {m: 0.0 for m in members}
    placed: dict[str, tuple[float, float]] = {}
    gaps: list[tuple[str, str, str]] = []

    def choose(t: Task) -> tuple[list[str], bool]:
        """(candidate members, skill gap?)"""
        if t.assignee and (t.assignment_locked or t.status != TaskStatus.not_started):
            return [t.assignee], False
        scored = {m: skill_score(members[m], t.skill) for m in members}
        best = max(scored.values())
        if best == 0:
            return list(members), True
        return [m for m, sc in scored.items() if sc == best], False

    # 1. Tasks with progress keep their timing and assignee.
    started = [t for t in project.tasks if t.status != TaskStatus.not_started]
    for t in started:
        if not t.assignee:
            t.assignee = choose(t)[0][0]
    pins = progress_pins(project, cal, floor, durations(project))
    for t in started:
        placed[t.id] = pins[t.id]
        busy[t.assignee].append(pins[t.id])
        effort[t.assignee] += t.duration_days

    # 2. Serial SGS for everything else.
    todo = {t.id for t in project.tasks} - placed.keys()
    while todo:
        eligible = [i for i in todo if all(d in placed for d in by_id[i].depends_on)]
        if not eligible:
            raise ScheduleError("Dependency cycle or unknown dependency; cannot level.")
        tid = min(eligible, key=lambda i: (base[i]["ls"], base[i]["es"], i))
        t = by_id[tid]
        ready = max([floor] + [placed[d][1] for d in t.depends_on])
        cands, gap = choose(t)
        options = []
        for m in cands:
            length = t.duration_days / fte[m]
            start = _find_slot(busy[m], ready, length)
            options.append((start + length, effort[m], m, start))
        finish, _, m, start = min(options)
        if gap:
            gaps.append((t.id, t.skill, m))
        t.assignee = m
        placed[tid] = (start, finish)
        busy[m].append((start, finish))
        effort[m] += t.duration_days
        todo.remove(tid)

    # 3. Chain each member's tasks in time order.
    for t in project.tasks:
        t.resource_after = []
    for m in members:
        mine = sorted((placed[t.id][0], t.id) for t in project.tasks if t.assignee == m)
        for (_, prev), (_, cur) in zip(mine, mine[1:]):
            if prev not in by_id[cur].depends_on:
                by_id[cur].resource_after = [prev]

    # Unleveled reference: same assignments, no resource links.
    saved = {t.id: t.resource_after for t in project.tasks}
    for t in project.tasks:
        t.resource_after = []
    before = schedule_project(project, as_of=as_of)
    peak = peak_load(project)
    for t in project.tasks:
        t.resource_after = saved[t.id]
    after = schedule_project(project, as_of=as_of)

    return LevelResult(finish_before=before.finish, finish_after=after.finish,
                       peak_load_before=peak, skill_gaps=gaps,
                       effort_by_member={m: round(e, 1) for m, e in effort.items()})


def assign(project: Project, task_id: str, member: str | None) -> None:
    """Manually (un)assign a task. Locked assignments survive re-leveling."""
    t = project.task(task_id)
    if member is None:
        t.assignee, t.assignment_locked = None, False
        return
    names = {m.name.lower(): m.name for m in project.input.team}
    if member.lower() not in names:
        raise ResourceError(f"No team member {member!r}; team: {', '.join(names.values())}")
    t.assignee, t.assignment_locked = names[member.lower()], True


# ---------- workload ----------

def _daily_load(project: Project) -> dict[str, dict[date, float]]:
    """member -> working day -> fraction of that day they are booked
    (1.0 = fully booked, 2.0 = two tasks at once). Uses fractional CPM times
    so a task ending at midday and one starting at midday share the day."""
    cal = WorkCalendar(project.input.start_date, project.input.holidays)
    load: dict[str, dict[date, float]] = {m.name: {} for m in project.input.team}
    times = compute_times(project, project.schedule.status_date if project.schedule else None)
    for t in project.tasks:
        if not t.assignee or t.assignee not in load:
            continue  # finished tasks count on their actual dates
        es, ef = times[t.id]["es"], times[t.id]["ef"]
        i = int(es + EPS)
        while i < ef - EPS:
            overlap = min(ef, i + 1) - max(es, i)
            if overlap > EPS:
                d = cal.day(i)
                load[t.assignee][d] = load[t.assignee].get(d, 0) + overlap
            i += 1
    return load


def peak_load(project: Project) -> dict[str, float]:
    """Max booked fraction of any day per member (1 = fully booked, >1 = overallocated)."""
    return {m: round(max(days.values(), default=0), 2)
            for m, days in _daily_load(project).items()}


def weekly_utilization(project: Project) -> tuple[list[date], dict[str, list[float]]]:
    """(week starts, member -> utilization % per week). 100% = busy every
    working day of the week; above 100% means overallocated."""
    cal = WorkCalendar(project.input.start_date, project.input.holidays)
    daily = _daily_load(project)
    end = max((t.early_finish for t in project.tasks if t.early_finish),
              default=project.input.end_date)
    first = cal.day(0) - timedelta(days=cal.day(0).weekday())
    weeks = []
    w = first
    while w <= end:
        weeks.append(w)
        w += timedelta(weeks=1)
    util: dict[str, list[float]] = {}
    for m, days in daily.items():
        row = []
        for w in weeks:
            wd = [w + timedelta(days=k) for k in range(5)
                  if cal.is_workday(w + timedelta(days=k)) and w + timedelta(days=k) >= cal.day(0)]
            row.append(100 * sum(days.get(d, 0) for d in wd) / len(wd) if wd else 0.0)
        util[m] = row
    return weeks, util


def member_load(project: Project, as_of: date | None = None) -> dict[str, dict[str, float]]:
    """Per member: total effort, remaining effort, remaining capacity to the
    deadline (from the status date) and load = remaining / capacity."""
    cal = WorkCalendar(project.input.start_date, project.input.holidays)
    as_of = as_of or (project.schedule.status_date if project.schedule else None)
    start = max(as_of, project.input.start_date) if as_of else project.input.start_date
    span = (cal.workdays_between(start, project.input.end_date)
            if start <= project.input.end_date else 0)
    out = {}
    for m in project.input.team:
        mine = [t for t in project.tasks if t.assignee == m.name]
        total = sum(t.duration_days for t in mine)
        remaining = sum(t.duration_days * (1 - t.percent_complete / 100) for t in mine
                        if t.status != TaskStatus.done)
        cap = span * m.hours_per_week / 40
        out[m.name] = {"tasks": len(mine), "open": sum(t.status != TaskStatus.done for t in mine),
                       "total": total, "remaining": remaining, "capacity": cap,
                       "load": remaining / cap if cap else (float("inf") if remaining else 0.0)}
    return out


def workload_markdown(project: Project, result: LevelResult | None = None) -> str:
    weeks, util = weekly_utilization(project)
    loads = member_load(project)
    as_of = project.schedule.status_date if project.schedule else None
    lines = ["## Resource allocation", ""]
    if result:
        lines += [f"- **Finish before leveling:** {result.finish_before} · "
                  f"**after leveling:** {result.finish_after} · "
                  f"**deadline:** {project.input.end_date}",
                  "- **Peak daily load before leveling** (1 = fully booked): "
                  + ", ".join(f"{m} {v:g}" for m, v in result.peak_load_before.items()), ""]
    lines += [f"Load = remaining effort ÷ capacity from {as_of or project.input.start_date} "
              f"to the deadline ({project.input.end_date}).", "",
              "| Member | Role | FTE | Open/total tasks | Remaining effort (pd) | "
              "Capacity to deadline (pd) | Load |",
              "|--------|------|----:|-----------------:|----------------------:|"
              "--------------------------:|-----:|"]
    for m in project.input.team:
        L = loads[m.name]
        load = "∞" if L["load"] == float("inf") else f"{100 * L['load']:.0f}%"
        flag = " (over capacity)" if L["load"] > 1 else ""
        lines.append(f"| {m.name} | {m.role} | {m.hours_per_week / 40:.2f} | "
                     f"{L['open']:.0f}/{L['tasks']:.0f} | {L['remaining']:.1f} | "
                     f"{L['capacity']:.1f} | {load}{flag} |")
    if result and result.skill_gaps:
        lines += ["", "### Skill gaps", "",
                  "Nobody on the team lists these skills; tasks were given to the "
                  "member who could finish earliest:", ""]
        lines += [f"- **{tid}** needs *{skill or 'unspecified'}* → assigned to {m}"
                  for tid, skill, m in result.skill_gaps]
    lines += ["", "### Weekly utilization", "",
              "| Week of | " + " | ".join(util) + " |",
              "|---------|" + "|".join("----:" for _ in util) + "|"]
    for i, w in enumerate(weeks):
        lines.append(f"| {w} | " + " | ".join(f"{util[m][i]:.0f}%" for m in util) + " |")
    return "\n".join(lines)


def utilization_figure(project: Project):
    """Plotly heatmap of weekly utilization per member."""
    import plotly.graph_objects as go

    weeks, util = weekly_utilization(project)
    names = list(util)
    fig = go.Figure(go.Heatmap(
        z=[util[m] for m in names], x=[w.isoformat() for w in weeks], y=names,
        zmin=0, zmax=150, colorscale=[[0, "#f7f7f7"], [0.5, "#4c78a8"], [0.67, "#4c78a8"],
                                      [0.6701, "#f2a900"], [1, "#d62728"]],
        colorbar=dict(title="Load %"),
        hovertemplate="%{y}, week of %{x}: %{z:.0f}%<extra></extra>"))
    fig.update_layout(title=f"{project.name} — weekly utilization",
                      height=120 + 50 * len(names), margin=dict(l=10, r=10, t=50, b=40))
    return fig
