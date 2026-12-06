from datetime import date

import pytest

from pm_agent import llm, reporting
from pm_agent.models import Charter, Milestone, Project, RiskStatus, Task
from pm_agent.reporting import StatusNarrative, gather, grounding_issues, previous_snapshot
from pm_agent.resources import level
from pm_agent.risks import (
    Mitigation,
    RiskAssessment,
    RiskDraft,
    assess,
    check_assessment,
    detect,
    register_markdown,
    update_register,
)
from pm_agent.scheduling import set_baseline
from pm_agent.store import Store
from pm_agent.tracking import summarize, update_task

# conftest team: Ana (python, sql; 40h), Ben (react-native; 30h). Start 2026-12-01, end 2027-03-01.


def T(id, dur, skill="", *deps):
    return Task(id=id, name=f"task {id}", duration_days=dur, skill=skill, depends_on=list(deps))


def make(project_input, tasks):
    p = Project(input=project_input, tasks=tasks,
                charter=Charter(purpose="p", objectives=[], success_criteria=[], stakeholders=[],
                                budget_summary="", assumptions=["SSO ready"], constraints=[],
                                milestones=[Milestone(name="Alpha", target_date=date(2026, 12, 4))]))
    level(p)
    set_baseline(p)
    return p


def keys(findings):
    return {f.key for f in findings}


def test_rules_overallocation_gap_spof_deadline(project_input):
    # 70 days of python for Ana alone: over capacity, deadline overrun, SPOF on critical path
    tasks = [T(f"p{i}", 10, "python", *([f"p{i-1}"] if i else [])) for i in range(7)]
    tasks.append(T("d1", 2, "ui-design"))
    p = make(project_input, tasks)
    k = keys(detect(p))
    assert {"deadline", "overallocated:Ana", "skill_gap:ui-design", "spof:python"} <= k


def test_progress_rules_and_register_lifecycle(project_input):
    p = make(project_input, [T("a", 3, "python"), T("b", 4, "python", "a")])
    update_task(p, "a", as_of=date(2026, 12, 8), status="blocked", note="waiting on IT")
    prog = summarize(p, date(2026, 12, 9))
    k = keys(detect(p, prog))
    assert {"low_spi", "blocked:a", "milestone:Alpha", "critical_slip"} <= k

    new, closed = update_register(p, detect(p, prog), date(2026, 12, 9))
    assert new >= 4 and closed == 0
    # condition clears -> rule risk closes; comes back -> reopens
    update_task(p, "a", as_of=date(2026, 12, 9), status="done", actual_start=date(2026, 12, 1),
                actual_finish=date(2026, 12, 3))
    _, closed = update_register(p, detect(p, summarize(p, date(2026, 12, 9))), date(2026, 12, 9))
    assert closed >= 1
    assert next(r for r in p.risks if r.id == "R:blocked:a").status == RiskStatus.closed


def fake_assessment(need_ids, owner="Ana", n_new=4):
    return RiskAssessment(
        mitigations=[Mitigation(risk_id=i, mitigation="do x", owner=owner) for i in need_ids],
        new_risks=[RiskDraft(title=f"AI risk {i}", description="c -> e -> f", category="technical",
                             probability=2, impact=3, mitigation="m", owner="Project Manager")
                   for i in range(n_new)])


def test_check_assessment():
    ok = fake_assessment({"R:x"})
    assert check_assessment(ok, {"R:x"}, ["Ana", "Project Manager"], True) == []
    bad = fake_assessment({"R:y"}, owner="Zed", n_new=1)
    issues = "\n".join(check_assessment(bad, {"R:x"}, ["Ana", "Project Manager"], True))
    assert "Missing mitigations" in issues and "Unknown risk_id" in issues
    assert "'Zed'" in issues and "4-10" in issues


def test_assess_with_fake_llm(monkeypatch, project_input):
    p = make(project_input, [T(f"p{i}", 10, "python", *([f"p{i-1}"] if i else [])) for i in range(7)])

    def fake(messages, schema, check, **kw):
        need = {r.id for r in p.risks if r.status != RiskStatus.closed and not r.mitigation}
        a = fake_assessment(need)
        assert check(a) == []
        return a

    monkeypatch.setattr(llm, "structured", fake)
    stats = assess(p)
    assert stats["llm_new"] == 4 and stats["mitigated"] >= 2
    assert all(r.mitigation for r in p.risks)
    # second run: nothing new to ask the LLM
    monkeypatch.setattr(llm, "structured", lambda *a, **k: pytest.fail("LLM should not be called"))
    assess(p)
    md = register_markdown(p)
    assert "Risk register" in md and "AI" in md and "rule: deadline_overrun" in md


FACTS = """Status date: 2027-02-22
Percent complete: 27.6%
SPI: 0.83
Forecast finish: 2027-06-09
Tasks: 18 done, 1 in progress
  - 3.2.1 Database schema [Ana], finished 2027-02-19
Budget: $60,000"""


def test_grounding_issues():
    good = ("We are 28% complete (SPI 0.83). Ana finished 3.2.1 on 2027-02-19; "
            "forecast finish is Jun 9. 18 tasks are done.")
    assert grounding_issues(good, FACTS) == []
    bad = "We are 30% complete and will finish 2027-06-20, 12 days late; 4.1.1 slipped to Mar 3."
    issues = "\n".join(grounding_issues(bad, FACTS))
    for frag in ("number 30", "2027-06-20", "number 12", "task id 4.1.1", "'Mar 3'"):
        assert frag in issues


def test_full_report_with_fake_llm(monkeypatch, project_input, tmp_path):
    store = Store()
    p = make(project_input, [T("a", 3, "python"), T("b", 4, "python", "a"),
                             T("c", 2, "react-native")])
    store.save(p)
    store.snapshot(p, "baseline")
    update_task(p, "a", as_of=date(2026, 12, 3), status="done", actual_start=date(2026, 12, 1))
    summarize(p, date(2026, 12, 4))
    store.save(p)
    store.snapshot(p, "status 2026-12-04")
    update_task(p, "b", as_of=date(2026, 12, 9), percent=50)

    prev, label = previous_snapshot(store, p.id, date(2026, 12, 11))
    assert label == "status 2026-12-04"
    facts = gather(p, date(2026, 12, 11), prev, label)
    assert [t.id for t in facts.started] == ["b"] and facts.completed == []

    calls = []

    def fake_structured_with_issues(messages, schema, check, **kw):
        n = StatusNarrative(executive_summary="Bad number 99%.", accomplishments=["a"],
                            issues=["i"], decisions_needed=[], next_steps=["n"])
        calls.append(check(n))
        return n, check(n)

    monkeypatch.setattr(llm, "structured_with_issues", fake_structured_with_issues)
    monkeypatch.setattr(llm, "structured",
                        lambda m, schema, check, **k: fake_assessment(
                            {r.id for r in p.risks if r.status != RiskStatus.closed
                             and not r.mitigation}))
    r = reporting.generate_report(p, date(2026, 12, 11), store=store)
    assert calls and "number 99" in calls[0][0]
    assert r.grounding_issues and "unverified in narrative" in r.markdown
    assert "# Weekly status report" in r.markdown and "| SPI |" in r.markdown
    assert store.get(p.id).reports[-1].as_of == date(2026, 12, 11)
