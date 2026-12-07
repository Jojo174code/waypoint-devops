# Agent pipeline documents

This directory holds the requirements and architecture plan that the agent
pipeline produced before any DevOps code was written. The pipeline ran in
stages: requirements, architecture plan, tests first, implementation, parallel
code, security and simplicity reviews, fixes, and a re-review. Only the first
two stages' outputs are saved as files here. The test-first run is in
[docs/evidence/01-tests/red_tests_first.txt](../evidence/01-tests/red_tests_first.txt).
The review findings were applied in the pull requests. The security review found
a high-severity path traversal in the single-page-app catch-all route. That was
fixed in PR #3, with regression tests in `tests/test_ops.py`.

- [01_requirements.md](01_requirements.md): goal, rubric tags, 23 acceptance criteria, edge cases, non-goals and open questions.
- [02_plan.md](02_plan.md): repository findings, approach, file-level plan, the PR sequence, the test plan and the risks.
