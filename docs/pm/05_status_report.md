# Weekly status report — Waypoint DevOps Deployment

**Status date:** 2026-12-08 · **Overall:** GREEN · **Deadline:** 2026-12-12

| Metric | This report | Previous |
|---|---|---|
| % complete | 97.5% | — |
| SPI | 3.90 | — |
| Forecast finish | 2026-12-08 | — |
| Slip vs baseline (working days) | -2 | — |
| Tasks done | 3/4 | — |
| Open risks (high) | 3 (0) | — |

## Summary

Waypoint DevOps Deployment is green: 97.5% complete against a planned 25.0% for this date, with an SPI of 3.90 and a schedule variance of +2.9 person-days. The forecast finish is 2026-12-08, against a baseline finish of 2026-12-10 and a deadline of 2026-12-12, with 0 working days forecast past the deadline. The biggest issue is that Josiah is the only team member able to do 'kubernetes' work on the critical path, which is being handled by sequencing the cluster build and validating each step, with the self-healing and data-persistence evidence due by 2026-12-10. Budget is $0 with earned value $0, and no tasks are blocked or overdue.

## Accomplishments

- Task 1.1 Baseline, Planning and Release was finished by Josiah on 2026-12-07, matching its baseline date.
- Task 2.1 Backend Features and Tests was finished by Josiah on 2026-12-07, one working day ahead of its baseline of 2026-12-08.
- Task 3.1 Image and Pipeline was finished by Josiah on 2026-12-07, ahead of its baseline of 2026-12-09.
- Milestones Baseline and storage backend, Demo seed and AI key handling, Container image, and CI/CD pipeline and gate evidence are all done, with forecasts of 2026-12-07.
- Task 4.1 Cluster Deployment and Documentation is 90% done and has started, with a forecast finish of 2026-12-08.
- Secrets are kept only in gitignored k8s/*.env files with mode 600, gitleaks is clean on all commits, and the image contains no .env or database files.
- Data persistence across pod deletion was verified (verify-recovery.sh PASS), and the cluster-deletion limitation is documented in the README and REPORT.

| Completed | Task | Assignee | Finished | Baseline |
|---|---|---|---|---|
| 1.1 | Baseline, Planning and Release | Josiah | 2026-12-07 | 2026-12-07 |
| 2.1 | Backend Features and Tests | Josiah | 2026-12-07 | 2026-12-08 |
| 3.1 | Image and Pipeline | Josiah | 2026-12-07 | 2026-12-09 |

## Issues and risks

- Only Josiah can do 'kubernetes' work on the critical path (score 6, low). Impact: any absence or delay on Josiah's side directly threatens the Kubernetes deployment milestone, target 2026-12-10, and the Documentation and delivery milestone, target 2026-12-12.
- PersistentVolumeClaim is lost when the kind cluster is recreated (score 9, medium). Impact: deleting the cluster destroys PostgreSQL data, which would fail the grader's data-persistence check and force an unplanned rerun of the demo seed. The risk is accepted and mitigated by demonstrating persistence through pod deletion only.
- Secrets could leak into git history or image layers (score 10, medium, the highest-scored open risk). Impact: an exposed OpenRouter key would require immediate rotation and rewriting the public repository history before submission. Controls are in place and ongoing.
- Task 4.1 is still in progress at 90% and remains open until its forecast finish of 2026-12-08. Impact: any slip beyond 2026-12-08 reduces the buffer before the Kubernetes milestone target of 2026-12-10.
- New risks since the previous report: Only Josiah can do 'kubernetes' work on the critical path, PersistentVolumeClaim lost when kind cluster is recreated, and Secrets leak into git history or image layers. No risks were closed since the previous report.

| Score | Risk | Owner | Mitigation |
|---:|---|---|---|
| 10 | Secrets leak into git history or image layers | Josiah | Verify .dockerignore and .gitignore exclude .env, k8s secret files and SQLite databases before the first commit, run a secret scanner such as gitleaks in the pipeline or locally, and never write the key into kustomization.yaml. If a leak occurs, rotate the key immediately and rewrite history before submission. 2026-12-07: secrets only in gitignored k8s/*.env (mode 600); gitleaks clean on all commits; image contains no .env or db files. Ongoing control. |
| 9 | PersistentVolumeClaim lost when kind cluster is recreated | Josiah | State explicitly in the README that the PVC survives pod deletion but not cluster deletion, and demonstrate persistence only by deleting the pod, not the cluster. Include a row count check before and after the pod deletion in the report evidence. Accepted 2026-12-07: data persists across pod deletion (verify-recovery.sh PASS); cluster deletion removes it, documented in README and REPORT. |
| 6 | Only Josiah can do 'kubernetes' work on the critical path | Josiah | Start with a minimal working kind cluster and the PostgreSQL StatefulSet on 2026-12-08, then add the app Deployment, Services, probes and Secrets in that order, validating each with kubectl apply -k before moving on. If the self-healing and data-persistence demonstration is not reproducible by 2026-12-10, record the partial evidence honestly in the report rather than extending scope into the weekend buffer. |

## Next week

- Josiah completes Task 4.1 Cluster Deployment and Documentation, scheduled 2026-12-07 to 2026-12-08, with a forecast finish of 2026-12-08.
- Josiah starts a minimal working kind cluster and the PostgreSQL StatefulSet on 2026-12-08, then adds the app Deployment, Services, probes and Secrets in that order, validating each with kubectl apply -k before moving on.
- Josiah records a row count check before and after pod deletion in the report evidence to demonstrate data persistence, without deleting the cluster.
- Josiah records the self-healing and data-persistence evidence for the Kubernetes deployment milestone, target 2026-12-10; if it is not reproducible by then, the partial evidence is recorded honestly rather than extending scope into the weekend buffer.
- Josiah confirms that .dockerignore and .gitignore continue to exclude .env, k8s secret files and SQLite databases, and that gitleaks stays clean, as an ongoing control for the secrets risk.

| Task | Assignee | Start | Finish |
|---|---|---|---|
| 4.1 Cluster Deployment and Documentation | Josiah | 2026-12-07 | 2026-12-08 |

## Milestones

| Milestone | Target | Forecast | Status |
|---|---|---|---|
| Baseline and storage backend | 2026-12-07 | 2026-12-07 | done |
| Demo seed and AI key handling | 2026-12-08 | 2026-12-07 | done |
| Container image | 2026-12-08 | 2026-12-07 | done |
| CI/CD pipeline and gate evidence | 2026-12-09 | 2026-12-07 | done |
| Kubernetes deployment and self-healing evidence | 2026-12-10 | 2026-12-08 | on track |
| Documentation and delivery | 2026-12-12 | 2026-12-08 | on track |

---
_Figures and RAG status are computed from project data. Narrative written by anthropic/claude-haiku-5.5 from those figures and checked for unsupported numbers and dates._