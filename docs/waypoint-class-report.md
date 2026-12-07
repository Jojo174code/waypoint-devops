# PM-Agent: An AI Project-Management Agent for Software Development Projects

Final project report · December 2026

## 1. Problem and goal

Project managers on small-to-medium software projects spend much of their week on
routine work: writing the charter and scope, breaking the work down, building and
re-building the schedule, chasing progress, keeping a risk register current and
writing the weekly status update. PM-Agent automates that routine work. From a project
description, budget, timeline and team it produces a charter, scope statement and work
breakdown structure. It then schedules the work, assigns people, tracks progress, flags
risks and writes the weekly status report. A chat assistant lets the team update and
query the project in plain English ("Ana finished the organizer API yesterday").

The brief lists seven objectives. Each one maps to one module:

| # | Objective (brief) | Where it lives | LLM or code |
|---|---|---|---|
| 1 | Project charter from a description | `planning.py`, `prompts/charter.md` | LLM, schema-checked |
| 2 | Work breakdown structure | `planning.py`, `prompts/wbs.md` | LLM drafts, code validates |
| 3 | Schedule and Gantt chart | `scheduling.py`, `gantt.py`, Schedule page | Code (CPM) |
| 4 | Track progress and milestones | `tracking.py`, Board and Overview pages, agent | Code |
| 5 | Risks and mitigation plans | `risks.py`, `prompts/risks.md` | Rules + LLM |
| 6 | Weekly status reports | `reporting.py`, `prompts/status_report.md` | Code facts + LLM narrative |
| 7 | Resource allocation and workload balancing | `resources.py`, Team page | Code |

## 2. Design principle: the LLM handles language, code handles math and state

LLMs are good at turning a vague description into a structured plan and at writing
clear prose. They are bad at arithmetic, date maths and remembering state. PM-Agent
therefore splits the work:

- **The LLM** writes the charter, scope and WBS (with three-point estimates, required
  skills and dependencies). It also proposes risk mitigations, writes the status-report
  narrative, drafts the system design of the product being built, and interprets chat
  messages as tool calls.
- **Deterministic code** does everything that must be correct and repeatable: critical
  path scheduling, working-day calendars, resource leveling, progress roll-ups, earned
  value, rule-based risk detection and the facts in the status report.

### The model drafts, code checks

Every LLM output that enters the system goes through `llm.structured()`. The response
is first validated against a Pydantic schema. Then a semantic checker written for that
output runs on it. For the WBS, for example, the checker requires unique ids, every
parent to exist, no dependency cycles, every work package to have an estimate,
dependencies only between work packages, and effort that fits the team's capacity.
Any problems go back to the model as a follow-up message, and it retries (three
retries for the WBS, two elsewhere). This loop is the main reason planning almost always succeeds (see section 6).

The status report uses the same idea for grounding. Code computes the facts:
completed, slipped, upcoming, blocked, RAG status, SPI and forecast. The model only
writes prose around them. A grounding check then rejects any number or date in the
narrative that does not appear in the fact sheet.

## 3. Architecture

```
          React web app (9 pages)          Typer CLI          Chat assistant
                     \                        |                    /
                      +------- FastAPI -------+----- Agent loop ---+
                                   |              (tool calling)
   +-----------+-----------+-------+------+-----------+-----------+-----------+
 planning   scheduling   tracking    resources     risks     reporting    design
 (LLM)      (CPM)        (code)      (code)       (rules+LLM) (code+LLM)  (LLM)
   +-----------+-----------+-------+------+-----------+-----------+-----------+
                                   |
                 SQLite store + weekly snapshots   ·   llm_calls.jsonl (cost/latency log)
```

| Concern | Choice |
|---|---|
| Language | Python 3.12 (`uv`), about 3,500 lines in `src/pm_agent` |
| LLM access | OpenRouter (OpenAI-compatible API); default model `anthropic/claude-haiku-5.5`, set with `PM_MODEL` |
| Schemas | Pydantic v2 |
| Storage | SQLite with weekly snapshots, used for week-over-week report diffs |
| Web UI | React + TypeScript + Vite + Tailwind + shadcn/ui, served by FastAPI |
| Tests | pytest: 65 offline tests with the LLM mocked, plus live tests behind `-m live` |
| Observability | Every LLM call is logged with model, prompt tag, tokens, cost and latency |

All prompts live in `prompts/` as files. Every prompt change is recorded in
`PROMPTS.md` with the reason for it.

## 4. Modules

### 4.1 Charter and scope (objective 1)
Input: name, description, budget, start date, deadline, and team members with their
skills and weekly hours. Output: a charter (purpose, objectives, success criteria,
stakeholders, milestones, budget summary, assumptions, constraints) and a scope
statement (in and out of scope, deliverables, acceptance criteria).

### 4.2 Work breakdown structure (objective 2)
A WBS three levels deep. Each work package has optimistic, likely and pessimistic
estimates in days, a required skill, and dependencies. The PERT expected duration
(O + 4M + P) / 6 feeds the scheduler. The WBS is returned as a flat list with
`parent_id` rather than a nested tree, because some providers reject recursive JSON
schemas. Estimates are three flat fields, because Gemini returned empty nested estimate
objects (section 6.4).

### 4.3 Schedule and Gantt (objective 3)
The schedule uses its own CPM implementation: forward and backward passes, total
float and the critical path. It runs over working days (weekends skipped) and treats
resource assignments as extra precedence links, so one person never works two tasks at
once. Once the work has started, completed and in-progress tasks pin the schedule to
the status date. A baseline is saved when the plan is created, so slippage can be
measured. The Gantt chart highlights the critical path, milestones and the baseline.

### 4.4 Progress tracking (objective 4)
Tasks carry status, percent complete, actual start and finish dates, and notes.
Updates come from the Board page, the CLI or the chat assistant. Progress rolls up
through the WBS weighted by effort. Earned value (PV, EV, SPI) is computed against the
baseline, and each milestone is marked on track, late, missed, done or done late
against its forecast. Overview shows
the forecast finish against both the baseline and the deadline.

### 4.5 Risks (objective 5)
Risks come from two sources:
1. **Nine deterministic rules**, which are re-checked every time: deadline overrun,
   over-allocated people, required skills nobody has, single points of failure on a
   critical-path skill, near-critical fragility, low SPI, critical tasks slipping,
   blocked work, and late or missed milestones.
2. **LLM-identified risks** from the project description (technical, vendor, scope),
   plus mitigation plans for the rule-based risks. Owners must be team members or
   named roles.

Each risk has a probability x impact score (1–25) and appears in a heat map. Rule
risks close themselves when their condition clears.

### 4.6 Weekly status reports (objective 6)
Code diffs this week's snapshot against last week's. It collects completed and slipped
tasks, upcoming work, blocked items, milestone changes, SPI, forecast, RAG status and
the top risks. The LLM writes the executive summary, highlights, concerns and next
steps from those facts only. The grounding check described in section 2 rejects
invented numbers or dates and sends them back to the model.

### 4.7 Resources and workload balancing (objective 7)
Tasks are placed one at a time in priority order: among the tasks whose predecessors
are done, the one with the earliest CPM late start goes first, which puts critical
tasks first. Each task goes to a best-skill-match team member, choosing whoever can
finish it earliest given what is already in their calendar. Nobody is ever booked on
two tasks at once. Manual assignments are locked and survive re-leveling. The
Team page shows weekly utilization per person and any skill gaps.

### 4.8 Chat assistant (agent)
The assistant is a tool-calling loop over OpenRouter with ten tools: `get_overview`,
`find_tasks`, `update_task`, `get_workload`, `assign_task`, `level_resources`,
`get_risks`, `assess_risks`, `generate_status_report` and `get_plan`. Arguments are
validated before they run. Relative dates ("yesterday") resolve against the project's
status date. The UI lists every write the agent made, and the agent refuses actions it
has no tool for, such as deleting a task.

### 4.9 System design (extra)
From the description, scope and WBS, the LLM drafts the architecture of the product
the team is building: clients, services, workers, data stores and third-party
services, with labelled connections. Each component links back to the WBS items that
build it. Code checks the draft: 4–16 components, unique ids, at least one client,
every connection between known components, no orphan components, and real WBS ids.
The web page draws it as a layered flowchart, with each component's progress rolled
up from its tasks. The CLI exports it as Mermaid.

## 5. User interface

`uv run pm-agent ui` starts the web app. Its pages:

- **Overview**: RAG status, percent complete, SPI, forecast vs deadline, milestones and attention items.
- **Schedule**: interactive Gantt chart with the critical path and baseline.
- **Board**: tasks by status, with inline progress updates.
- **Team**: utilization per person and skill gaps.
- **Risks**: heat map and register.
- **Reports**: generated weekly status reports.
- **Plan**: charter, scope and WBS.
- **Assistant**: the chat agent.
- **System design**: the architecture diagram.

The CLI covers the same workflow (`new`, `schedule`, `level`, `update`, `progress`,
`risks`, `report`, `design`, `chat`), and every output can be exported as Markdown.
`examples/` holds a complete worked example (Campus Events App) with six weeks of
simulated progress.

## 6. Evaluation

All numbers come from `evals/run_eval.py`, and `evals/summarize.py` turns them into
tables and figures. Raw per-run records, every LLM call and the generated plans are in
`evals/results/2026-11-19/`.

### 6.1 Method

| Suite | What runs | How it is scored |
|---|---|---|
| Planning | 10 sample projects (e-commerce, mobile fitness, data pipeline, ML classifier, internal tool, SaaS API, game backend, IoT dashboard, CRM migration, tight-deadline app), each planned from scratch | Automatic checks: plan produced, validity on first try, work packages, effort vs capacity, leveled finish vs deadline. Plus a blind LLM judge (1–5) on specificity, completeness, realism, measurability and consistency |
| Status reports | One fixed fact sheet, 3 repeats | Grounding check (invented numbers or dates), word count, blind LLM judge (1–5) on accuracy, clarity, actionability and concision |
| Agent | 12 scripted chat scenarios on the simulated project, 3 repeats each | Pass or fail on the project state after the turn: the right task changed and the right fields set; for questions and refused requests, the project left unchanged |

The judge (`openai/gpt-6.1-sol`) is from a different model family than any model being
tested, and it never sees which model wrote the output. The agent scenarios include
traps: a task that is already done, an ambiguous task name, a relative date
("yesterday"), two updates in one message, and a request the agent has no tool for
(deleting a task).

**Models.** The main comparison is between the two low-cost models the system is meant
to run on: `anthropic/claude-haiku-5.5` (the default) and `google/gemini-3.8-flash`.
Opus 5.5 and Sonnet 5.5 were also run as an upper reference, but their runs stopped
part-way when the evaluation budget ran out. Their numbers below come from the runs that
finished, and they were not re-run because the cheap models were the point of the
comparison. Total evaluation spend was $12.09, of which the judge cost $1.17.

### 6.2 Planning

| Model | Plan produced | Valid first try | Judge overall | Specificity | Completeness | Realism | Measurability | Consistency | Work packages | Fits deadline | Cost / plan | Median time |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5 | 10/10 | 80% | **2.9** | 5.0 | 3.4 | 2.1 | 4.0 | 2.8 | 50.5 | 20% | $0.011 | 71 s |
| Gemini 3.8 Flash | 10/10 | 90% | **2.9** | 4.3 | 3.1 | 2.0 | 4.0 | 2.7 | 29.1 | 30% | $0.050 | 69 s |
| *Opus 5.5 (ref.)\** | 10/10 | 90% | 3.2 | 5.0 | 4.0 | 2.5 | 4.1 | 3.0 | 57.3 | 20% | $0.384 | 179 s |
| *Sonnet 5.5 (ref.)\** | 10/10 | 60% | 3.3 | 5.0 | 4.0 | 2.4 | 4.1 | 3.1 | 61.5 | 10% | $0.279 | 932 s |

\* Run on the earlier WBS schema (section 6.4), so not strictly comparable.

![Plan quality by criterion](evals/results/2026-11-19/figures/plan_quality.svg)

![Plan quality vs cost and time](evals/results/2026-11-19/figures/quality_vs_cost.svg)

- **Every run produced a valid plan.** The check-and-retry loop turned every first draft
  that failed validation into a valid plan, at an average of 2.1–2.3 LLM calls per plan.
  Nothing invalid was ever saved.
- **The small models are close to the large ones.** Haiku scores 2.9 overall against
  3.2–3.3 for Opus and Sonnet, at about 1/35 of Opus's cost per plan. The largest gap is
  completeness (3.4 vs 4.0). Specificity and measurability are already near the top of
  the scale.
- **Realism is the weak point for every model** (2.0–2.5). Plans are well structured,
  but their estimates are optimistic, and only 10–30% of them finish by the deadline
  once leveled for real team capacity. The average leveled overrun is about 18–19
  working days for both cheap models. The scheduler surfaces this immediately, through
  the deadline-overrun risk, but the planner does not yet fix it (section 7).
- **Gemini writes coarser plans**, with 29 work packages against 50 for Haiku. That
  gives a lower load ratio (0.67 vs 0.79) and slightly more plans that fit the
  deadline, at about 4.5x Haiku's cost.

### 6.3 Status reports and agent

| Model | Grounded first try | Judge overall | Accuracy | Actionability | Concision | Words | Cost / report |
|---|---|---|---|---|---|---|---|
| Haiku 5.5 | 3/3 | 3.0 | 3.0 | 4.0 | 2.0 | 700 | $0.001 |
| Gemini 3.8 Flash | 3/3 | 3.3 | 3.7 | 4.0 | 3.0 | 396 | $0.012 |
| *Opus 5.5 (ref.)* | 3/3 | 3.7 | 3.7 | 4.7 | 2.7 | 684 | $0.058 |

| Model | Scenarios passed | Tool calls / turn | Cost / turn | Median time |
|---|---|---|---|---|
| Haiku 5.5 | 36/36 (100%) | 2.5 | $0.001 | 5.3 s |
| Gemini 3.8 Flash | 36/36 (100%) | 2.7 | $0.007 | 9.8 s |
| *Opus 5.5 (ref.)* | 13/13 completed | 3.2 | $0.055 | 11.7 s |
| *Sonnet 5.5 (ref.)* | 3/3 completed | 2.3 | $0.021 | 7.4 s |

![Agent scenarios](evals/results/2026-11-19/figures/agent_scenarios.svg)

Every report passed the grounding check on the first try, so no model invented a number
or date. Haiku's reports are accurate but long, and the judge marks them down for
concision. The agent passed every scenario on both cheap models, including all the trap
scenarios. Because the tools do the state changes and validate their arguments, the
model only has to pick the right tool and task, and even the smallest model does that
reliably.

### 6.4 Bugs the evaluation found

The evaluation found two real defects, and both are fixed:

1. **Gemini produced no valid plans at first (0/10).** On the first schema, a nested
   optional `estimate` object, Gemini returned empty estimates for every work package.
   Flattening the estimates into three number fields did not fix it. The actual cause
   was that Pydantic leaves fields with default values out of the JSON schema's
   `required` list, and Gemini's structured-output mode never emits fields that are not
   required. Feeding the error back did not help, because the model was following the
   schema. The fix (`llm.response_schema`) marks every property as required in the
   schema sent to the provider, while the defaults still apply on validation. After the
   fix Gemini went to 10/10, with 90% valid on the first try. This is why Opus and
   Sonnet, run before the fix, are marked as reference only.
2. **Re-runs were billed for earlier attempts.** Run ids were reused when a failed run
   was retried, so cost and attempt counts added up across attempts. Run ids now
   include a per-invocation session stamp, and the affected records were recomputed
   from the call log using only each run's latest attempt.

### 6.5 Choice of default model

Haiku 5.5 is the default. Its plans score within 0.3–0.4 of Opus and Sonnet, it passes
every agent scenario, and a full plan costs about a cent. That is roughly 35 times
cheaper than Opus and 25 times cheaper than Sonnet. The model can be changed with
`PM_MODEL` or `--model` on any command.

## 7. Limitations and future work

- **Plan realism is the weakest dimension** (judge 2.0–2.5 for every model). Plans
  are well formed but optimistic, and only 10–30% fit the deadline once leveled. A next step is to feed the CPM result back to the model
  ("this plan finishes 3 weeks late; cut or re-sequence") as a second check loop.
- **The leveler is greedy, not optimal.** It never overloads anyone, but it can
  lengthen the schedule more than an optimizer would.
- **Single user, local storage.** There are no accounts, permissions or concurrent
  editing, and no integration with Jira or GitHub issues.
- **Evaluation scale.** Ten projects and twelve agent scenarios are enough to compare
  models but not to make strong statistical claims. Judge scores come from a single
  LLM judge, not human PMs.

## 8. Conclusion

PM-Agent meets all seven objectives in the brief. The key design decision was to let
the model write language and let code own maths and state, with every model output
checked before it is saved. That makes the system reliable even on a small, cheap
model: Haiku produces valid plans and grounded reports and passes the agent
scenarios for about a cent per plan.
