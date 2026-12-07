"""Critical Path Method scheduling (objective 3). Pure code, no LLM.

Time is measured in working days from the project start (Mon-Fri minus
holidays). A task with early_start=2.5 and duration 1 occupies working-day
indexes [2.5, 3.5): it starts on day 2 and finishes on day 3.

This is resource-unconstrained CPM: it assumes whoever does a task is free.
Resource leveling (objective 7) runs on top of it in resources.py.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import date, timedelta

from .models import Project, ScheduleSummary, Task, TaskStatus

EPS = 1e-6


class ScheduleError(ValueError):
    pass


class WorkCalendar:
    """Maps working-day indexes <-> dates."""

    def __init__(self, start: date, holidays: list[date] | None = None):
        self.holidays = set(holidays or [])
        self._days: list[date] = []
        d = start
        while not self.is_workday(d):
            d += timedelta(days=1)
        self._next = d

    def is_workday(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def _extend(self, n: int) -> None:
        while len(self._days) <= n:
            self._days.append(self._next)
            d = self._next + timedelta(days=1)
            while not self.is_workday(d):
                d += timedelta(days=1)
            self._next = d

    def day(self, index: int) -> date:
        """Date of the index-th working day (0-based)."""
        if index < 0:
            raise ValueError("negative working-day index")
        self._extend(index)
        return self._days[index]

    def start_date(self, es: float) -> date:
        return self.day(math.floor(es + EPS))

    def finish_date(self, ef: float) -> date:
        """Last working day a task ending at `ef` occupies."""
        return self.day(max(0, math.ceil(ef - EPS) - 1))

    def index_of(self, d: date) -> int:
        """Number of working days before `d` (i.e. the index d has, or would
        have if it were a working day)."""
        if d < self.day(0):
            return 0
        i = 0
        while self.day(i) < d:
            i += 1
        return i

    def workdays_between(self, start: date, end: date) -> int:
        """Working days in [start, end]."""
        return self.index_of(end + timedelta(days=1)) - self.index_of(start)


def preds(t: Task, resource_links: bool = True) -> list[str]:
    """Logical dependencies plus (optionally) the assignee's previous task."""
    if not resource_links or not t.resource_after:
        return t.depends_on
    return t.depends_on + [r for r in t.resource_after if r not in t.depends_on]


def durations(project: Project) -> dict[str, float]:
    """Working days each task takes: effort / assignee FTE (40 h/week = 1.0)."""
    fte = {m.name: m.hours_per_week / 40 for m in project.input.team}
    return {t.id: t.duration_days / fte.get(t.assignee or "", 1.0) for t in project.tasks}


def topo_order(tasks: list[Task], resource_links: bool = True) -> list[Task]:
    """Kahn's algorithm. Raises ScheduleError on unknown deps or cycles."""
    by_id = {t.id: t for t in tasks}
    if len(by_id) != len(tasks):
        raise ScheduleError("Duplicate task ids.")
    indeg = {t.id: 0 for t in tasks}
    succ: dict[str, list[str]] = defaultdict(list)
    for t in tasks:
        for d in preds(t, resource_links):
            if d not in by_id:
                raise ScheduleError(f"Task {t.id} depends on unknown task {d!r}.")
            succ[d].append(t.id)
            indeg[t.id] += 1
    queue = deque(t.id for t in tasks if indeg[t.id] == 0)
    order: list[Task] = []
    while queue:
        u = queue.popleft()
        order.append(by_id[u])
        for v in succ[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    if len(order) != len(tasks):
        stuck = sorted(k for k, v in indeg.items() if v > 0)
        hint = " (re-run resource leveling)" if resource_links and any(
            t.resource_after for t in tasks) else ""
        raise ScheduleError(f"Dependency cycle among tasks: {', '.join(stuck)}{hint}")
    return order


def cpm(tasks: list[Task], *, floor: float = 0.0,
        pinned: dict[str, tuple[float, float]] | None = None,
        done: set[str] | None = None,
        dur: dict[str, float] | None = None,
        resource_links: bool = True) -> dict[str, dict[str, float]]:
    """Forward/backward pass. Returns {id: {es, ef, ls, lf, float}} in workdays.

    floor:  no unpinned task may start before this index (the status date).
    pinned: tasks whose (es, ef) are already known from actual progress.
    done:   finished tasks (must also be pinned); their late dates equal their
            actual dates, so they have zero float and never constrain others.
    dur:    working-day durations (default: duration_days, i.e. 1.0 FTE).
    Pinned (started) successors do not constrain a predecessor's late finish,
    and a started task's late start is its late finish minus its remaining
    work from the status date. Float is lf - ef, so it is also meaningful for
    pinned tasks."""
    pinned = pinned or {}
    done = done or set()
    dur = dur or {t.id: t.duration_days for t in tasks}
    order = topo_order(tasks, resource_links)
    es: dict[str, float] = {}
    ef: dict[str, float] = {}
    for t in order:
        if t.id in pinned:
            es[t.id], ef[t.id] = pinned[t.id]
        else:
            es[t.id] = max([floor] + [ef[d] for d in preds(t, resource_links)])
            ef[t.id] = es[t.id] + dur[t.id]
    finish = max(ef.values(), default=0.0)

    succ: dict[str, list[str]] = defaultdict(list)
    for t in tasks:
        for d in preds(t, resource_links):
            succ[d].append(t.id)
    ls: dict[str, float] = {}
    lf: dict[str, float] = {}
    for t in reversed(order):
        if t.id in done:
            ls[t.id], lf[t.id] = es[t.id], ef[t.id]
            continue
        lf[t.id] = min((ls[s] for s in succ[t.id] if s not in pinned), default=finish)
        span = ef[t.id] - max(es[t.id], floor) if t.id in pinned else ef[t.id] - es[t.id]
        ls[t.id] = lf[t.id] - span
    return {t.id: {"es": es[t.id], "ef": ef[t.id], "ls": ls[t.id], "lf": lf[t.id],
                   "float": round(lf[t.id] - ef[t.id], 6)} for t in order}


def progress_pins(project: Project, cal: WorkCalendar, floor: float,
                  dur: dict[str, float] | None = None) -> dict[str, tuple[float, float]]:
    """(es, ef) for tasks that have started, from their actual dates/progress."""
    dur = dur or durations(project)
    pins: dict[str, tuple[float, float]] = {}
    for t in project.tasks:
        if t.status == TaskStatus.done:
            start = t.actual_start or t.baseline_start or t.early_start or cal.day(0)
            end = t.actual_finish or start
            s_idx = cal.index_of(start)
            # working days up to and including the finish date
            pins[t.id] = (s_idx, max(cal.index_of(end + timedelta(days=1)), s_idx + 0.5))
        elif t.status in (TaskStatus.in_progress, TaskStatus.blocked) or t.percent_complete > 0:
            s_idx = cal.index_of(t.actual_start) if t.actual_start else floor
            remaining = dur[t.id] * (1 - t.percent_complete / 100)
            pins[t.id] = (s_idx, max(floor, s_idx) + max(remaining, 0.5 if remaining else 0))
    return pins


def compute_times(project: Project, as_of: date | None = None) -> dict[str, dict[str, float]]:
    """CPM times in working-day units, honoring progress, FTE and resource links."""
    cal = WorkCalendar(project.input.start_date, project.input.holidays)
    floor = float(cal.index_of(as_of)) if as_of else 0.0
    dur = durations(project)
    done = {t.id for t in project.tasks if t.status == TaskStatus.done}
    return cpm(project.tasks, floor=floor, pinned=progress_pins(project, cal, floor, dur),
               done=done, dur=dur)


def schedule_project(project: Project, as_of: date | None = None) -> ScheduleSummary:
    """Run CPM and write dates/float onto each task.

    Without `as_of` this is the plan. With `as_of` (the status date) it is a
    forecast: finished tasks keep their actual dates, in-progress tasks need
    their remaining work from the status date on, and nothing else can start
    before it."""
    if not project.tasks:
        raise ScheduleError("Project has no tasks; generate a WBS first.")
    inp = project.input
    cal = WorkCalendar(inp.start_date, inp.holidays)
    times = compute_times(project, as_of)

    for t in project.tasks:
        v = times[t.id]
        t.early_start = cal.start_date(v["es"])
        t.early_finish = cal.finish_date(v["ef"])
        t.late_start = cal.start_date(v["ls"])
        t.late_finish = cal.finish_date(v["lf"])
        t.total_float = v["float"]

    duration = max(v["ef"] for v in times.values())
    available = cal.workdays_between(inp.start_date, inp.end_date)
    order = [t.id for t in topo_order(project.tasks)]
    done = {t.id for t in project.tasks if t.status == TaskStatus.done}
    previous = project.schedule
    summary = ScheduleSummary(
        start=cal.day(0),
        finish=cal.finish_date(duration),
        duration_workdays=round(duration, 2),
        critical_path=[i for i in order if times[i]["float"] <= EPS and i not in done],
        overrun_workdays=round(max(0.0, duration - available), 2),
        status_date=as_of,
        baseline_finish=previous.baseline_finish if previous else None,
        resource_leveled=any(t.resource_after for t in project.tasks),
    )
    project.schedule = summary
    return summary


def set_baseline(project: Project) -> None:
    """Freeze the current schedule as the baseline (planned-vs-actual reference)."""
    if project.schedule is None:
        schedule_project(project)
    for t in project.tasks:
        t.baseline_start, t.baseline_finish = t.early_start, t.early_finish
    project.schedule.baseline_finish = project.schedule.finish


def schedule_markdown(project: Project) -> str:
    s = project.schedule
    if s is None:
        return "_Not scheduled yet._"
    lines = [
        "## Schedule (critical path method)", "",
        f"**Start:** {s.start} · **Finish:** {s.finish} · "
        f"**Duration:** {s.duration_workdays:g} working days · "
        f"**Deadline:** {project.input.end_date}",
        "",
        (f"**Warning: overruns the deadline by {s.overrun_workdays:g} working days.**"
         if s.overrun_workdays > 0 else "Fits within the deadline"
         + (" (resource-leveled)." if s.resource_leveled else " (before resource leveling).")),
        "",
        f"**Critical tasks — zero float ({len(s.critical_path)}), in dependency order:** "
        + ", ".join(s.critical_path),
        "",
        "| ID | Task | Effort (d) | Assignee | Start | Finish | Float | Depends on |",
        "|----|------|-----------:|----------|-------|--------|------:|------------|",
    ]
    for t in topo_order(project.tasks):
        crit = "**" if t.status != TaskStatus.done and (t.total_float or 0) <= EPS else ""
        lines.append(f"| {crit}{t.id}{crit} | {t.name} | {t.duration_days:g} | "
                     f"{t.assignee or '—'} | {t.early_start} | "
                     f"{t.early_finish} | {t.total_float:g} | {', '.join(t.depends_on)} |")
    return "\n".join(lines)
