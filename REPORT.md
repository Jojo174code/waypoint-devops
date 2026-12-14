# Waypoint DevOps: Technical Report

Waypoint is an AI project-management web app (FastAPI, React, OpenRouter). This report covers how it is packaged, gated in CI, deployed to kind and checked for recovery. Run steps are in [README.md](README.md). All 47 screenshots are in the appendix (section 5), and every captured log is indexed in [docs/evidence/README.md](docs/evidence/README.md). Versions: Docker 29.4.3, kind v0.33.0, kubectl v1.37.2, Kubernetes v1.37.0, macOS arm64.

## 1. Architecture and pipeline

```mermaid
flowchart LR
  subgraph ci[GitHub Actions]
    PR[PR or push] --> T[test: ruff, pytest, Postgres]
    PR --> S[scan: build, smoke test, Trivy]
    T --> P[publish on push]
    S --> P
  end
  P --> R[(ghcr.io image<br/>sha-SHORT, X.Y.Z)]
  B[Browser] -->|localhost:8080| NP
  subgraph kind[kind cluster, namespace waypoint]
    NP[NodePort 30080] --> A1[App pod 1]
    NP --> A2[App pod 2]
    A1 --> PG[Postgres StatefulSet]
    A2 --> PG
    PG --> PVC[(PVC 1Gi)]
    CM[ConfigMap] -.-> A1
    SE[Secrets] -.-> A2
  end
  R -->|pull 0.1.1| A1
```

The browser reaches `localhost:8080`, which kind maps to NodePort 30080. The Service sends requests to two app pods; each serves the API and the React build on port 8080, with ClientIP affinity because jobs and chat sessions live in pod memory. A ClusterIP Service also fronts the pods. The app reaches Postgres through a headless Service; its data is on the claim `data-postgres-0`, and a NetworkPolicy admits port 5432 only from app pods. Settings come from a ConfigMap; the database password and the optional OpenRouter key come from Secrets. Liveness (`/healthz`) makes no database call; readiness (`/ready`) pings the database, so an outage marks pods not ready instead of restarting them.

`test` and `scan` run on every pull request and on pushes to `main` or a `v*` tag. Branch protection on `main` requires both, applies to admins and blocks force pushes. `publish` runs only on pushes after both pass: it builds amd64 and arm64 and pushes `sha-<short SHA>`, plus `X.Y.Z` and `X.Y` on a version tag. The package is public, and an anonymous `docker pull` succeeds.

## 2. Engineering trade-offs

**Base image.** `python:3.12.16-slim-trixie`, pinned by tag and digest. Debian slim uses glibc, so `psycopg[binary]` installs from wheels with no compiler; Alpine's musl needs wheel checks, and distroless has no shell for the CI smoke tests. Node 22 is used only in the build stage, and CI confirms the runtime has no node, npm or uv. CI rejects unpinned `FROM` lines and `latest`. The container runs as UID 10001 with a read-only root filesystem.

**Postgres on a PVC, not SQLite.** With SQLite, each replica would hold its own file and show different data. One Postgres StatefulSet on a 1 Gi ReadWriteOnce claim gives both pods one source of truth that survives pod deletion. The cost is a single database replica with no backups. Schema setup runs under an advisory lock so two pods can start at once.

**Secrets.** Real values never enter git: `k8s/secrets.env` and `k8s/ai.env` are gitignored, `make secrets` writes a random password, and kustomize `secretGenerator` builds the Secrets with a content hash, so a changed Secret rolls only the pods that use it. Secrets are only base64-encoded and this cluster has no encryption at rest; Sealed Secrets would need a controller and key management a local cluster does not justify.

**Scan gate and sizing.** Trivy fails on fixable CRITICAL findings (`--severity CRITICAL --ignore-unfixed`); HIGH findings are common in Debian images and would stall releases, so the full report is uploaded as an artifact instead. Requests total 300m CPU and 576Mi for a 4 GB host, limits are 384Mi per app pod and 512Mi for Postgres, and `maxUnavailable: 0` keeps an old pod until its replacement is ready.

## 3. Failure and recovery verification

**Failing test blocks a merge.** PR #4 renamed `/healthz`. The `test` job failed ([run 47698937651](https://github.com/Jojo174code/waypoint-devops/actions/runs/47698937651)) and GitHub refused the merge ("the base branch policy prohibits the merge"):

```
FAILED tests/test_ops.py::test_healthz_ok_even_when_store_is_broken - assert 404 == 200
================= 2 failed, 106 passed, 1 deselected in 2.94s ==================
```

**CRITICAL vulnerability blocks a merge.** PR #6 used `python:3.12.0-slim`. `test` passed, but `scan` failed at the Trivy gate ([run 47699596496](https://github.com/Jojo174code/waypoint-devops/actions/runs/47699596496)) and the merge was refused:

```
Total: 13 (CRITICAL: 13)
│ libexpat1 │ CVE-2024-45491 │ CRITICAL │ fixed │ 2.5.0-1 │ 2.5.0-1+deb12u1 │
##[error]Process completed with exit code 1.
```

**Self-healing with data intact.** `scripts/verify-recovery.sh` created a project, deleted the app pod serving it while polling `/healthz` through the Service, then deleted `postgres-0`:

```
deleted waypoint-5cdf448784-wjr8m; /healthz during replacement: 40 ok, 0 failed
pod "postgres-0" deleted from waypoint namespace
GET /api/projects/6290bcd1: 200
/ready=503 /healthz=200
== PASS (21:02:39Z)
```

All 40 polls succeeded, Postgres came back on the same claim with the project intact, and with Postgres scaled to zero `/ready` returned 503 while `/healthz` stayed 200.

<img src="docs/evidence/02-ci/06_blocked_trivy_job.png" alt="scan job failed at the Trivy gate" width="49%"> <img src="docs/evidence/03-k8s/09_self_healing_recovery_terminal.png" alt="verify-recovery.sh output with PASS" width="49%">

**Clean-room run.** The README was followed from a fresh clone on a new cluster. On a heavily loaded laptop, the Postgres rollout exceeded the 180 s timeout (now 300 s), and one recovery run lost 16 of 40 polls because the 5 s preStop drain was shorter than kube-proxy's endpoint update. With preStop at 10 s, three consecutive runs passed 40 of 40.

## 4. Limitations

One kind node runs both tiers, so node failure was not tested. The NetworkPolicy may not be enforced by kind's default CNI. Only the amd64 image is scanned. Jobs live in pod memory and are lost when a pod is deleted. Postgres has one replica and no backups, and the app is served over plain HTTP.

## 5. Appendix: all screenshots

Every screenshot captured for this project, captioned and grouped. The raw output for each `*_terminal.png` is in the `.txt` file of the same name.

### A. Project management (Waypoint)

**Figure A1.** Project overview page of the planning run.

<img src="docs/evidence/00-pm/01_waypoint_overview.png" alt="Project overview page of the planning run" width="640">

**Figure A2.** Gantt chart of the work breakdown, with critical path and milestones.

<img src="docs/evidence/00-pm/02_waypoint_gantt.png" alt="Gantt chart of the work breakdown, with critical path and milestones" width="640">

**Figure A3.** Risk register with rule-based and AI-identified risks, and heat map.

<img src="docs/evidence/00-pm/03_waypoint_risks.png" alt="Risk register with rule-based and AI-identified risks, and heat map" width="640">

**Figure A4.** Charter: purpose, objectives and success criteria set at planning time.

<img src="docs/evidence/00-pm/04_waypoint_plan_charter.png" alt="Charter: purpose, objectives and success criteria set at planning time" width="640">

**Figure A5.** Progress on 2026-12-08: 97.5% complete, SPI 3.90, forecast Dec 8 vs Dec 12 deadline.

<img src="docs/evidence/00-pm/05_waypoint_progress_overview.png" alt="Progress on 2026-12-08: 97.5% complete, SPI 3.90, forecast Dec 8 vs Dec 12 deadline" width="640">

**Figure A6.** Gantt re-forecast from actual progress.

<img src="docs/evidence/00-pm/06_waypoint_progress_gantt.png" alt="Gantt re-forecast from actual progress" width="640">

**Figure A7.** Risk register after closing risks with evidence; 3 remain open.

<img src="docs/evidence/00-pm/07_waypoint_risks_updated.png" alt="Risk register after closing risks with evidence; 3 remain open" width="640">

**Figure A8.** Weekly status report for 2026-12-08 (GREEN).

<img src="docs/evidence/00-pm/08_waypoint_status_report.png" alt="Weekly status report for 2026-12-08 (GREEN)" width="640">

**Figure A9.** Close-out: 4/4 tasks done, 100%, SPI 4.00, finished Dec 7.

<img src="docs/evidence/00-pm/09_waypoint_final_overview.png" alt="Close-out: 4/4 tasks done, 100%, SPI 4.00, finished Dec 7" width="640">

**Figure A10.** Final schedule: all tasks done, 0 critical tasks.

<img src="docs/evidence/00-pm/10_waypoint_final_gantt.png" alt="Final schedule: all tasks done, 0 critical tasks" width="640">

**Figure A11.** Final weekly status report (GREEN, 100%).

<img src="docs/evidence/00-pm/11_waypoint_final_status_report.png" alt="Final weekly status report (GREEN, 100%)" width="640">

### B. CI/CD pipeline

**Figure B1.** PR #1: lint and test workflow passes.

<img src="docs/evidence/02-ci/01_pr1_test_green.png" alt="PR #1: lint and test workflow passes" width="640">

**Figure B2.** PR #1: steps of the test job.

<img src="docs/evidence/02-ci/02_pr1_test_job_steps.png" alt="PR #1: steps of the test job" width="640">

**Figure B3.** PR #4: test job fails after /healthz is renamed.

<img src="docs/evidence/02-ci/03_blocked_failing_test_job.png" alt="PR #4: test job fails after /healthz is renamed" width="640">

**Figure B4.** PR #4: failing test log (2 failed, 106 passed).

<img src="docs/evidence/02-ci/03_blocked_failing_test_log_terminal.png" alt="PR #4: failing test log (2 failed, 106 passed)" width="640">

**Figure B5.** PR #4: branch protection refuses the merge while test is red.

<img src="docs/evidence/02-ci/04_merge_refused_terminal.png" alt="PR #4: branch protection refuses the merge while test is red" width="640">

**Figure B6.** Scan job passes: build, smoke test and Trivy gate.

<img src="docs/evidence/02-ci/05_scan_job_green.png" alt="Scan job passes: build, smoke test and Trivy gate" width="640">

**Figure B7.** PR #6: Trivy gate fails on python:3.12.0-slim.

<img src="docs/evidence/02-ci/06_blocked_trivy_job.png" alt="PR #6: Trivy gate fails on python:3.12.0-slim" width="640">

**Figure B8.** PR #6: Trivy log with 13 fixable CRITICAL findings.

<img src="docs/evidence/02-ci/06_blocked_trivy_log_terminal.png" alt="PR #6: Trivy log with 13 fixable CRITICAL findings" width="640">

**Figure B9.** PR #6: merge refused while scan is red.

<img src="docs/evidence/02-ci/07_trivy_merge_refused_terminal.png" alt="PR #6: merge refused while scan is red" width="640">

**Figure B10.** Anonymous docker pull from ghcr.io; manifest lists amd64 and arm64.

<img src="docs/evidence/02-ci/08_ghcr_anonymous_pull_terminal.png" alt="Anonymous docker pull from ghcr.io; manifest lists amd64 and arm64" width="640">

**Figure B11.** Push to main: test, scan and publish all pass.

<img src="docs/evidence/02-ci/09_main_run_test_scan_publish.png" alt="Push to main: test, scan and publish all pass" width="640">

**Figure B12.** GHCR package page shows public visibility.

<img src="docs/evidence/02-ci/10_ghcr_package_public.png" alt="GHCR package page shows public visibility" width="640">

### C. Kubernetes deployment

**Figure C1.** Tool versions: Docker 29.4.3, kind v0.33.0, kubectl v1.37.2.

<img src="docs/evidence/03-k8s/01_tool_versions_terminal.png" alt="Tool versions: Docker 29.4.3, kind v0.33.0, kubectl v1.37.2" width="640">

**Figure C2.** kind create cluster with kind-config.yaml.

<img src="docs/evidence/03-k8s/02_kind_create_terminal.png" alt="kind create cluster with kind-config.yaml" width="640">

**Figure C3.** Node Ready; standard is the default StorageClass.

<img src="docs/evidence/03-k8s/03_cluster_ready_terminal.png" alt="Node Ready; standard is the default StorageClass" width="640">

**Figure C4.** make secrets creates gitignored env files (mode 600).

<img src="docs/evidence/03-k8s/04_make_secrets_terminal.png" alt="make secrets creates gitignored env files (mode 600)" width="640">

**Figure C5.** kubectl apply -k k8s/ creates all resources; both rollouts finish.

<img src="docs/evidence/03-k8s/05_apply_terminal.png" alt="kubectl apply -k k8s/ creates all resources; both rollouts finish" width="640">

**Figure C6.** Two app pods and postgres-0 Running, PVC Bound, image 0.1.0.

<img src="docs/evidence/03-k8s/06_running_state_terminal.png" alt="Two app pods and postgres-0 Running, PVC Bound, image 0.1.0" width="640">

**Figure C7.** /healthz and /ready return 200; demo project listed; / serves HTML.

<img src="docs/evidence/03-k8s/07_endpoints_terminal.png" alt="/healthz and /ready return 200; demo project listed; / serves HTML" width="640">

**Figure C8.** No OpenRouter key: AI endpoint returns 503, app stays healthy.

<img src="docs/evidence/03-k8s/08_no_api_key_terminal.png" alt="No OpenRouter key: AI endpoint returns 503, app stays healthy" width="640">

**Figure C9.** Self-healing: pods deleted, 40/40 polls OK, data intact, PASS.

<img src="docs/evidence/03-k8s/09_self_healing_recovery_terminal.png" alt="Self-healing: pods deleted, 40/40 polls OK, data intact, PASS" width="640">

**Figure C10.** App in the browser: seeded demo project's schedule.

<img src="docs/evidence/03-k8s/11_app_demo_gantt.png" alt="App in the browser: seeded demo project's schedule" width="640">

### D. Clean-room run from a fresh clone (2026-12-07)

**Figure D1.** Fresh git clone of the public repository.

<img src="docs/evidence/04-clean-room/01_clone_terminal.png" alt="Fresh git clone of the public repository" width="640">

**Figure D2.** Tool versions.

<img src="docs/evidence/04-clean-room/02_versions_terminal.png" alt="Tool versions" width="640">

**Figure D3.** Cluster creation.

<img src="docs/evidence/04-clean-room/03_kind_create_terminal.png" alt="Cluster creation" width="640">

**Figure D4.** make secrets; git status stays clean.

<img src="docs/evidence/04-clean-room/04_make_secrets_terminal.png" alt="make secrets; git status stays clean" width="640">

**Figure D5.** kubectl apply -k k8s/ creates all 10 resources.

<img src="docs/evidence/04-clean-room/05_apply_terminal.png" alt="kubectl apply -k k8s/ creates all 10 resources" width="640">

**Figure D6.** First rollout times out at the former 180 s (finding).

<img src="docs/evidence/04-clean-room/06_rollout_terminal.png" alt="First rollout times out at the former 180 s (finding)" width="640">

**Figure D7.** Rollout retry with 300 s completes.

<img src="docs/evidence/04-clean-room/06b_rollout_retry_terminal.png" alt="Rollout retry with 300 s completes" width="640">

**Figure D8.** 2/2 app pods and postgres-0 Running, PVC Bound, image 0.1.1.

<img src="docs/evidence/04-clean-room/07_resources_terminal.png" alt="2/2 app pods and postgres-0 Running, PVC Bound, image 0.1.1" width="640">

**Figure D9.** /ready and /healthz return 200; demo seeded.

<img src="docs/evidence/04-clean-room/08_ready_terminal.png" alt="/ready and /healthz return 200; demo seeded" width="640">

**Figure D10.** App overview on localhost:8080.

<img src="docs/evidence/04-clean-room/09_app_overview.png" alt="App overview on localhost:8080" width="640">

**Figure D11.** App schedule page on localhost:8080.

<img src="docs/evidence/04-clean-room/10_app_schedule.png" alt="App schedule page on localhost:8080" width="640">

**Figure D12.** First recovery run FAILS: 16/40 polls refused under load (finding).

<img src="docs/evidence/04-clean-room/12_self_healing_recovery_terminal.png" alt="First recovery run FAILS: 16/40 polls refused under load (finding)" width="640">

**Figure D13.** Recovery rerun PASSES 40/40, data intact.

<img src="docs/evidence/04-clean-room/12b_self_healing_recovery_rerun_terminal.png" alt="Recovery rerun PASSES 40/40, data intact" width="640">

**Figure D14.** Recovery after the drain fix (preStop 10 s): PASS 40/40.

<img src="docs/evidence/04-clean-room/13_recovery_after_drain_fix_terminal.png" alt="Recovery after the drain fix (preStop 10 s): PASS 40/40" width="640">
