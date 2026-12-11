---
name: code-review
description: Structured code review checklist for correctness, security, and maintainability.
triggers:
  - review
  - code review
  - audit
  - diff
---

# Code Review Workflow

1. Inspect the changed files using `read_file` or `search_text` before commenting.
2. Check correctness first: edge cases, error handling, resource cleanup, and type safety (Python 3.9 compatible).
3. Check security: path traversal, command injection, auth/RBAC enforcement, and secret exposure.
4. Report findings ordered by severity (Critical -> Warning -> Note) with exact file paths and line references.
