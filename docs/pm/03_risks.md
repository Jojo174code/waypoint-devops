## Risk register

3 open risks · 0 high · 2 medium · 1 low

| Probability ↓ / Impact → | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| **5** | · | · | · | · | · |
| **4** | · | · | · | · | · |
| **3** | · | · | 1 (M) | · | · |
| **2** | · | · | 1 (L) | · | 1 (M) |
| **1** | · | · | · | · | · |

| Score | Risk | Category | Source | Owner | Mitigation |
|------:|------|----------|--------|-------|------------|
| 10 (medium) | **Secrets leak into git history or image layers** — A local .env file, a test OpenRouter key or a kubectl-generated Secret manifest is accidentally committed or copied into the image by a broad COPY instruction -> a credential is exposed in a public repository and ghcr.io image -> the OpenRouter key must be rotated and the public repo history is tainted. | security | AI | Josiah | Verify .dockerignore and .gitignore exclude .env, k8s secret files and SQLite databases before the first commit, run a secret scanner such as gitleaks in the pipeline or locally, and never write the key into kustomization.yaml. If a leak occurs, rotate the key immediately and rewrite history before submission. 2026-12-07: secrets only in gitignored k8s/*.env (mode 600); gitleaks clean on all commits; image contains no .env or db files. Ongoing control. |
| 9 (medium) | **PersistentVolumeClaim lost when kind cluster is recreated** — The kind default storage class uses node-local storage tied to the kind container -> deleting or recreating the cluster destroys the PostgreSQL data -> the grader's data-persistence check fails and the demo seed reruns unexpectedly. | technical | AI | Josiah | State explicitly in the README that the PVC survives pod deletion but not cluster deletion, and demonstrate persistence only by deleting the pod, not the cluster. Include a row count check before and after the pod deletion in the report evidence. Accepted 2026-12-07: data persists across pod deletion (verify-recovery.sh PASS); cluster deletion removes it, documented in README and REPORT. |
| 6 (low) | **Only Josiah can do 'kubernetes' work on the critical path** — 1 critical task(s) need kubernetes; Josiah is the only team member with it. | resources | rule: single_point_of_failure | Josiah | Start with a minimal working kind cluster and the PostgreSQL StatefulSet on 2026-12-08, then add the app Deployment, Services, probes and Secrets in that order, validating each with kubectl apply -k before moving on. If the self-healing and data-persistence demonstration is not reproducible by 2026-12-10, record the partial evidence honestly in the report rather than extending scope into the weekend buffer. |