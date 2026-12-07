"""Gantt rendering: interactive Plotly (HTML / Streamlit) and Mermaid (Markdown reports)."""

from __future__ import annotations

import re
from datetime import timedelta

from .models import Project, Task
from .scheduling import EPS, topo_order

CRIT_COLOR, NORMAL_COLOR, DONE_COLOR = "#d62728", "#4c78a8", "#9e9e9e"


def _branches(project: Project) -> dict[str, str]:
    """Task id -> top-level WBS branch name, e.g. '3.2.1' -> '3 Backend'."""
    top = {n.id: f"{n.id} {n.name}" for n in project.wbs}
    return {t.id: top.get(t.id.split(".")[0], "Other") for t in project.tasks}


def _scheduled(project: Project) -> list[Task]:
    if project.schedule is None or any(t.early_start is None for t in project.tasks):
        raise ValueError("Project is not scheduled; run scheduling first.")
    branch = _branches(project)
    # group by WBS branch, then by start date
    return sorted(topo_order(project.tasks),
                  key=lambda t: (branch[t.id].split(" ")[0].zfill(3), t.early_start, t.id))


def plotly_figure(project: Project):
    import plotly.graph_objects as go

    tasks = _scheduled(project)
    branch = _branches(project)
    fig = go.Figure()
    for t in tasks:
        done = t.status.value == "done"
        crit = not done and (t.total_float or 0) <= EPS  # finished work cannot slip
        start, end = t.early_start, t.early_finish + timedelta(days=1)
        label = f"{t.id} {t.name}" + (f" · {t.assignee}" if t.assignee else "")
        fig.add_trace(go.Bar(
            y=[label], base=[start.isoformat()], orientation="h",
            x=[(end - start).total_seconds() * 1000],
            marker_color=DONE_COLOR if done else CRIT_COLOR if crit else NORMAL_COLOR,
            showlegend=False,
            hovertemplate=(f"<b>{label}</b><br>{branch[t.id]}<br>{t.early_start} → "
                           f"{t.early_finish}<br>{t.duration_days:g} working days · "
                           f"float {t.total_float:g}<br>"
                           f"{'CRITICAL' if crit else ''} {t.percent_complete:g}% done"
                           f"{'<br>' + t.assignee if t.assignee else ''}<extra></extra>"),
        ))
    if project.charter:
        for m in project.charter.milestones:
            if m.target_date:
                x = m.target_date.isoformat()
                fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=1, yref="paper",
                              line=dict(color="#f2a900", dash="dot", width=1))
                fig.add_annotation(x=x, y=0, yref="paper", text=m.name, showarrow=False,
                                   textangle=-90, xanchor="left", yanchor="bottom",
                                   font=dict(size=10, color="#b07c00"))
    deadline = project.input.end_date.isoformat()
    fig.add_shape(type="line", x0=deadline, x1=deadline, y0=0, y1=1, yref="paper",
                  line=dict(color="black", dash="dash"))
    fig.add_annotation(x=deadline, y=1, yref="paper", text="Deadline", showarrow=False,
                       yanchor="bottom")
    # legend entries for the bar colors
    for name, color in (("Critical", CRIT_COLOR), ("Has float", NORMAL_COLOR), ("Done", DONE_COLOR)):
        fig.add_trace(go.Bar(x=[None], y=[None], marker_color=color, name=name, orientation="h"))
    fig.update_layout(
        title=f"{project.name} — schedule (finish {project.schedule.finish})",
        barmode="overlay", xaxis=dict(type="date", title=None),
        yaxis=dict(autorange="reversed", title=None, automargin=True),
        height=max(400, 22 * len(tasks) + 160), margin=dict(l=10, r=10, t=60, b=40),
        legend=dict(orientation="h", y=-0.03 - 6 / max(len(tasks), 1)),
    )
    return fig


def write_html(project: Project, path: str) -> None:
    plotly_figure(project).write_html(path, include_plotlyjs="cdn")


def _mermaid_text(s: str) -> str:
    return re.sub(r"[:#;]", " ", s).strip()


def mermaid(project: Project) -> str:
    """Mermaid `gantt` block. Each task gets explicit start/end dates so the
    chart matches the CPM result exactly."""
    tasks = _scheduled(project)
    branch = _branches(project)
    lines = ["```mermaid", "gantt", f"    title {_mermaid_text(project.name)}",
             "    dateFormat YYYY-MM-DD", "    axisFormat %b %d", "    excludes weekends"]
    current = None
    for t in tasks:
        if branch[t.id] != current:
            current = branch[t.id]
            lines.append(f"    section {_mermaid_text(current)}")
        tags = []
        if t.status.value == "done":
            tags.append("done")
        elif t.status.value == "in_progress":
            tags.append("active")
        if t.status.value != "done" and (t.total_float or 0) <= EPS:
            tags.append("crit")
        tid = "t" + t.id.replace(".", "_")
        end = t.early_finish + timedelta(days=1)  # Mermaid end dates are exclusive
        who = f" ({t.assignee})" if t.assignee else ""
        lines.append(f"    {_mermaid_text(t.id + ' ' + t.name + who)} :{', '.join(tags + [tid])}, "
                     f"{t.early_start}, {end}")
    if project.charter:
        lines.append("    section Milestones")
        for i, m in enumerate(project.charter.milestones):
            if m.target_date:
                lines.append(f"    {_mermaid_text(m.name)} :milestone, m{i}, {m.target_date}, 0d")
    lines.append("```")
    return "\n".join(lines)
