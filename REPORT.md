# Waypoint DevOps: Technical Report

Waypoint is an AI project-management web app (FastAPI, React, OpenRouter for LLM calls). This report covers how it is packaged, gated in CI, deployed to kind and checked for recovery. Run steps are in [README.md](README.md). Every captured output is indexed in [docs/evidence/README.md](docs/evidence/README.md). All screenshots are reproduced in the [appendix](#appendix-screenshot-evidence).

Versions used: Docker 29.4.3, kind v0.33.0, kubectl client v1.37.2, Kubernetes v1.37.0, macOS on arm64.

## 1. System architecture

```mermaid
flowchart LR
  B[Browser]
  subgraph kind[kind node container]
    NP[NodePort Service waypoint-nodeport<br/>port 30080, ClientIP affinity]
    subgraph ns[namespace waypoint]
      CS[ClusterIP Service waypoint<br/>port 80]
      A1[App pod 1<br/>FastAPI and React build, port 8080]
      A2[App pod 2<br/>FastAPI and React build, port 8080]
      HS[Headless Service postgres]
      PG[StatefulSet postgres-0<br/>Postgres 18.6]
      PVC[(PVC data-postgres-0<br/>1Gi)]
      CM[ConfigMap waypoint-config]
      SE[Secret waypoint-secrets]
      AI[Secret waypoint-ai]
      NPOL{{NetworkPolicy}}
    end
  end
  B -->|localhost:8080| NP
  NP --> A1
  NP --> A2
  CS --> A1
  CS --> A2
  A1 --> HS
  A2 --> HS
  HS --> PG
  PG --> PVC
  NPOL -.->|allows 5432 from app pods| PG
  CM -.->|envFrom| A1
  CM -.->|envFrom| A2
  SE -.->|PGPASSWORD| A1
  SE -.->|PGPASSWORD| A2
  AI -.->|OPENROUTER_API_KEY, optional| A1
```

The browser reaches the app at `localhost:8080`. kind maps that port to NodePort 30080, and the NodePort Service `waypoint-nodeport` sends requests to the two app pods. Each pod serves the JSON API and the built React frontend on port 8080. Both Services use ClientIP affinity, because background jobs and assistant sessions live in each pod's memory.

The app reaches Postgres through the headless Service `postgres`, which resolves to the StatefulSet pod `postgres-0`. Its data is on the claim `data-postgres-0` (1 Gi). A NetworkPolicy admits TCP 5432 only from pods labelled `app=waypoint`.

Non-secret settings come from the ConfigMap through `envFrom`. The database password (`PGPASSWORD`) and the optional OpenRouter key come from Secrets. Kustomize appends a content hash to each generated Secret name, so a changed Secret rolls only the pods that use it.

Liveness (`/healthz`) makes no database call. Readiness (`/ready`) pings the database. A database outage therefore marks app pods not ready instead of restarting them.

## 2. CI/CD pipeline

```mermaid
flowchart LR
  PR[Pull request] --> T[test: ruff, pytest, Postgres 18]
  PR --> S[scan: build amd64, smoke test, Trivy gate]
  PU[Push to main or v* tag] --> T
  PU --> S
  T --> M{Merge allowed?}
  S --> M
  M -->|a check failed| X[Refused by branch protection]
  T --> P[publish, push events only]
  S --> P
  P --> R[ghcr.io image: sha-SHORT, plus X.Y.Z and X.Y on a vX.Y.Z tag]
  R --> K[kind pulls 0.1.1]
```

`test` and `scan` run on every pull request and on every push to `main` or a `v*` tag. `publish` needs both and runs only on pushes. Branch protection on `main` requires both checks, applies to administrators and blocks force pushes.

`publish` builds linux/amd64 and linux/arm64 and pushes to `ghcr.io/jojo174code/waypoint-devops`. Each push to `main` adds `sha-<short SHA>`. The `v0.1.0` tag added `0.1.0` and `0.1`; `v0.1.1` (the scheduler fix from PR #9) added `0.1.1`, which the manifests deploy. The package is public, and an unauthenticated `docker pull` of a `sha-` tag succeeds (`docs/evidence/02-ci/08_ghcr_anonymous_pull.txt`).

<img src="docs/evidence/02-ci/09_main_run_test_scan_publish.png" alt="push to main: test, scan and publish pass" width="520">

## 3. Engineering trade-offs

**Base images.** The runtime uses `python:3.12.16-slim-trixie`, pinned by tag and digest. Debian slim uses glibc, so `psycopg[binary]` installs from prebuilt wheels with no compiler. Alpine is smaller but uses musl, which needs compatibility checks for Python wheels. Distroless has no shell, and the CI checks run shell commands in the image. Node 22 is used only in the first build stage, and the scan job confirms that the runtime has no node, npm or uv. The published image is 398 MB. CI rejects any unpinned `FROM` and any `latest` tag.

**Multi-stage build.** The Python stage runs `uv sync --locked --no-dev`. The runtime copies only the virtual environment, `src/`, `prompts/`, the seed file and `web/dist`. The container runs as UID 10001 with a read-only root filesystem and writable emptyDir volumes at `/tmp` and `/var/lib/waypoint`.

**Multi-arch.** One tag serves Apple Silicon and x86 hosts. The scan job builds only amd64, so the arm64 image has no scan of its own.

**Postgres on a PVC, not SQLite.** SQLite is the local default. In Kubernetes, each replica would hold its own database file and show different projects, and sharing one file between pods is not something SQLite is built for. One Postgres StatefulSet on a 1 Gi ReadWriteOnce claim gives both pods one source of truth and keeps data across pod deletion. The trade-off is one database replica with no replication or backups. Schema setup runs under `pg_advisory_xact_lock`, and the seed uses `ON CONFLICT DO NOTHING`. A two-thread test covers concurrent setup and seeding.

**Secrets.** Real values never enter git. `k8s/secrets.env` and `k8s/ai.env` are gitignored, and the committed templates hold placeholders. `make secrets` writes a random password, and kustomize `secretGenerator` turns the files into Secrets. The ConfigMap's database URL has no password, and `PGPASSWORD` avoids URL-encoding special characters. Kubernetes stores Secret values base64-encoded, and this cluster does not enable encryption at rest. Sealed Secrets or External Secrets would need a controller and key management that a single local cluster does not have. The OpenRouter key has its own Secret, so setting it does not restart Postgres.

**Vulnerability gate.** Trivy runs with `--exit-code 1 --severity CRITICAL --ignore-unfixed`. HIGH findings are common in Debian base images and would stall releases, and a finding with no upstream fix cannot be cleared by rebuilding. The full-severity report is uploaded as the `trivy-report` artifact on every run, so the ungated findings stay visible.

**Probes.** Liveness only checks that the process answers. If it checked the database, a Postgres outage would restart every app pod for no benefit. Postgres uses `pg_isready` for both probes. Its liveness probe allows 15 s of startup and six failures, so a slow first initialisation is not killed.

**Sizing for a 4 GB host.** Requests total 300m CPU and 576Mi memory (100m and 160Mi per app pod, 100m and 256Mi for Postgres). Limits are 384Mi per app pod and 512Mi for Postgres. `maxUnavailable: 0` means an old pod stops only after its replacement is ready.

**Session affinity.** ClientIP affinity keeps a client's requests on the pod that holds its job. It does not survive pod deletion (section 5).

## 4. Failure and recovery verification

### 4.1 Pipeline blocked by a failing test

PR #4 renamed `/healthz` to `/health`. The `test` job failed in [run 47698937651](https://github.com/Jojo174code/waypoint-devops/actions/runs/47698937651), with this log:

```
FAILED tests/test_ops.py::test_healthz_ok_even_when_store_is_broken - assert 404 == 200
FAILED tests/test_ops.py::test_missing_key_returns_503_and_app_stays_healthy - AssertionError: assert 404 == 200
================= 2 failed, 106 passed, 1 deselected in 2.94s ==================
```

GitHub marked the PR `mergeStateStatus: BLOCKED` and refused the merge ("the base branch policy prohibits the merge", `docs/evidence/02-ci/04_merge_refused.txt`). The PR was closed unmerged.

<img src="docs/evidence/02-ci/03_blocked_failing_test_job.png" alt="test job failed in run 47698937651" width="520">

### 4.2 Pipeline blocked by a CRITICAL vulnerability

PR #6 used the older base `python:3.12.0-slim`. The `test` job passed. The `scan` job failed at the Trivy gate in [run 47699596496](https://github.com/Jojo174code/waypoint-devops/actions/runs/47699596496):

```
Total: 13 (CRITICAL: 13)
│ libexpat1 │ CVE-2024-45491 │ CRITICAL │ fixed │ 2.5.0-1 │ 2.5.0-1+deb12u1 │ ...
##[error]Process completed with exit code 1.
```

The merge was refused with `scan fail` and `test pass` (`docs/evidence/02-ci/07_trivy_merge_refused.txt`), and the PR was closed unmerged. PR #5 merged with `python:3.12.16-slim-trixie`, and `main` passes the same checks ([run 47700020915](https://github.com/Jojo174code/waypoint-devops/actions/runs/47700020915)).

<img src="docs/evidence/02-ci/06_blocked_trivy_job.png" alt="scan job failed at the Trivy gate" width="520">

### 4.3 Self-healing with data intact

`scripts/verify-recovery.sh` ran against the cluster (`docs/evidence/03-k8s/09_self_healing_recovery.txt`). Key lines:

```
created project 6290bcd1 (recovery-check-20261206210158)
pod "waypoint-5cdf448784-wjr8m" deleted from waypoint namespace
deleted waypoint-5cdf448784-wjr8m; /healthz during replacement: 40 ok, 0 failed
pod "postgres-0" deleted from waypoint namespace
GET /api/projects/6290bcd1: 200
/ready=503 /healthz=200
GET /api/projects/6290bcd1: 200
== PASS (21:02:39Z)
```

The script copied the seeded project, then deleted the app pod serving its polling client. All 40 `/healthz` requests through the Service were answered. Postgres was then deleted and recreated on the same claim (`pvc-20eb486a…`), and the copy was still returned. The final listing shows the replacement app pod at `0/1`. Its readiness probe had not passed yet after Postgres restarted, and the script does not wait for it.

<img src="docs/evidence/03-k8s/09_self_healing_recovery_terminal.png" alt="verify-recovery.sh output with PASS" width="520">

### 4.4 Readiness during a database outage

The script then scaled Postgres to zero replicas. From inside an app pod, `/ready` returned 503 and `/healthz` returned 200. The check runs inside the pod because the Service has no ready endpoints while the database is down.

### 4.5 Clone to cluster

After `kubectl apply -k k8s/` and the rollouts, the captured state (abridged) was:

```
pod/postgres-0                          1/1   Running
pod/waypoint-5cdf448784-f52rz           1/1   Running
persistentvolumeclaim/data-postgres-0   Bound
deployment.apps/waypoint                2/2
```

`/healthz` and `/ready` returned HTTP 200 on `localhost:8080`. With no OpenRouter key, the AI endpoint returned HTTP 503 with "no OpenRouter API key configured", and `/healthz` stayed at 200 (`docs/evidence/03-k8s/08_no_api_key.txt`).

<img src="docs/evidence/03-k8s/06_running_state_terminal.png" alt="two app pods and postgres-0 Running, PVC Bound" width="520">

### 4.6 Clean-room check

The README path was repeated from a fresh clone of the public repository on a new cluster with image `0.1.1` (`docs/evidence/04-clean-room/`). It surfaced two weaknesses on a heavily loaded laptop. First, the Postgres rollout exceeded the 180 s timeout because the new node had to pull the storage provisioner and the Postgres image (1 min 19 s); the README and Makefile now wait 300 s. Second, the first recovery run failed with 16 of 40 polls refused while the serving pod was replaced, during a load spike: the 5 s preStop drain was shorter than kube-proxy took to remove the endpoint. A rerun passed 40 of 40, and with preStop raised to 10 s and the grace period to 30 s, three consecutive runs passed 40 of 40.

<img src="docs/evidence/04-clean-room/13_recovery_after_drain_fix_terminal.png" alt="clean-room recovery after the drain fix: PASS" width="520">

## 5. Limitations and next steps

- **Single node.** One kind node runs both tiers. Node failure was not tested.
- **Drain timing.** Zero-downtime pod replacement depends on the preStop drain outlasting kube-proxy's endpoint update; 10 s held in testing, but a heavily overloaded host could still exceed it.
- **NetworkPolicy not tested.** The policy is applied, but kind's default CNI may not enforce it, and no captured run shows a blocked connection. Next: run on Calico or Cilium and capture a denied connection.
- **Scan coverage.** Only amd64 is scanned, and only fixable CRITICAL findings block a release. Next: scan the arm64 image too.
- **In-memory state.** Jobs and chat sessions live in pod memory, so deleting a pod loses its jobs. The recovery run checked `/healthz` and stored data, not a running job. Next: keep job state in Postgres.
- **Single database.** Postgres has one replica and no backups. While `postgres-0` is down, `/ready` returns 503. Next: scheduled `pg_dump` backups.
- **Recovery script.** `verify-recovery.sh` exits without waiting for the replacement app pod to become Ready.
- **Password and data.** `POSTGRES_PASSWORD` is fixed at first initialisation. The data lives in the kind node container, so `make down` removes it.
- **No TLS.** The app is served over plain HTTP on `127.0.0.1:8080` only.

## Appendix: Screenshot evidence

Every screenshot from `docs/evidence/` is reproduced below. The raw terminal output for each `*_terminal.png` is in the `.txt` file of the same name.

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

