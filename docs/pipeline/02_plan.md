# 02 Plan: Waypoint DevOps (architect)

## Repo findings
- 67 tests; `tests/conftest.py` already isolates `PM_DATA_DIR`.
- ruff with `select = E4,E7,E9,F,I`: 20 findings (12 auto-fixable, 2 E731 in `agent.py:113` and `reporting.py:74`, 1 F841 in `tests/test_risks_reporting.py:138`, 5 E702 in `evals/`, which is excluded).
- gitleaks: no leaks in the 21 existing commits.
- Seed: `evals/fixtures/campus_sim.json` is a full `Project` dump (id `afca6e81`, 65 tasks). No API key needed.
- `api.DIST` and `llm.PROMPTS_DIR` use `parents[2]`: the image must keep code at `/app/src` (editable install).
- `_jobs` and `_sessions` are in-memory per pod: Services use `sessionAffinity: ClientIP`.
- Images: `postgres:18.6-alpine` (uid 70), `python:3.12.16-slim-trixie`.

## Approach
- **Store:** Postgres path when `DATABASE_URL` is set; same SQL with `?` to `%s`; TEXT columns; `pg_advisory_xact_lock` around schema creation; `INSERT ... ON CONFLICT DO NOTHING` for the seed. No SQLAlchemy or pool.
- **DB password** not in the URL: ConfigMap holds `postgresql://waypoint@postgres:5432/waypoint`, Secret supplies `PGPASSWORD`.
- **Multi-arch images** (linux/amd64 + linux/arm64) so graders on Apple Silicon and x86 both pull; `make load` as offline fallback.

## Files
- `src/pm_agent/store.py`: `Store(path=None, url=None)`, `_conn()` for sqlite3 or `psycopg.connect(url, connect_timeout=3)`, `_sql()`, once-per-process Postgres init under advisory lock, new `ping()` and `insert_if_absent(p) -> bool`.
- `src/pm_agent/config.py`: `database_url`, `seed_demo` (`PM_SEED_DEMO=="1"`), `seed_file` (`PM_SEED_FILE`, default `examples/campus_events_project.json`).
- `examples/campus_events_project.json`: copy of `evals/fixtures/campus_sim.json`.
- `src/pm_agent/llm.py`: `MissingAPIKey(LLMError)` raised by `client()` with "no OpenRouter API key configured (...)".
- `src/pm_agent/api.py`: `GET /healthz` (no I/O); `GET /ready` (ping + seed, 503 `{"status":"unavailable"}` on failure, never echoes DSN/error text); `_ensure_seeded()`; lifespan tries seeding once without crashing; handlers `MissingAPIKey` to 503, other `LLMError` to 502.
- `pyproject.toml` / `uv.lock`: `psycopg[binary]>=3.2`, dev `ruff==0.17.6`; `[tool.ruff]` py312, line-length 100, exclude `evals`, select `E4,E7,E9,F,I`.
- `tests/conftest.py`: also clears `DATABASE_URL`, `PM_SEED_DEMO`, `PM_SEED_FILE`, sets `OPENROUTER_API_KEY=""`.
- `Dockerfile`: stage `web` (node 22 alpine on `$BUILDPLATFORM`, `npm ci && npm run build`); stage `uv` (pinned `ghcr.io/astral-sh/uv`); stage `build` (python slim, `uv sync --locked --no-dev`); runtime (python slim, user 10001, copies `.venv`, `src`, `prompts`, seed JSON, `web/dist`; `PM_DATA_DIR=/tmp/waypoint`; port 8080; no node/npm/uv). All FROMs pinned by tag + digest.
- `.dockerignore`: `.git .github .venv **/node_modules web/dist .env* __pycache__ *.db .pm-agent .pytest_cache .ruff_cache docs evals tests k8s *.md !README.md kind-config.yaml Makefile scripts`.
- `.github/workflows/ci.yml`: triggers `pull_request`, push to `main` and `v*` tags; `permissions: contents: read`; actions pinned by SHA.
  - `test`: Postgres service (trust auth), `uv sync --locked`, `ruff check .`, `pytest -ra` with `TEST_DATABASE_URL`; later `kubectl kustomize k8s` check.
  - `scan`: build amd64 `waypoint:ci`, container smoke test, pinned `aquasec/trivy` image `--exit-code 1 --severity CRITICAL --ignore-unfixed`, plus a full-severity report artifact.
  - `publish`: `needs: [test, scan]`, push events on main/tags only, `packages: write`, GHCR login with `GITHUB_TOKEN`, tags `sha-<short>`, `{{version}}`, `{{major}}.{{minor}}`, platforms amd64+arm64.
- `k8s/` (namespace `waypoint`): `kustomization.yaml` (images override, `secretGenerator` from gitignored `secrets.env`), `namespace.yaml`, `configmap.yaml`, `secrets.env.example`, `app-deployment.yaml` (2 replicas, maxUnavailable 0, non-root 10001, read-only root, drop ALL, seccomp RuntimeDefault, emptyDirs `/tmp` and `/var/lib/waypoint`, probes `/healthz` and `/ready`, requests 100m/160Mi, limits 500m/384Mi), `app-service.yaml` (ClusterIP 80 to 8080 + NodePort 30080, ClientIP affinity), `postgres-statefulset.yaml` (pinned image, uid 70, `pg_isready` probes, requests 100m/256Mi, limits 500m/512Mi, 1Gi `volumeClaimTemplates`, PGDATA under the mount), `postgres-service.yaml` (headless). Total requests 300m / 576Mi.
- `kind-config.yaml`: 30080 to host 8080.
- `Makefile`: `up secrets deploy verify load recover lint test down`.
- `scripts/verify-recovery.sh`: copy seed project, delete an app pod while polling `/healthz`, delete `postgres-0`, confirm data, scale Postgres to 0 to show `/ready` 503, scale back; tee to `docs/evidence/recovery.txt`.
- Docs: `git mv REPORT.md docs/waypoint-class-report.md`; new README (versions, quick start, `make load`, optional key, recovery, teardown, CI/CD, layout); new REPORT.md (~1,200 words: Mermaid architecture + pipeline diagrams, gating, trade-offs, evidence, limitations).

## PR sequence (squash-merge, conventional titles, no stacked PRs)
0. Create public repo `Jojo174code/waypoint-devops`, push `main` (user action: guard blocks pushes to main).
1. `ci: add ruff config and lint/test workflow` + branch protection requiring `test`.
2. `feat(store): add Postgres backend selected by DATABASE_URL`.
3. `feat(api): add health/readiness probes, demo seed and clear missing-key error`. Evidence PR A: failing test, closed unmerged.
4. `build: add multi-stage Dockerfile, .dockerignore and Trivy scan job`; require `scan`. Evidence PR B: old base image, Trivy red, closed unmerged.
5. `ci: publish multi-arch image to ghcr.io`; make the package public; logged-out `docker pull`.
6. `feat(k8s): add kind config, app Deployment and Postgres StatefulSet` + Makefile + script; tag `v0.1.0`; full grader path on a fresh cluster.
7. `docs: add DevOps README and REPORT with evidence; move class report`.

## Test plan (test-writer first)
- `tests/test_store_contract.py`, parametrized sqlite/postgres (postgres skipped without `TEST_DATABASE_URL`): round-trip, list order, cascade delete, snapshot order, KeyError, `insert_if_absent` idempotent, 2-thread concurrent init + insert gives one row.
- `tests/test_ops.py`: `/healthz` 200 with Store broken; `/ready` 200 on SQLite; `/ready` 503 on unreachable Postgres without leaking the password; seeding idempotent; missing key gives 503 with the message and the app stays healthy; LLM log under `PM_DATA_DIR`.
- CI container smoke test: non-root uid, read-only run serves `/healthz`, `/ready`, seeded `/api/projects`, `/`; no node/npm in runtime; no unpinned FROM.

## Risks
- Full suite runs on SQLite; only contract tests run on Postgres. Documented.
- Only amd64 is Trivy-scanned. Documented.
- k8s pins `0.1.0` before the tag exists; release after PR 6.
- Deleting Postgres empties Service endpoints briefly; 503 evidence uses `exec`.
- Lesson "loopback-only without TLS" deliberately not applied: DB is ClusterIP-only; accepted trade-off.
- GHCR package is private on first push; make public once.
- Postgres read-only root may break initdb; fall back and record it.
- Existing commits are not conventional; history is not rewritten.
