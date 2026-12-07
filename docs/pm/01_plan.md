# Waypoint DevOps Deployment

**Budget:** $0 · **Timeline:** 2026-12-07 → 2026-12-12 · **Team:** Josiah

## Project Charter

**Purpose.** Make the existing Waypoint AI project-management web app (FastAPI, React and Vite, OpenRouter LLM calls, 66 passing pytest tests) production-ready as the DevOps final project, covering a PostgreSQL storage backend, health and readiness probes, a seeded demo project, a multi-stage non-root container image, a CI/CD pipeline with security gating, and Kubernetes manifests deployed to a local kind cluster, all documented for a grader to reproduce from a clean clone.

### Objectives
- Storage: the app selects PostgreSQL 16 when DATABASE_URL is set and SQLite otherwise, and all 66 existing pytest tests pass against both backends by 2026-12-09.
- Health: /healthz returns HTTP 200 while the process is alive, and /ready returns HTTP 200 when the database answers a test query and HTTP 503 when the database is stopped, verified by a scripted stop and start of the PostgreSQL container.
- Demo and AI behaviour: on first start the app seeds one demo project with at least 5 tasks so it is usable with no OpenRouter key, and every AI endpoint returns HTTP 503 with the message 'OPENROUTER_API_KEY is not set' when the key is missing.
- Container: a multi-stage Dockerfile (Node 20 frontend build, Python 3.12 slim runtime) with base images pinned to full version tags, running as UID 10001 with a .dockerignore, and a final image under 250 MB.
- Pipeline: a GitHub Actions workflow runs ruff and pytest on every pull request and push to main, fails the build on any CRITICAL Trivy finding, and publishes the image to ghcr.io tagged with the 7-character Git SHA and the semantic version (v1.0.0).
- Kubernetes: kubectl apply -k k8s/ on a kind cluster creates a 2-replica app Deployment, ClusterIP and NodePort Services, a ConfigMap, Secrets for the database password and OpenRouter key with no plaintext committed, liveness and readiness probes, memory limits summing to at most 2 GiB, and a PostgreSQL StatefulSet on a 1 GiB PersistentVolumeClaim.

### Success criteria
- pytest reports 66 or more passing tests and 0 failures on both SQLite and PostgreSQL in the CI run on the final main commit.
- ruff check exits 0 on the final main commit.
- A deliberately failing test pushed on a branch makes the PR check fail and blocks the merge button, with the screenshot and run log saved in docs/evidence.
- A HIGH-free but CRITICAL-injected image (test base image or a known-vulnerable package) makes the Trivy step exit non-zero, with the failed run captured in docs/evidence.
- After a successful merge to main, ghcr.io shows the image with tags matching the 7-character commit SHA and v1.0.0.
- kubectl get pods shows 2 of 2 app pods and 1 of 1 PostgreSQL pod in Ready state within 3 minutes of kubectl apply -k k8s/.
- Deleting one app pod results in a replacement reaching Ready within 60 seconds, and the demo project and its task count are identical before and after the deletion.
- Sum of memory limits across all Kubernetes workloads is at most 2 GiB, which fits the 4 GB Docker host with kind node overhead.
- A grader following only the README on a fresh clone reaches a 200 response from the NodePort URL with no undocumented steps, verified by one dry run on 2026-12-11.
- The technical report is 2 to 3 pages, includes one architecture diagram and one pipeline diagram, and every README step has a screenshot in docs/screenshots.

### Stakeholders
- Josiah, DevOps engineer (solo developer and delivery owner, 40 h/week, skills in Python, FastAPI, PostgreSQL, Docker, Kubernetes, GitHub Actions, React and technical writing)
- Course instructor, DevOps final project sponsor and primary grader (accepts deliverables and assesses against the acceptance criteria)
- Waypoint application maintainer, product owner of the original app code (reviews that behaviour and the 66 existing tests are preserved)
- Peer reviewers and classmates who may clone the public repository and follow the README (verify reproducibility)

### Milestones
- 2026-12-07 — **Baseline and storage backend**: Public repository created, 66 existing tests confirmed passing on SQLite, DATABASE_URL PostgreSQL backend implemented, and /healthz and /ready endpoints added with a database check.
- 2026-12-08 — **Demo seed and AI key handling**: Demo project seeded on first start, AI endpoints return the clear missing-key message, and tests pass against PostgreSQL in a local container.
- 2026-12-08 — **Container image**: Multi-stage Dockerfile and .dockerignore complete, image builds locally under 250 MB, runs as UID 10001, and Trivy scan run locally to record baseline findings.
- 2026-12-09 — **CI/CD pipeline and gate evidence**: GitHub Actions workflow runs ruff, pytest, Trivy with CRITICAL gate, and ghcr.io publish with SHA and semver tags; failing-test and failing-scan evidence captured.
- 2026-12-10 — **Kubernetes deployment and self-healing evidence**: k8s/ manifests applied with kubectl apply -k to kind, probes and Secrets verified, PostgreSQL StatefulSet data persisted, and pod deletion test with data check recorded.
- 2026-12-12 — **Documentation and delivery**: README clean-clone dry run completed, screenshots and 2-3 page technical report finalised, v1.0.0 release tagged, and repository submitted to the instructor on or before the deadline.

### Budget
Total budget $0. Labor: $0 (solo coursework, unpaid). Infrastructure: $0 (local kind cluster on the existing 4 GB Docker host, GitHub free tier for a public repository and Actions, ghcr.io free for public packages). Tools: $0 (Docker, kind, kubectl, ruff, pytest, Trivy, and Vite are all open source). OpenRouter API: $0 (no live key is used in tests or the grader path; AI features are verified only for the missing-key path). Contingency: $0 (no cash reserve; schedule risk is handled by the 2026-12-11 buffer day and the milestone ordering).

### Assumptions
- Josiah is available 40 hours per week for all 5 working days (2026-12-07 to 2026-12-11) and the delivery deadline is Saturday 2026-12-12.
- The existing Waypoint repository is owned by Josiah, its 66 pytest tests pass on the starting commit, and the React frontend builds with npm run build.
- The grader has Docker Desktop or Docker Engine with at least 4 GB of memory allocated to the Docker VM, plus kind, kubectl and git installed.
- GitHub Actions free minutes and ghcr.io storage are sufficient for a public repository with roughly 20 pipeline runs.
- Grader reproduction does not require an OpenRouter key; the demo seed and missing-key messaging make the app usable without one.
- Trivy vulnerability databases can be downloaded by the GitHub-hosted runner during the pipeline run.
- PostgreSQL 16 is used for both local compose and the Kubernetes StatefulSet, and the same image tag is used everywhere.

### Constraints
- Budget is fixed at $0, so only free or open-source tools and free hosting are permitted, and no paid cloud cluster is used.
- Timeline is 5 working days, 2026-12-07 to 2026-12-11, with a hard submission deadline of 2026-12-12.
- Solo delivery by one engineer, so no parallel workstreams and no independent code review beyond self-review through PR checks.
- Local kind cluster on a 4 GB Docker host limits all Kubernetes memory limits to a combined 2 GiB and rules out additional add-ons such as a metrics server or ingress controller stack.
- No plaintext secrets may be committed to the repository, so database and OpenRouter credentials are supplied via Kubernetes Secrets created from local environment variables.
- The repository must be public so the grader can clone it, which means no private credentials or proprietary data may appear in history.
- Application behaviour from the original Waypoint codebase must be preserved, so the 66 existing tests are the regression baseline and must not be weakened or deleted.

## Scope Statement

### In scope
- PostgreSQL storage backend selected by DATABASE_URL with SQLite retained for local use, including SQLAlchemy engine configuration and table creation on startup.
- GET /healthz liveness endpoint and GET /ready readiness endpoint that runs a database query and returns 503 when the database is unreachable.
- First-start seeding of one demo project with sample tasks, idempotent so restarts do not duplicate data.
- AI endpoints return HTTP 503 with a clear missing-key message when OPENROUTER_API_KEY is unset, while the rest of the app works.
- Multi-stage Dockerfile with a Node 20 stage that builds the Vite frontend and a python:3.12-slim runtime stage, pinned base tags, non-root user UID 10001, and a HEALTHCHECK-compatible port.
- .dockerignore excluding .git, node_modules, .env files, caches and local SQLite databases.
- GitHub Actions workflow triggered on pull_request and push to main with jobs for ruff lint, pytest, Docker build, Trivy scan with exit code 1 on CRITICAL, and publish to ghcr.io.
- Image tagging with the 7-character Git SHA and semantic version v1.0.0 from a git tag.
- Kubernetes manifests in k8s/ with a kustomization.yaml: app Deployment with 2 replicas, ClusterIP Service, NodePort Service, ConfigMap for non-secret settings, and Secret references for database password and OpenRouter key.
- Liveness and readiness probes on the app Deployment, and resource requests and limits sized for the 4 GB host.
- PostgreSQL StatefulSet with a headless Service and a 1 GiB PersistentVolumeClaim on the kind default storage class.
- Scripts or documented commands to create Kubernetes Secrets from local environment variables without committing values.
- Public GitHub repository with README covering clone-to-running-cluster steps, and a 2-3 page technical report with architecture diagram, pipeline diagram, trade-offs, and evidence of a blocked failing test or scan and a self-healing pod with intact data.
- Screenshots for each documented step stored in docs/screenshots and referenced from the README.

### Out of scope
- Deployment to a managed or public cloud such as EKS, GKE, AKS or a VPS; the cluster runs only on local kind.
- Ingress controller, cert-manager, or TLS certificates for HTTPS access; the grader uses plain HTTP on the NodePort.
- Helm chart packaging; the deliverable uses Kustomize only.
- Highly available or replicated PostgreSQL, managed database services, automated backups and point-in-time recovery.
- Database migration of existing SQLite production data into PostgreSQL.
- Monitoring and alerting stacks such as Prometheus, Grafana, Loki or distributed tracing.
- Horizontal pod autoscaling, cluster autoscaling, or load and performance testing beyond a simple smoke check.
- GitOps tooling such as Argo CD or Flux, and continuous delivery to any environment other than the local kind cluster.
- External secret managers such as Vault, AWS Secrets Manager or Sealed Secrets; Kubernetes Secrets are created locally.
- User authentication, roles, multi-tenant isolation, or password reset features added to Waypoint.
- Changes to the React UI beyond what is needed to display the demo project and missing-key message.
- Live OpenRouter LLM usage, prompt tuning, or any paid API spend; AI features are verified only in the no-key path.
- Multi-architecture images (arm64 and amd64) and signed image provenance or SBOM publication.
- Windows-native support for the kind cluster; grader instructions target Linux and macOS Docker hosts.
- Penetration testing or a full security audit beyond the Trivy image scan.

### Deliverables
- Public GitHub repository containing all application, Docker, CI and Kubernetes code, with a tagged v1.0.0 release.
- Dockerfile and .dockerignore at repository root.
- GitHub Actions workflow file under .github/workflows that implements lint, test, scan and publish jobs.
- k8s/ directory with kustomization.yaml, Deployment, Services, ConfigMap, Secret template with placeholders, and PostgreSQL StatefulSet with PVC.
- Published container image on ghcr.io tagged with the commit SHA and v1.0.0.
- README.md with clone-to-running-cluster instructions and links to screenshots.
- docs/screenshots directory with a screenshot for every documented step.
- docs/evidence directory with logs or screenshots of a blocked failing test, a blocked Trivy CRITICAL finding, and a deleted-pod self-healing run with unchanged data.
- Technical report (2-3 pages, PDF or Markdown) with architecture diagram, pipeline diagram, engineering trade-offs, and test evidence.

### Acceptance criteria
- The instructor clones the public repository at the v1.0.0 tag and can see the Dockerfile, .dockerignore, workflow file, and k8s/ directory without any plaintext secret values present (verified by searching the repository for the test API key pattern and password value and finding none).
- The instructor runs the README steps on a machine with Docker, kind, and kubectl, and reaches the app at the NodePort URL, which returns HTTP 200 for /healthz and /ready and shows the seeded demo project in the browser, within 30 minutes.
- The instructor opens a GitHub Actions run for the v1.0.0 merge and confirms that ruff, pytest with 66 or more passing tests, Trivy, and publish steps all show green, and that the ghcr.io package lists tags for the commit SHA and v1.0.0.
- The instructor reviews docs/evidence and confirms that a PR with a failing test shows a red required check that blocks merge, and that a Trivy run with an injected CRITICAL finding exits non-zero before publish.
- The instructor runs kubectl get pods and confirms 2 app pods and 1 PostgreSQL pod in Ready state, then deletes one app pod and confirms a replacement reaches Ready within 60 seconds and the demo project task count is unchanged.
- The instructor opens the AI feature endpoint with no OPENROUTER_API_KEY set and receives HTTP 503 with the message OPENROUTER_API_KEY is not set, and the rest of the app remains usable.
- The instructor reads the technical report and confirms it is 2 to 3 pages, contains an architecture diagram and a pipeline diagram, and is accepted with a pass mark or equivalent sign-off by 2026-12-12.

## Work Breakdown Structure

4 work packages · 4 person-days expected · 5 available (80% load)

- **1 Project Management**
  - **1.1** Baseline, Planning and Release — 1.0 d [technical-writing]
- **2 Application Backend**
  - **2.1** Backend Features and Tests — 1.0 d [python, after 1.1]
- **3 Container and CI/CD**
  - **3.1** Image and Pipeline — 1.0 d [docker, after 2.1]
- **4 Kubernetes and Documentation**
  - **4.1** Cluster Deployment and Documentation — 1.0 d [kubernetes, after 3.1]

## Schedule (critical path method)

**Start:** 2026-12-07 · **Finish:** 2026-12-10 · **Duration:** 4 working days · **Deadline:** 2026-12-12

Fits within the deadline (before resource leveling).

**Critical tasks — zero float (4), in dependency order:** 1.1, 2.1, 3.1, 4.1

| ID | Task | Effort (d) | Assignee | Start | Finish | Float | Depends on |
|----|------|-----------:|----------|-------|--------|------:|------------|
| **1.1** | Baseline, Planning and Release | 1 | Josiah | 2026-12-07 | 2026-12-07 | 0 |  |
| **2.1** | Backend Features and Tests | 1 | Josiah | 2026-12-08 | 2026-12-08 | 0 | 1.1 |
| **3.1** | Image and Pipeline | 1 | Josiah | 2026-12-09 | 2026-12-09 | 0 | 2.1 |
| **4.1** | Cluster Deployment and Documentation | 1 | Josiah | 2026-12-10 | 2026-12-10 | 0 | 3.1 |

### Gantt chart

```mermaid
gantt
    title Waypoint DevOps Deployment
    dateFormat YYYY-MM-DD
    axisFormat %b %d
    excludes weekends
    section 1 Project Management
    1.1 Baseline, Planning and Release (Josiah) :crit, t1_1, 2026-12-07, 2026-12-08
    section 2 Application Backend
    2.1 Backend Features and Tests (Josiah) :crit, t2_1, 2026-12-08, 2026-12-09
    section 3 Container and CI/CD
    3.1 Image and Pipeline (Josiah) :crit, t3_1, 2026-12-09, 2026-12-10
    section 4 Kubernetes and Documentation
    4.1 Cluster Deployment and Documentation (Josiah) :crit, t4_1, 2026-12-10, 2026-12-11
    section Milestones
    Baseline and storage backend :milestone, m0, 2026-12-07, 0d
    Demo seed and AI key handling :milestone, m1, 2026-12-08, 0d
    Container image :milestone, m2, 2026-12-08, 0d
    CI/CD pipeline and gate evidence :milestone, m3, 2026-12-09, 0d
    Kubernetes deployment and self-healing evidence :milestone, m4, 2026-12-10, 0d
    Documentation and delivery :milestone, m5, 2026-12-12, 0d
```

## Resource allocation

Load = remaining effort ÷ capacity from 2026-12-07 to the deadline (2026-12-12).

| Member | Role | FTE | Open/total tasks | Remaining effort (pd) | Capacity to deadline (pd) | Load |
|--------|------|----:|-----------------:|----------------------:|--------------------------:|-----:|
| Josiah | DevOps engineer (solo) | 1.00 | 4/4 | 4.0 | 5.0 | 80% |

### Weekly utilization

| Week of | Josiah |
|---------|----:|
| 2026-12-07 | 80% |
