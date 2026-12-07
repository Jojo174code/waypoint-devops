# Weekly status report — Waypoint DevOps Deployment

**Status date:** 2026-12-08 · **Overall:** GREEN · **Deadline:** 2026-12-12

| Metric | This report | Previous |
|---|---|---|
| % complete | 100.0% | — |
| SPI | 4.00 | — |
| Forecast finish | 2026-12-07 | — |
| Slip vs baseline (working days) | -3 | — |
| Tasks done | 4/4 | — |
| Open risks (high) | 2 (0) | — |

## Summary

Waypoint DevOps Deployment is green: all 4 tasks are done (100.0% complete) against a planned 25.0% for this date, with SPI 4.00 and schedule variance +3.0 person-days. The forecast finish is 2026-12-07, ahead of the baseline finish of 2026-12-10 (slip -3 working days) and the 2026-12-12 deadline, with 0 working days forecast past the deadline. Budget is $0 with earned value $0, and no tasks are blocked or overdue. The main open issues are two medium-scored risks owned by Josiah: committed secrets and loss of the PostgreSQL PersistentVolumeClaim when the kind cluster is recreated. Josiah is maintaining the secret-handling controls and has documented the persistence limitation.

## Accomplishments

- 1.1 Baseline, Planning and Release completed by Josiah on 2026-12-07 (baseline 2026-12-07).
- 2.1 Backend Features and Tests completed by Josiah on 2026-12-07 (baseline 2026-12-08).
- 3.1 Image and Pipeline completed by Josiah on 2026-12-07 (baseline 2026-12-09).
- 4.1 Cluster Deployment and Documentation completed by Josiah on 2026-12-07 (baseline 2026-12-10).
- All six milestones are done, including Demo seed and AI key handling, Container image, CI/CD pipeline and gate evidence, and Kubernetes deployment and self-healing evidence.
- Secrets are kept only in gitignored k8s/*.env files (mode 600), gitleaks is clean on all commits, and the image contains no .env or database files.
- Data persistence across pod deletion was verified (verify-recovery.sh PASS); cluster deletion is documented in the README and REPORT.

| Completed | Task | Assignee | Finished | Baseline |
|---|---|---|---|---|
| 1.1 | Baseline, Planning and Release | Josiah | 2026-12-07 | 2026-12-07 |
| 2.1 | Backend Features and Tests | Josiah | 2026-12-07 | 2026-12-08 |
| 3.1 | Image and Pipeline | Josiah | 2026-12-07 | 2026-12-09 |
| 4.1 | Cluster Deployment and Documentation | Josiah | 2026-12-07 | 2026-12-10 |

## Issues and risks

- Secrets leak into git history or image layers (score 10, medium; owner Josiah): an accidentally committed or copied .env file, test OpenRouter key or kubectl-generated Secret manifest could expose a credential in the public repository and ghcr.io image, requiring key rotation and tainted repository history. Controls are in place and ongoing, including gitleaks scanning and verified .dockerignore and .gitignore rules.
- PersistentVolumeClaim lost when kind cluster is recreated (score 9, medium; owner Josiah): the kind default storage class is node-local, so deleting or recreating the cluster destroys PostgreSQL data, which would fail the grader's data-persistence check and cause the demo seed to rerun. Accepted on 2026-12-07; persistence is demonstrated only by pod deletion and the limitation is documented.

| Score | Risk | Owner | Mitigation |
|---:|---|---|---|
| 10 | Secrets leak into git history or image layers | Josiah | Verify .dockerignore and .gitignore exclude .env, k8s secret files and SQLite databases before the first commit, run a secret scanner such as gitleaks in the pipeline or locally, and never write the key into kustomization.yaml. If a leak occurs, rotate the key immediately and rewrite history before submission. 2026-12-07: secrets only in gitignored k8s/*.env (mode 600); gitleaks clean on all commits; image contains no .env or db files. Ongoing control. |
| 9 | PersistentVolumeClaim lost when kind cluster is recreated | Josiah | State explicitly in the README that the PVC survives pod deletion but not cluster deletion, and demonstrate persistence only by deleting the pod, not the cluster. Include a row count check before and after the pod deletion in the report evidence. Accepted 2026-12-07: data persists across pod deletion (verify-recovery.sh PASS); cluster deletion removes it, documented in README and REPORT. |

## Next week

- No tasks are scheduled for the next 5 working days; Josiah to keep the secret-handling controls active (.dockerignore, .gitignore, gitleaks) on any further commits or image builds.
- Josiah to keep the README and REPORT statements that the PVC survives pod deletion but not cluster deletion accurate for the final submission.
- Josiah to retain the before-and-after row count evidence for the pod-deletion persistence check in the report.

## Milestones

| Milestone | Target | Forecast | Status |
|---|---|---|---|
| Baseline and storage backend | 2026-12-07 | 2026-12-07 | done |
| Demo seed and AI key handling | 2026-12-08 | 2026-12-07 | done |
| Container image | 2026-12-08 | 2026-12-07 | done |
| CI/CD pipeline and gate evidence | 2026-12-09 | 2026-12-07 | done |
| Kubernetes deployment and self-healing evidence | 2026-12-10 | 2026-12-07 | done |
| Documentation and delivery | 2026-12-12 | 2026-12-07 | done |

---
_Figures and RAG status are computed from project data. Narrative written by anthropic/claude-haiku-5.5 from those figures and checked for unsupported numbers and dates._