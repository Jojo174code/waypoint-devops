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
