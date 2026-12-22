# Documentation

`docs/` is for durable reference documentation only. Planning artifacts, reviews,
implementation plans, and historical working notes live under
[`../.planning/`](../.planning/README.md).

## Contents

### [api/](api/)
- Endpoint references and API-specific guides.
- Start with [api/README.md](api/README.md).

### [user-guide/](user-guide/)
- Operator and researcher workflows.
- Start with [user-guide/README.md](user-guide/README.md).

### [adr/](adr/)
- Architecture Decision Records for repo-level decisions.

### [deployment/](deployment/)
- Deployment and environment setup guides.

### [admin/](admin/)
- Admin-only operational procedures.

### [database/](database/)
- Stable database reference material.

### [migration/](migration/)
- Historical migration record kept as durable system documentation.

### [references/](references/)
- External data source references and supporting material.

### [curation-review-workflow.md](curation-review-workflow.md)
- How a record goes from draft to published, with an independent reviewer.

### [ontology-defect-report-2026-07-30.md](ontology-defect-report-2026-07-30.md)
- Evidence for the ontology corrections; migrations and tests refer to it.

### [COLOR_STYLE_GUIDE.md](COLOR_STYLE_GUIDE.md)
- Current UI color and styling reference for the frontend.

## Rules

1. Put stable, user-facing or operator-facing documentation in `docs/`.
2. Put specs, plans, reviews, issue writeups, and retrospectives in `.planning/`.
3. Update links here when adding or removing durable documentation.

## Quick Links

- [Project README](../README.md)
- [AGENTS.md](../AGENTS.md)
- [Planning Index](../.planning/README.md)
- API docs: http://localhost:8000/api/v2/docs
