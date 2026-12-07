from datetime import date

import pytest

from pm_agent.models import Charter, Milestone, Project, Task, TaskStatus, WBSNode
from pm_agent.scheduling import WorkCalendar, schedule_project, set_baseline
from pm_agent.tracking import (
    TrackingError,
    earned_value,
    milestone_status,
    planned_percent,
    progress_markdown,
    rollup,
    summarize,
    update_task,
)

# Project starts Tue 2026-12-01.
#   1.1 (3) -> 1.2 (2) ----\
#   1.1     -> 2.1 (5) -> 2.2 (4)        baseline finish 2026-12-16 (12 workdays)


def T(id, dur, *deps):
    return Task(id=id, name=f"task {id}", duration_days=dur, depends_on=list(deps))


@pytest.fixture
def project(project_input):
    p = Project(
        input=project_input,
        wbs=[WBSNode(id="1", name="Design", children=[WBSNode(id="1.1", name="a"),
                                                       WBSNode(id="1.2", name="b")]),
             WBSNode(id="2", name="Build", children=[WBSNode(id="2.1", name="c"),
                                                      WBSNode(id="2.2", name="d")])],
        charter=Charter(purpose="p", objectives=[], success_criteria=[], stakeholders=[],
                        budget_summary="", assumptions=[], constraints=[],
                        milestones=[Milestone(name="Design done", target_date=date(2026, 12, 4)),
                                    Milestone(name="Launch", target_date=date(2026, 12, 18))]),
        tasks=[T("1.1", 3), T("1.2", 2, "1.1"), T("2.1", 5, "1.1"), T("2.2", 4, "1.2", "2.1")])
    schedule_project(p)
    set_baseline(p)
    return p


def test_baseline(project):
    assert project.schedule.baseline_finish == date(2026, 12, 16)
    assert project.task("2.1").baseline_start == date(2026, 12, 4)


def test_update_rules(project):
    d = date(2026, 12, 2)
    assert update_task(project, "1.1", as_of=d, percent=40) == []
    t = project.task("1.1")
    assert (t.status, t.actual_start) == (TaskStatus.in_progress, d)

    update_task(project, "1.1", as_of=date(2026, 12, 3), status="done", note="shipped")
    assert (t.percent_complete, t.actual_finish, t.actual_start) == (100, date(2026, 12, 3), d)
    assert t.notes == "[2026-12-03] shipped"

    warnings = update_task(project, "2.2", as_of=d, percent=10)
    assert "predecessors" in warnings[0]
    update_task(project, "2.2", as_of=d, status="not_started")
    assert project.task("2.2").actual_start is None

    with pytest.raises(TrackingError):
        update_task(project, "1.2", as_of=d, status="done", actual_start=date(2026, 12, 10),
                    actual_finish=date(2026, 12, 8))


def test_on_plan_is_green(project):
    update_task(project, "1.1", as_of=date(2026, 12, 3), status="done",
                actual_start=date(2026, 12, 1))
    s = summarize(project, date(2026, 12, 4))
    assert s.ev.spi == pytest.approx(1.0)
    assert s.forecast_finish == date(2026, 12, 16) and s.slip_workdays == 0
    assert s.rag == "green"


def test_late_task_slips_forecast(project):
    # 1.1 (critical) finished 2 working days late
    update_task(project, "1.1", as_of=date(2026, 12, 7), status="done",
                actual_start=date(2026, 12, 1), actual_finish=date(2026, 12, 7))
    s = summarize(project, date(2026, 12, 8))
    assert s.slip_workdays == 2
    assert s.forecast_finish == date(2026, 12, 18)
    assert s.ev.spi < 1
    assert s.rag in ("amber", "red")
    names = {m.name: m.status for m in s.milestones}
    assert names["Design done"] == "done_late"


def test_in_progress_remaining_work(project):
    # On Dec 8 (index 5), 2.1 has done 40% of 5 days -> 3 days remaining from status date
    update_task(project, "1.1", as_of=date(2026, 12, 3), status="done",
                actual_start=date(2026, 12, 1))
    update_task(project, "2.1", as_of=date(2026, 12, 4), percent=40)
    schedule_project(project, as_of=date(2026, 12, 8))
    assert project.task("2.1").early_finish == date(2026, 12, 10)


def test_status_date_floor_delays_unstarted_work(project):
    # nothing done by Dec 10: everything must start on/after Dec 10
    s = summarize(project, date(2026, 12, 10))
    assert project.task("1.1").early_start == date(2026, 12, 10)
    assert s.overdue and s.rag == "red"


def test_planned_percent_and_ev(project):
    cal = WorkCalendar(date(2026, 12, 1))
    t = project.task("2.1")                 # baseline Dec 4 .. Dec 10 (5 workdays)
    # status date = start of day: by the start of Tue Dec 8, Dec 4 + Dec 7 are done
    assert planned_percent(t, date(2026, 12, 4), cal) == 0
    assert planned_percent(t, date(2026, 12, 8), cal) == pytest.approx(40)
    assert planned_percent(t, date(2026, 12, 10), cal) == pytest.approx(80)
    assert planned_percent(t, date(2026, 12, 11), cal) == 100
    ev = earned_value(project, date(2026, 12, 7))
    assert ev.bac == 14 and ev.ev == 0 and ev.pv > 0 and ev.spi == 0
    assert ev.usd_per_day == pytest.approx(50_000 / 14)


def test_rollup(project):
    update_task(project, "1.1", as_of=date(2026, 12, 3), status="done")
    update_task(project, "2.1", as_of=date(2026, 12, 3), percent=50)
    r = rollup(project)
    assert r["1"] == pytest.approx(100 * 3 / 5)      # 3 of 5 days
    assert r["2"] == pytest.approx(100 * 2.5 / 9)


def test_milestones_and_markdown(project):
    for tid in ("1.1", "1.2"):
        update_task(project, tid, as_of=date(2026, 12, 4), status="done")
    ms = {m.name: m for m in milestone_status(project, date(2026, 12, 4))}
    assert ms["Design done"].status == "done"
    s = summarize(project, date(2026, 12, 4))
    md = progress_markdown(project, s)
    assert "SPI" in md and "Design done" in md and "WBS roll-up" in md


def test_requires_baseline(project_input):
    p = Project(input=project_input, tasks=[T("1", 2)])
    with pytest.raises(TrackingError, match="baseline"):
        summarize(p, date(2026, 12, 2))


def test_final_milestone_covers_all_tasks(project):
    # Launch target Dec 18; move it before the baseline finish (Dec 16) to Dec 10:
    # tasks planned after it must still count toward the final milestone.
    project.charter.milestones[1].target_date = date(2026, 12, 10)
    ms = {m.name: m for m in milestone_status(project, date(2026, 12, 2))}
    assert ms["Launch"].tasks_total == 4
    assert ms["Launch"].forecast == date(2026, 12, 16) and ms["Launch"].status == "late"


def test_progress_ahead_of_plan_all_done_same_day(project_input):
    """Finished predecessors must not get negative late dates (regression)."""
    from pm_agent.models import Member
    project_input = project_input.model_copy(update={
        "start_date": date(2026, 12, 7), "end_date": date(2026, 12, 12),
        "team": [Member(name="Ana", role="r", skills=[])]})
    p = Project(input=project_input,
                tasks=[T("1.1", 1), T("2.1", 1, "1.1"), T("3.1", 1, "2.1"), T("4.1", 1, "3.1")])
    schedule_project(p)
    set_baseline(p)
    d = date(2026, 12, 7)
    for tid in ("1.1", "2.1", "3.1"):
        t = p.task(tid)
        t.status, t.percent_complete, t.actual_start, t.actual_finish = TaskStatus.done, 100, d, d
    t4 = p.task("4.1")
    t4.status, t4.percent_complete, t4.actual_start = TaskStatus.in_progress, 70, d
    s = summarize(p, date(2026, 12, 8))
    for tid in ("1.1", "2.1", "3.1"):
        t = p.task(tid)
        assert (t.late_start, t.late_finish, t.total_float) == (d, d, 0)
    assert p.schedule.critical_path == ["4.1"]
    assert s.slip_workdays <= 0


def test_started_successor_does_not_push_unstarted_predecessors_negative(project_input):
    """A started successor pinned at day 0 must not force late dates below zero (regression)."""
    from pm_agent.models import Member
    project_input = project_input.model_copy(update={
        "start_date": date(2026, 12, 7), "end_date": date(2026, 12, 12),
        "team": [Member(name="Ana", role="r", skills=[])]})
    p = Project(input=project_input,
                tasks=[T("1.1", 1), T("2.1", 1, "1.1"), T("3.1", 1, "2.1"), T("4.1", 1, "3.1")])
    schedule_project(p)
    set_baseline(p)
    t4 = p.task("4.1")
    t4.status, t4.actual_start = TaskStatus.in_progress, date(2026, 12, 6)
    summarize(p, date(2026, 12, 8))
    start = p.schedule.start
    for t in p.tasks:
        assert t.late_start is not None and t.late_start >= start


def test_finished_tasks_are_not_shown_as_critical(project_input):
    """Done tasks have zero float after the fix; charts must not flag them critical."""
    from pm_agent.gantt import mermaid
    from pm_agent.models import Member
    from pm_agent.scheduling import schedule_markdown
    project_input = project_input.model_copy(update={
        "start_date": date(2026, 12, 1), "end_date": date(2026, 12, 31),
        "team": [Member(name="Ana", role="r", skills=[])]})
    p = Project(input=project_input, tasks=[T("1", 1), T("2", 1, "1"), T("3", 6)])
    schedule_project(p)
    set_baseline(p)
    t1 = p.task("1")
    t1.status, t1.percent_complete = TaskStatus.done, 100
    t1.actual_start = t1.actual_finish = date(2026, 12, 1)
    summarize(p, date(2026, 12, 3))
    assert p.schedule.critical_path == ["3"]
    line = next(ln for ln in mermaid(p).splitlines() if ":done" in ln)
    assert "crit" not in line
    assert "| **1** |" not in schedule_markdown(p)
