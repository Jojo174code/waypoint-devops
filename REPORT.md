# Waypoint DevOps: Technical Report

Waypoint is an AI project-management web app (FastAPI, React, OpenRouter). This report covers how it is packaged, gated in CI, deployed to kind and checked for recovery. Run steps are in [README.md](README.md). All 47 screenshots are in the [screenshot gallery](docs/evidence/SCREENSHOTS.md), and every captured log is indexed in [docs/evidence/README.md](docs/evidence/README.md). Versions: Docker 29.4.3, kind v0.33.0, kubectl v1.37.2, Kubernetes v1.37.0, macOS arm64.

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
