# Waypoint

Waypoint is an AI project-management web app for small-to-medium software
projects. It produces a charter, WBS, CPM schedule and Gantt chart, tracks
progress, keeps a risk register and writes weekly status reports. LLM calls go
through OpenRouter. The backend is FastAPI and the frontend is React.

This repository packages Waypoint as a container image, publishes it through
GitHub Actions, and runs it on a local kind cluster with a Postgres StatefulSet.
The Python package and API titles still say `pm_agent` and PM-Agent.

Architecture at a glance:

```
browser -> localhost:8080 -> kind node port 30080 -> NodePort Service
        -> 2 app pods (FastAPI + React build) -> headless Service -> postgres-0 -> PVC
```

The full diagrams and trade-offs are in [REPORT.md](REPORT.md). The captured
run of every step is indexed in [docs/evidence/README.md](docs/evidence/README.md).

## Prerequisites

| Tool | Tested version | Notes |
| --- | --- | --- |
| Docker | Docker 29.4.3 (Docker Desktop) | Give Docker at least 4 GB of memory. |
| kind | v0.33.0 | Creates the cluster. Node image `kindest/node:v1.37.0`. |
| kubectl | client v1.37.2, server v1.37.0 | The current context must be `kind-devops-final` (set by `kind create cluster`). |
| make | any GNU make | Ships with macOS and most Linux distributions. |
| openssl | any | `make secrets` uses it to generate the database password. |
| curl | any | Used by the checks below. |
| python3 | 3.x | Used only by `scripts/verify-recovery.sh`. |

Tested on macOS (arm64). The image is also published for linux/amd64. Other
versions were not tested.

## Quick start (grader path)

These steps are the path captured in `docs/evidence/03-k8s/` on the tested
versions above. Run them in order from a shell with no existing `devops-final`
cluster.

1. Clone the repository.

   ```bash
   git clone https://github.com/Jojo174code/waypoint-devops.git
   cd waypoint-devops
   ```

2. Create the kind cluster. The config maps `127.0.0.1:8080` on the host to
   NodePort `30080` in the cluster.

   ```bash
   kind create cluster --name devops-final --config kind-config.yaml
   ```

3. Create the local secret files. Both files are gitignored. `make secrets`
   writes a random Postgres password to `k8s/secrets.env` and an empty
   `k8s/ai.env`. Existing files are kept.

   ```bash
   make secrets
   ```

   Without `make`, copy the templates and edit the password:

   ```bash
   cp k8s/secrets.env.example k8s/secrets.env
   cp k8s/ai.env.example k8s/ai.env
   # edit k8s/secrets.env and set POSTGRES_PASSWORD to a long random value
   ```

4. Apply the manifests. This creates the `waypoint` namespace, the ConfigMap,
   the generated Secrets, both Services, the Deployment, the StatefulSet and the
   NetworkPolicy. The app image is pulled from
   `ghcr.io/jojo174code/waypoint-devops:0.1.1`.

   ```bash
   kubectl apply -k k8s/
   ```

5. Wait for Postgres and then for the app. The first start downloads the
   storage provisioner, Postgres and app images, which took about 3 minutes on
   a busy laptop in the clean-room test; later starts take under a minute.

   ```bash
   kubectl -n waypoint rollout status statefulset/postgres --timeout=300s
   kubectl -n waypoint rollout status deployment/waypoint --timeout=300s
   ```

6. Check the resources. Expect `postgres-0` and two `waypoint-*` pods at
   `1/1 Running`, `data-postgres-0` at `Bound`, and the Services `waypoint`
   (ClusterIP), `waypoint-nodeport` (`80:30080`) and `postgres` (headless).

   ```bash
   kubectl -n waypoint get pods,svc,pvc
   ```

7. Check readiness. The expected response is `{"status":"ok"}`.

   ```bash
   curl localhost:8080/ready
   ```

8. Open the app at http://localhost:8080 in a browser. The first start seeds
   one demo project, `Campus Events App (simulated)`. Select it in the project
   selector to see the plan, schedule and status pages.

   If `localhost` does not connect, use http://127.0.0.1:8080. The kind config
   listens on the IPv4 loopback address only.

`make deploy` runs steps 3 to 5 in one command. `make verify` runs three
checks against `localhost:8080`: `/healthz`, `/ready` and `/api/projects`.

## Verify self-healing

```bash
make recover
```

This runs `scripts/verify-recovery.sh` against your current kubectl context. The
script:

1. Copies the seeded demo project.
2. Deletes the app pod that serves a polling client, while polling `/healthz`
   through the Service 40 times.
3. Deletes `postgres-0` and waits for it to return on the same PVC.
4. Confirms the copied project is still returned by the API.
5. Scales Postgres to 0 and checks that `/ready` returns 503 and `/healthz`
   returns 200 from inside an app pod. Then it scales Postgres back to 1.

The output is written to `docs/evidence/recovery.txt`, which is overwritten on
each run. The captured run is in
`docs/evidence/03-k8s/09_self_healing_recovery.txt`. The script took about 40
seconds in that run.

## Optional: enable AI features

Without an OpenRouter key, the AI endpoints return HTTP 503 and the rest of the
app works. To enable them:

1. Put the key in `k8s/ai.env`:

   ```
   OPENROUTER_API_KEY=<your key>
   ```

2. Apply and wait for the app pods:

   ```bash
   kubectl apply -k k8s/
   kubectl -n waypoint rollout status deployment/waypoint --timeout=300s
   ```

The key is stored in the `waypoint-ai` Secret. Its name carries a content hash,
so only the app pods roll. Postgres is not restarted. AI calls are billed to
your OpenRouter account.

To check the no-key behaviour before adding a key:

```bash
curl -sS -X POST -H 'Content-Type: application/json' -d '{}' \
  localhost:8080/api/projects/afca6e81/design
```

Expected: HTTP 503 with `no OpenRouter API key configured`. `afca6e81` is the
seeded demo project.

## Offline fallback (no registry access)

The manifests pull `ghcr.io/jojo174code/waypoint-devops:0.1.1`. If that pull
fails, build the image locally and load it into the kind node:

```bash
make load
kubectl -n waypoint rollout restart deployment/waypoint
```

`make load` runs `docker build` with the same tag and then `kind load
docker-image`. The build still pulls the pinned base images from Docker Hub and
ghcr.io, so this covers an unavailable published image. It does not build
without network access.

## Teardown

```bash
make down
```

This runs `kind delete cluster --name devops-final`. The database lives in a
volume inside the kind node container, so deleting the cluster deletes the
data. The local files `k8s/secrets.env` and `k8s/ai.env` are kept.

## Troubleshooting

- **`ImagePullBackOff`.** Run `kubectl -n waypoint describe pod <pod-name>` and
  read the Events section. Check that the tag exists with
  `docker manifest inspect ghcr.io/jojo174code/waypoint-devops:0.1.1`. If the
  registry is unreachable, use the offline fallback above.
- **`data-postgres-0` stays `Pending`.** The StorageClass uses
  `WaitForFirstConsumer`, so the claim stays Pending until `postgres-0` is
  scheduled. It should become `Bound` shortly after the pod starts. If it stays
  Pending, run `kubectl get storageclass`. The kind default is `standard (default)`.
- **Port 8080 is already in use.** Find the process with
  `lsof -nP -iTCP:8080 -sTCP:LISTEN`. Change `hostPort` in `kind-config.yaml`
  (for example to 8081) before creating the cluster. Then use that port for the
  checks, for example `URL=http://localhost:8081 make recover`. `make verify`
  hardcodes port 8080.
- **Pods `Pending` with insufficient memory.** `kubectl -n waypoint describe pod
  <pod-name>` shows `Insufficient memory`. Raise Docker Desktop memory to 4 GB
  or more. The manifests request 576Mi in total.
- **App pods show `0/1` right after deploy.** This is expected until `postgres-0`
  is ready, because the app readiness probe checks the database. The app is not
  restarted while it waits, because the liveness probe does not check the
  database.
- **`/ready` returns 503 while Postgres is running.** Check
  `kubectl -n waypoint logs postgres-0`. The Postgres password is fixed when the
  database is first initialised. If you changed `POSTGRES_PASSWORD` after the
  first deploy, the app and the database no longer match. Run `make down` and
  then `make up deploy` to start with an empty database. This removes the data.

## CI/CD pipeline

The workflow is `.github/workflows/ci.yml`. It runs on pull requests, on pushes
to `main`, and on `v*` tags.

- **test.** Runs `ruff check`, then `pytest` with a Postgres 18 service
  container. It also renders the Kubernetes manifests with `kubectl kustomize`.
- **scan.** Builds the amd64 image, runs a container smoke test (non-root user,
  read-only root filesystem, the health, readiness, API and frontend routes) and
  then runs the Trivy gate. The gate fails on fixable CRITICAL findings. A
  full-severity Trivy report is uploaded as the `trivy-report` artifact.
- **publish.** Runs only on pushes, after `test` and `scan` pass. It builds
  linux/amd64 and linux/arm64 and pushes to `ghcr.io/jojo174code/waypoint-devops`.
  Each push tags `sha-<short SHA>`. A `v0.1.0` tag also publishes `0.1.0` and
  `0.1`.

Branch protection on `main` requires the `test` and `scan` checks, applies to
administrators and blocks force pushes. The run history is on the
[Actions page](https://github.com/Jojo174code/waypoint-devops/actions).

## Configuration

Non-secret settings are in the `waypoint-config` ConfigMap (`k8s/configmap.yaml`):

| Key | Value | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://waypoint@postgres:5432/waypoint` | Selects the Postgres backend. The password is not in the URL. |
| `PM_DATA_DIR` | `/var/lib/waypoint` | Writable emptyDir for the LLM log and cache. |
| `PM_SEED_DEMO` | `"1"` | Seeds the demo project when the database is empty. |

Secrets are generated from gitignored files:

| File | Secret | Key | Used by |
| --- | --- | --- | --- |
| `k8s/secrets.env` | `waypoint-secrets` | `POSTGRES_PASSWORD` | `PGPASSWORD` in the app, `POSTGRES_PASSWORD` in Postgres |
| `k8s/ai.env` | `waypoint-ai` | `OPENROUTER_API_KEY` | Optional, AI features |

The committed templates are `k8s/secrets.env.example` and `k8s/ai.env.example`.

## Make targets

| Target | What it does |
| --- | --- |
| `make up` | Creates the kind cluster `devops-final` from `kind-config.yaml`, if it does not exist. |
| `make secrets` | Creates `k8s/secrets.env` and `k8s/ai.env`. Existing files are kept. |
| `make deploy` | Runs `secrets`, applies `k8s/`, and waits for Postgres and the app. |
| `make verify` | Calls `/healthz`, `/ready` and `/api/projects` on `localhost:8080`. |
| `make load` | Offline fallback: builds the image locally and loads it into kind. |
| `make recover` | Runs `scripts/verify-recovery.sh`. |
| `make lint` | Runs `ruff`, `hadolint`, `shellcheck` and `actionlint`, and checks that the `IMAGE` tag matches `newTag` in `k8s/kustomization.yaml`. These tools must be installed. |
| `make test` | Runs `uv run pytest -ra`. |
| `make down` | Deletes the kind cluster. |

## Local development

Local development runs without Docker or Kubernetes. The app uses SQLite in
`.pm-agent/` unless `DATABASE_URL` is set.

```bash
uv sync                    # Python 3.12 environment from uv.lock
cd web && npm ci && cd ..  # frontend dependencies (Node 20 or later)
cp .env.example .env       # add your OPENROUTER_API_KEY
uv run pm-agent ping       # smoke test against OpenRouter
uv run pytest              # offline tests on SQLite
uv run pytest -m live      # tests that call OpenRouter
```

The Postgres contract tests run only when `TEST_DATABASE_URL` points at a
reachable Postgres database. Without it they are skipped.

Run the web app:

```bash
uv run pm-agent ui         # builds the frontend on first run, then opens the browser
```

Frontend development with hot reload:

```bash
uv run uvicorn pm_agent.api:app --port 8000   # API
cd web && npm run dev                          # http://localhost:5173 (proxies /api)
```

The command-line interface covers the same workflow:

```bash
uv run pm-agent new examples/campus_events.json --out plan.md
uv run pm-agent list
uv run pm-agent schedule <id> --html gantt.html --out schedule.md
uv run pm-agent update <id> 3.2.1 --pct 60 --as-of 2027-02-01
uv run pm-agent risks <id> --as-of 2027-02-22 --out risks.md
uv run pm-agent report <id> --as-of 2027-02-22 --out status.md
uv run pm-agent copy <id> --name "Demo"
```

Status dates are start-of-day: "as of 2027-02-01" means work done through
January 31.

## Repository layout

```
Dockerfile                  multi-stage image: web build, uv dependencies, slim non-root runtime
.dockerignore               keeps .git, .venv, node_modules, .env*, tests, docs and k8s out of the build context
kind-config.yaml            kind cluster with 127.0.0.1:8080 mapped to NodePort 30080
Makefile                    up, secrets, deploy, verify, load, recover, lint, test, down
k8s/                        manifests for kubectl apply -k (kustomization.yaml, namespace, ConfigMap,
                            Secret generators, Deployment, Services, StatefulSet, NetworkPolicy)
scripts/verify-recovery.sh  self-healing check used by make recover
.github/workflows/ci.yml    test, scan and publish jobs
src/pm_agent/               Python package: domain model, scheduling, LLM client, Store (SQLite or Postgres), FastAPI app
web/                        React and TypeScript frontend (Vite, Tailwind)
tests/                      pytest suite
examples/                   seed project and example inputs
prompts/                    LLM prompt templates
evals/                      evaluation harness for the PM-Agent project (not part of the image)
docs/evidence/              captured terminal output and screenshots, indexed in docs/evidence/README.md
docs/pipeline/              requirements and plan for this DevOps project
docs/pm/                    project plan, schedule and risk register produced with Waypoint
REPORT.md                   DevOps technical report
docs/waypoint-class-report.md  report for the earlier course project
```
