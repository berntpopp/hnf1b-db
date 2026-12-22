# Planning Index

`.planning/` is the single home for internal planning material. `docs/` is for
durable reference documentation only.

## Layout

- `codebase/` — reserved for current-state architecture, structure, conventions, testing, and concerns when maintained as active planning context
- `specs/` — active design specs that still guide implementation
- `plans/` — active execution plans and implementation guides
- `roadmaps/` — active multi-phase strategy documents
- `reviews/` — active assessments and review documents
- `reports/` — findings of individual review lanes that a review in `reviews/` refers to
- `research/` — background research for a spec
- `evidence/` — screenshots that a report or review relies on; no raw tool output
- `tracking/` — active issue or milestone tracking material
- `archive/specs/` — completed or superseded specs
- `archive/plans/` — completed or superseded implementation plans
- `archive/roadmaps/` — retired roadmap material
- `archive/reviews/` — historical reviews, exit notes, and retrospectives
- `archive/codebase/` — archived codebase-analysis snapshots from the prior GSD planning era
- `archive/tracking/` — historical issue trackers, TODOs, and migration-era planning
- `archive/handoffs/` — completed or superseded continuation handoffs
- `archive/pr-bodies/` — historical PR body drafts retained for audit context

## Filing Rules

1. New specs go in `specs/`.
2. New implementation plans go in `plans/`.
3. Broad sequencing or decomposition work goes in `roadmaps/`.
4. Reviews that still drive work stay in `reviews/`; otherwise archive them.
5. If a document is finished, superseded, or mainly historical, move it to the
   matching `archive/` type directory aggressively.

## Current Active Set

- `reviews/2026-08-09-pr-422-cross-layer-review.md` — merge-blocking clinical data, backend, frontend, privacy, and dependency review
- `specs/2026-08-09-source-faithful-individual-curation-design.md` — one-individual/one-Phenopacket, multiple-report-observation target contract
- `roadmaps/2026-08-09-pr-422-remediation-roadmap.md` — parallel remediation sequencing and gates
- `plans/2026-08-09-source-observation-implementation-plan.md` — detailed TDD plan across importer, database, API, MCP, and frontend
- `plans/2026-08-09-dependency-security-consolidation-plan.md` — coherent Dependabot/action/alert integration plan
- `plans/2026-04-15-release-hardening-and-8plus-plan.md` — current source of truth for release-readiness sequencing and go/no-go criteria
- `reviews/2026-04-17-ui-ux-design-review.md` — current UI/UX assessment after PR #263; still contains actionable medium/low follow-ups

## Current Notes

- The April 10 roadmap and the April 12-17 implementation specs/plans were implemented or superseded and have been archived.
- The plans and specs formerly under `docs/superpowers/` shipped and are in `archive/plans/` and `archive/specs/`.
- The former `codebase/*.md` snapshots were archived as GSD-era planning material.
- The MCP server launch, 9/10 remediation, and 10/10 QA follow-up planning artifacts are complete as of PR #335 and have been archived.
