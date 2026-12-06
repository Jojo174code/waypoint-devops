from datetime import date

import pytest

from pm_agent.models import Member, Project, Task
from pm_agent.resources import (
    ResourceError,
    _find_slot,
    assign,
    level,
    peak_load,
    skill_score,
    weekly_utilization,
    workload_markdown,
)
from pm_agent.scheduling import schedule_project
from pm_agent.tracking import update_task

# conftest team: Ana (python, sql; 40h), Ben (react-native; 30h). Start Tue 2026-12-01.


def T(id, dur, skill="", *deps):
    return Task(id=id, name=f"task {id}", duration_days=dur, skill=skill, depends_on=list(deps))


def test_skill_score():
    m = Member(name="X", role="Backend developer", skills=["python", "react-native"])
    assert skill_score(m, "python") == 2
    assert skill_score(m, "react") == 1          # shares a word with react-native
    assert skill_score(m, "backend") == 1        # matches the role
    assert skill_score(m, "ui-design") == 0
    assert skill_score(m, "") == 1


def test_find_slot():
    busy = [(0, 2), (3, 5)]
    assert _find_slot(busy, 0, 1) == 2           # fits in the gap 2..3
    assert _find_slot(busy, 0, 1.5) == 5         # gap too small
    assert _find_slot(busy, 6, 1) == 6
    assert _find_slot([], 1.5, 3) == 1.5


def test_parallel_python_tasks_get_serialized(project_input):
    # Three independent python tasks: only Ana has python -> she does them one after another
    p = Project(input=project_input, tasks=[T("a", 2, "python"), T("b", 3, "python"),
                                            T("c", 1, "python")])
    r = level(p)
    assert {t.assignee for t in p.tasks} == {"Ana"}
    assert r.peak_load_before["Ana"] == 3 and peak_load(p)["Ana"] == 1
    assert p.schedule.duration_workdays == 6
    assert r.finish_before == date(2026, 12, 3) and r.finish_after == date(2026, 12, 8)
    assert sum(1 for t in p.tasks if t.resource_after) == 2


def test_part_timer_takes_longer(project_input):
    p = Project(input=project_input, tasks=[T("m", 3, "react-native")])
    level(p)
    assert p.task("m").assignee == "Ben"
    assert p.schedule.duration_workdays == 4      # 3 days effort at 0.75 FTE


def test_skill_gap_goes_to_earliest_finisher(project_input):
    p = Project(input=project_input, tasks=[T("x", 2, "python"), T("y", 2, "ui-design")])
    r = level(p)
    # Ana is busy with x, so Ben can start y immediately
    assert p.task("y").assignee == "Ben"
    assert r.skill_gaps == [("y", "ui-design", "Ben")]


def test_dependencies_respected_and_priority(project_input):
    # critical chain a->c (python); b (python) has slack and should go after a
    p = Project(input=project_input, tasks=[T("a", 2, "python"), T("b", 1, "python"),
                                            T("c", 5, "python", "a")])
    level(p)
    a, b, c = (p.task(i) for i in "abc")
    assert a.early_finish < c.early_start
    assert c.early_start <= b.early_start or b.early_finish < c.early_start


def test_locked_assignment_kept(project_input):
    p = Project(input=project_input, tasks=[T("a", 2, "python")])
    assign(p, "a", "ben")
    level(p)
    assert p.task("a").assignee == "Ben" and p.task("a").assignment_locked
    with pytest.raises(ResourceError):
        assign(p, "a", "Zed")
    assign(p, "a", None)
    level(p)
    assert p.task("a").assignee == "Ana"


def test_relevel_with_progress_keeps_started_work(project_input):
    p = Project(input=project_input, tasks=[T("a", 4, "python"), T("b", 2, "python")])
    level(p)
    first = p.task("a" if p.task("a").early_start == date(2026, 12, 1) else "b")
    update_task(p, first.id, as_of=date(2026, 12, 2), percent=50,
                actual_start=date(2026, 12, 1))
    level(p, as_of=date(2026, 12, 3))
    assert first.assignee == "Ana" and first.actual_start == date(2026, 12, 1)
    other = p.task("b" if first.id == "a" else "a")
    assert other.early_start > first.early_start


def test_reschedule_after_level_respects_resource_links(project_input):
    p = Project(input=project_input, tasks=[T("a", 2, "python"), T("b", 2, "python")])
    level(p)
    schedule_project(p)                           # plain reschedule keeps the chaining
    assert p.schedule.duration_workdays == 4 and p.schedule.resource_leveled


def test_utilization_and_markdown(project_input):
    p = Project(input=project_input, tasks=[T("a", 5, "python"), T("b", 2, "ui-design")])
    r = level(p)
    weeks, util = weekly_utilization(p)
    assert weeks[0] == date(2026, 11, 30)
    assert util["Ana"][0] == 100                  # Tue-Fri all booked, Mon not a project day?
    md = workload_markdown(p, r)
    assert "Skill gaps" in md and "Weekly utilization" in md and "| Ana |" in md


def test_leveled_load_never_exceeds_capacity(project_input):
    import random
    rng = random.Random(1)
    tasks = []
    for i in range(30):
        deps = [f"t{j}" for j in rng.sample(range(i), min(i, rng.randint(0, 2)))]
        tasks.append(T(f"t{i}", rng.choice([0.5, 1, 1.5, 2.5, 3]),
                       rng.choice(["python", "react-native", "sql", "design"]), *deps))
    p = Project(input=project_input, tasks=tasks)
    r = level(p)
    assert max(r.peak_load_before.values()) > 1
    assert max(peak_load(p).values()) <= 1 + 1e-6
    for t in p.tasks:                       # dependencies still hold
        for d in t.depends_on:
            assert p.task(d).early_finish <= t.early_start
