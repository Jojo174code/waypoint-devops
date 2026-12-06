"""Conversational PM agent: natural language -> tool calls over the project.

The agent never edits project data directly; every read and write goes
through the same tested functions the CLI uses (tracking, resources, risks,
reporting). It works on one project at a time with a session status date.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from . import llm
from .models import Project, RiskStatus, TaskStatus
from .store import Store

MAX_STEPS = 10


def _fn(name: str, description: str, properties: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {},
                       "required": required or []}}}


_DATE = {"type": "string", "description": "YYYY-MM-DD"}

TOOLS = [
    _fn("get_overview", "Progress summary as of the status date: % complete, SPI, forecast vs "
        "baseline and deadline, RAG, milestones, overdue/slipping/blocked tasks."),
    _fn("find_tasks", "Search tasks. Use this to resolve a task the user names in words to its id.",
        {"query": {"type": "string", "description": "Words to match in task id or name"},
         "status": {"type": "string", "enum": [s.value for s in TaskStatus]},
         "assignee": {"type": "string"},
         "critical_only": {"type": "boolean"}}),
    _fn("update_task", "Record progress on a task. Setting percent 100 or status done marks it done.",
        {"task_id": {"type": "string"},
         "percent": {"type": "number", "minimum": 0, "maximum": 100},
         "status": {"type": "string", "enum": [s.value for s in TaskStatus]},
         "actual_start": _DATE, "actual_finish": _DATE,
         "note": {"type": "string"}}, ["task_id"]),
    _fn("get_workload", "Each member's assigned effort, capacity and load, plus skill gaps."),
    _fn("assign_task", "Assign a task to a team member (locked) and re-level the schedule.",
        {"task_id": {"type": "string"}, "member": {"type": "string"}}, ["task_id", "member"]),
    _fn("level_resources", "Re-run resource leveling for remaining work from the status date."),
    _fn("get_risks", "The open risk register, highest score first."),
    _fn("assess_risks", "Re-run risk detection (rules + AI mitigations). Slower; uses the LLM.",
        {"refresh_ai_risks": {"type": "boolean",
                              "description": "Regenerate AI-identified risks from scratch"}}),
    _fn("generate_status_report", "Write the weekly status report as of the status date. "
        "Slower; uses the LLM. Returns the report Markdown."),
    _fn("get_plan", "Charter, scope statement and WBS summary.",
        {"section": {"type": "string", "enum": ["charter", "scope", "wbs", "all"]}}),
]


@dataclass
class AgentSession:
    project_id: str
    as_of: date = field(default_factory=date.today)
    model: str | None = None
    store: Store = field(default_factory=Store)
    messages: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)   # writes performed, for the UI

    # ----- tool implementations -----

    def _load(self) -> Project:
        return self.store.get(self.project_id)

    def get_overview(self) -> str:
        from .tracking import progress_markdown, summarize
        p = self._load()
        s = summarize(p, self.as_of)
        self.store.save(p)
        return progress_markdown(p, s)

    def find_tasks(self, query: str = "", status: str | None = None, assignee: str | None = None,
                   critical_only: bool = False) -> str:
        p = self._load()
        words = [w for w in query.lower().split() if w]
        crit = set(p.schedule.critical_path) if p.schedule else set()
        rows = []
        for t in p.tasks:
            hay = f"{t.id} {t.name} {t.skill}".lower()
            if words and not all(w in hay for w in words):
                continue
            if status and t.status.value != status:
                continue
            if assignee and (t.assignee or "").lower() != assignee.lower():
                continue
            if critical_only and t.id not in crit:
                continue
            rows.append(f"{t.id} | {t.name} | {t.assignee or '-'} | {t.status.value} "
                        f"{t.percent_complete:g}% | {t.early_start}..{t.early_finish}"
                        f"{' | CRITICAL' if t.id in crit else ''}")
        if not rows and words:
            # fall back to any-word match so near misses still surface
            rows = [f"{t.id} | {t.name} | {t.assignee or '-'} | {t.status.value}"
                    for t in p.tasks if any(w in f"{t.id} {t.name}".lower() for w in words)]
        return ("id | name | assignee | status | dates\n" + "\n".join(rows[:40])
                + (f"\n… {len(rows) - 40} more" if len(rows) > 40 else "")) if rows else "No matching tasks."

    def update_task(self, task_id: str, percent: float | None = None, status: str | None = None,
                    actual_start: str | None = None, actual_finish: str | None = None,
                    note: str | None = None) -> str:
        from .tracking import update_task
        p = self._load()

        def d(v: str | None) -> date | None:
            return date.fromisoformat(v) if v else None

        warnings = update_task(p, task_id, as_of=self.as_of, percent=percent, status=status,
                               actual_start=d(actual_start), actual_finish=d(actual_finish),
                               note=note)
        self.store.save(p)
        t = p.task(task_id)
        msg = f"Updated {t.id} {t.name}: {t.status.value}, {t.percent_complete:g}%"
        if t.actual_finish:
            msg += f", finished {t.actual_finish}"
        self.actions.append(msg)
        return msg + "".join(f"\nwarning: {w}" for w in warnings)

    def get_workload(self) -> str:
        from .resources import workload_markdown
        p = self._load()
        return workload_markdown(p).split("### Weekly utilization")[0]

    def assign_task(self, task_id: str, member: str) -> str:
        from .resources import assign, level
        p = self._load()
        assign(p, task_id, member)
        r = level(p, as_of=self.as_of)
        self.store.save(p)
        msg = f"Assigned {task_id} to {p.task(task_id).assignee}; forecast finish {r.finish_after}"
        self.actions.append(msg)
        return msg

    def level_resources(self) -> str:
        from .resources import level
        p = self._load()
        r = level(p, as_of=self.as_of)
        self.store.save(p)
        msg = (f"Re-leveled: forecast finish {r.finish_after} "
               f"(unleveled {r.finish_before}); {len(r.skill_gaps)} skill gaps")
        self.actions.append(msg)
        return msg

    def get_risks(self) -> str:
        p = self._load()
        rs = sorted((r for r in p.risks if r.status != RiskStatus.closed), key=lambda r: -r.score)
        if not rs:
            return "No open risks. Run assess_risks to detect them."
        return "\n".join(f"[{r.score}] {r.title} (owner {r.owner or '-'}): "
                         f"{r.evidence or r.description} | Mitigation: {r.mitigation or '-'}"
                         for r in rs[:15])

    def assess_risks(self, refresh_ai_risks: bool = False) -> str:
        from .risks import assess
        p = self._load()
        st = assess(p, as_of=self.as_of, refresh_llm=refresh_ai_risks, model=self.model)
        self.store.save(p)
        msg = (f"Risk register updated: {st['rule_new']} new rule risks, {st['rule_closed']} "
               f"closed, {st['llm_new']} new AI risks, {st['mitigated']} mitigations written")
        self.actions.append(msg)
        return msg + "\n" + self.get_risks()

    def generate_status_report(self) -> str:
        from .reporting import generate_report
        p = self._load()
        r = generate_report(p, self.as_of, store=self.store, model=self.model)
        self.actions.append(f"Generated status report for {r.as_of} ({r.rag.upper()})")
        return r.markdown

    def get_plan(self, section: str = "all") -> str:
        from .planning import project_markdown
        md = project_markdown(self._load())
        heads = {"charter": "## Project Charter", "scope": "## Scope Statement",
                 "wbs": "## Work Breakdown Structure"}
        if section in heads and heads[section] in md:
            part = md.split(heads[section], 1)[1]
            nxt = [part.find(h) for h in heads.values() if h in part]
            return heads[section] + (part[:min(nxt)] if nxt else part)
        return md

    # ----- loop -----

    def _system(self) -> str:
        p = self._load()
        team = ", ".join(f"{m.name} ({m.role})" for m in p.input.team)
        return llm.load_prompt("agent.md", project_name=p.name, as_of=self.as_of,
                               weekday=self.as_of.strftime("%A"), team=team,
                               start=p.input.start_date, end=p.input.end_date)

    def _call(self, name: str, args: dict[str, Any]) -> str:
        fn: Callable[..., str] | None = getattr(self, name, None) if name in {
            t["function"]["name"] for t in TOOLS} else None
        if fn is None:
            return f"error: unknown tool {name}"
        try:
            return fn(**args)
        except (KeyError, ValueError, TypeError) as e:
            return f"error: {e}"

    def ask(self, user_text: str) -> str:
        """One user turn: run the tool loop until the model answers in text."""
        if not self.messages:
            self.messages.append({"role": "system", "content": self._system()})
        self.messages.append({"role": "user", "content": user_text})
        for _ in range(MAX_STEPS):
            msg = llm.chat(self.messages, model=self.model, tools=TOOLS, tag="agent",
                           max_tokens=4000, temperature=0)
            msg.pop("finish_reason", None)
            msg.pop("refusal", None)
            self.messages.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                return msg.get("content") or ""
            for c in calls:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except json.JSONDecodeError as e:
                    result = f"error: arguments were not valid JSON ({e})"
                else:
                    result = self._call(c["function"]["name"], args)
                self.messages.append({"role": "tool", "tool_call_id": c["id"],
                                      "content": result[:12000]})
        return "I stopped after too many steps; please narrow the request."
