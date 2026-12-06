from datetime import date

import pytest

from pm_agent.models import Member, ProjectInput


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PM_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("PM_DB", raising=False)
    monkeypatch.delenv("PM_LLM_LOG", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PM_SEED_DEMO", raising=False)
    monkeypatch.delenv("PM_SEED_FILE", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "")


@pytest.fixture
def project_input() -> ProjectInput:
    return ProjectInput(
        name="Campus Events App",
        description="Mobile app for students to discover and RSVP to campus events.",
        budget=50_000,
        start_date=date(2026, 12, 1),
        end_date=date(2027, 3, 1),
        team=[Member(name="Ana", role="Backend", skills=["python", "sql"]),
              Member(name="Ben", role="Mobile", skills=["react-native"], hours_per_week=30)],
    )
