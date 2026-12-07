# Requirements: Waypoint DevOps final project

## Goal
Package Waypoint (FastAPI + React, SQLite or Postgres) as a hardened image, gate and publish it via GitHub Actions to ghcr.io, and run it on a local kind cluster with a Postgres StatefulSet, reproducibly from a fresh clone.

Rubric tags: [C1] multi-stage 5, [C2] non-root/minimal 5, [C3] tagging+.dockerignore 5, [P1] lint/test 5, [P2] gating 5, [P3] scan 5, [P4] publish 5, [K1] 2 replicas+Services+two tiers 10, [K2] ConfigMap/Secret 10, [K3] probes 5, [K4] resources 5, [K5] PVC 5, [R1] clone-to-cluster 10, [R2] layout+history 5, [T1] diagram 5, [T2] trade-offs 5, [T3] proof 5.

## Acceptance criteria
1. Dockerfile has a Node build stage and a Python 3.12-slim runtime stage; the runtime image has no node, npm or build cache, and `web/dist` is copied from stage 1. [C1]
2. All `FROM` tags are explicit and none is `latest` (grep check). [C1, C3]
3. `docker run --rm IMG id -u` is non-zero, and the container runs with `--read-only` plus a tmpfs/`PM_DATA_DIR` writable path. [C2]
4. `.dockerignore` excludes .git, .venv, node_modules, web/dist, .env, __pycache__, *.db, .pm-agent, docs/evidence. [C3]
5. Given `DATABASE_URL` is unset, `uv run pytest` still passes all 66 tests on SQLite. Given it is set, the same Store contract tests (save/get/list/delete/snapshots) pass on Postgres, and are skipped locally with no DB. [K1, P1]
6. `GET /healthz` returns 200 with no DB access. `GET /ready` returns 200 when the DB is reachable and 503 when it is not (tested by an unreachable URL). [K3]
7. Given an empty DB, first start seeds Campus Events once; a restart or a second replica starting concurrently creates no duplicate. [K1, K5]
8. Given no `OPENROUTER_API_KEY`, an AI endpoint returns a 4xx/5xx JSON error containing "no OpenRouter API key configured" and the process stays up. [R1]
9. LLM log and cache write under `PM_DATA_DIR` (/tmp or emptyDir); no write to the image root fs. [C2, R1]
10. Workflow triggers on `pull_request` and `push` to main; runs `ruff check` and `pytest` (Postgres service container); a failing test or lint error makes the job red. [P1]
11. Trivy scans the built image with `--exit-code 1 --severity CRITICAL`; the publish job `needs:` test and scan. [P2, P3]
12. Publish runs only on push to main, tags `sha-<gitsha>` and semver (for example `0.1.0` from a git tag or version file), pushes to `ghcr.io/jojo174code/waypoint-devops`. `docker pull` works unauthenticated. [P4, C3]
13. `kubectl apply -k k8s/` succeeds on a fresh kind cluster (`kind-config.yaml`, 30080 -> 8080). `curl localhost:8080/ready` returns 200. [K1, R1]
14. App Deployment has 2 replicas, a pinned image tag (not latest), a ClusterIP Service and a NodePort 30080 Service; Postgres is a StatefulSet with a headless/ClusterIP Service. [K1]
15. Non-secret settings come from a ConfigMap; DB password and optional OpenRouter key come from a Secret via `secretKeyRef`. [K2]
16. Secrets use kustomize `secretGenerator` over a gitignored `k8s/secrets.env`, copied from committed `secrets.env.example` (`make secrets`, or `cp` of both `secrets.env.example` and `ai.env.example`); the OpenRouter key lives in its own `waypoint-ai` Secret from gitignored `k8s/ai.env`. `git grep` finds no password or key in tracked files or history. An absent key leaves the app running. [K2]
17. App and Postgres have liveness and readiness probes (app: /healthz and /ready; Postgres: `pg_isready`). [K3]
18. Every container has requests and limits, with total requests of at most ~600Mi and ~500m CPU. [K4]
19. Postgres has a `volumeClaimTemplates` PVC that reaches Bound on kind's default StorageClass. [K5]
20. Given a created project, `kubectl delete pod` on an app pod and on the Postgres pod, then the pods return Ready and the project is still returned by the API. Deleting one app pod leaves the Service answering. [K5, T3]
21. README has the exact steps from clone to browser, and records kind v0.33.0 and kubectl versions. [R1]
22. REPORT.md is 2-3 pages and contains an architecture and pipeline diagram, trade-offs (base image, Postgres+PVC, secrets), and evidence under `docs/evidence/` of a blocked run (failing test or CRITICAL scan) and of pod self-healing with data intact. [T1, T2, T3]
23. Git history is a series of small conventional commits on main, with no secrets, no stray files and no "wip" or "fix fix" commits. [R2]

## Edge cases
- The app starts before Postgres is ready: it retries or reports not-ready, with no crash loop. /healthz stays 200.
- Two replicas seed or create schema at the same moment (use an advisory lock or an idempotent insert).
- Postgres down mid-run: /ready returns 503 and /healthz returns 200.
- DATABASE_URL with special characters in the password (URL-encode or build it from parts).
- The Secret key is empty or absent versus set; re-running `kubectl apply -k k8s` changes the Secret hash and rolls the app pods automatically.
- A read-only root fs with a non-root UID needs a writable /tmp or emptyDir.
- Trivy DB download is rate-limited in CI; the scan must fail on CRITICAL only (not HIGH).
- GHCR package defaults to private on first push; it must be made public once.
- Old `REPORT.md` is the course report for the earlier project and must be replaced.
- Datetimes and the JSON doc round-trip identically on Postgres (TEXT or JSONB).

## Non-goals
Ingress controller, Helm, Argo CD, HPA, TLS, migrations framework, multi-node, monitoring stack, Postgres replication or backups, new app features, frontend changes, auth, CD deploy to a cluster from Actions.

## Open questions
- Semver source. Default: a `v0.1.0` git tag triggers a semver tag, and every main push also gets `sha-<short>`.
- Postgres driver. Default: `psycopg[binary]` v3 (affects image size and a Trivy surface only).
