# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.0] - 2026-12-22

Fixes from a full audit of the backend, frontend, MCP server and deployment files.

### Upgrade notes

- **Secrets:** outside `ENVIRONMENT=development` the API refuses to start with a `CHANGE_ME*` value, a `JWT_SECRET` under 32 characters or a placeholder `ADMIN_PASSWORD`.
- **Admin password:** a restart no longer overwrites the admin's password. To reset it, run `python scripts/create_admin_user.py --reset`.
- **Compose:** production needs Docker Compose 2.24.4 or newer and publishes no host ports. The web app expects the API on its own host: an `.env.docker` that sets `VITE_API_URL` to another host has to be changed and the frontend rebuilt, otherwise reloads keep signing users out.
- **MCP:** behind a proxy, set `HNF1B_MCP_TRUSTED_PROXIES` to the proxy network (the `make docker-npm*` targets do it), otherwise all users share one rate limit.
- **Database:** migrations `a1c0f3000001` to `a2c0d1e2f302`. One of them rewrites `phenopacket_revisions` and locks it for that time (about 17 s for 10,000 records).
- **Removed endpoints:** `/api/v2/clinical/*` and `/api/v2/hpo/*`. Nothing in the web app or MCP server used them.

### Changed numbers

- **Survival:** each person counts once, and only if CKD was assessed for them. Sample sizes, curves and p-values change in every comparison. The axis states that times are ages at report.
- **CKD chart:** counts people per stage with one denominator; it used to understate them.
- **Group comparisons:** count people, not annotations, so p-values are usually larger. The default denominator is people for whom the phenotype was reported.
- **Truncating vs non-truncating:** follows the predicted consequence. Pathogenic missense, UTR, synonymous and stop-loss variants no longer count as truncating; in-frame deletions of more than 10% of the protein do.
- **Feature, CKD-stage and disease counts:** each person counts once per term, and excluded diseases are left out.
- **CNV:** the label starts at 50 kb. Shorter ones are shown as deletion or duplication.
- **Conflicting classifications:** a variant reported with different classes shows the most severe one and a conflict marker.
- **Protein domains:** POU-S is residues 90-173. New consequences: Start Lost, Stop Lost, 5' UTR and 3' UTR.
- **Variant numbers:** `VarN` numbers are stored and permanent, and searching for one works.
- **Reference data:** GRCh38 coordinates of HNF1B, its exons and coding region (NM_000458.4), and protein NP_000449.1. New records get HGNC:11630; HGNC:5024 is HNF4A.

### Added

- Curators can discard the draft of a published record. Admins can restore a deleted record (`POST /phenopackets/{id}/restore`, API only).
- Phenopacket search combines text, filters and sorting, and returns totals.
- Backups are compressed `pg_dump` archives; restore loads into a new database and swaps it in. A smoke test covers the round trip.

### Changed

- Search matches curated text only: no JSON keys and no excluded features. Only `-word` excludes, so `IVS4 -2A>G` can be searched. Text search on 10,000 records takes about 0.07 s instead of 3.9 s.
- Forced syncs never delete stored data, not even when an upstream answer is empty or incomplete. Items that fail are reported as `completed_with_errors`.
- `/variants/annotate` and `/variants/recode` answer 503 or 429 when Ensembl is the problem; `spdi` is a list.
- A re-import keeps curator edits and refuses unknown vocabulary, with a list of every bad row.
- MCP: failed calls set `isError`; limits are 5 calls/s per client and 50/s overall; out-of-range arguments are refused.
- The production bundle is about 8 MB instead of 23 MB, without source maps.

### Fixed

- Concurrent edits, batch imports, deletions and review transitions could lose rows or edits, or leave a record stuck.
- Record ids that start or end with a space are refused. Malformed documents get a 400 instead of a 500.
- Bulk imports over 1 MB failed in nginx; the limit is now 20 MB.
- Drafts, papers cited only by drafts, usernames and internal details no longer reach anonymous visitors.
- Token refresh from two tabs, timeouts and server errors no longer sign users out.
- The "Sync" buttons on the admin dashboard always ran the forced, destructive sync.
- Forms lost input after a failed save or an accidental navigation.

### Security

- Rate limits use the real client address and accept forwarded headers from trusted proxies only.
- Account lockout no longer reveals a correct password or ends the owner's sessions. A password change ends all other sessions.
- Audit events, failed logins included, reach the log. Emails are masked; tokens and row contents of database errors are hidden, also in the logs of the production web server.
- Variant searches are logged; the client address is included for signed-in users only.
- Password reset, invite and verification tokens are returned by the API in `development` only, no longer in `staging`.
- Security headers on every response of the web server; frontend dependencies without known production vulnerabilities.

### Removed

- The Google Sheets importer that wrote records directly, unused endpoints, scripts and dependencies (`pandas`, `tqdm`, `vite-plugin-compression`).

## [0.5.0] - 2026-11-09

### Added

- Publication medical specialty curation (#11). Curators set a publication's `medical_specialty` on its page, with one-click suggestions that follow the rule used for the Vasileiou et al. publication sheet: the journal's specialty (NLM Catalog MeSH + title) plus the specialty of the first and last authors' departments. Each suggestion shows its evidence. On the 86 hand-labelled papers the top suggestion matches a curator label 88% of the time (precision 0.76, recall 0.82).
- `GET|PUT /api/v2/publications/{pmid}/specialty` (curator-only). GET keeps working when NCBI is down and returns empty suggestions with `suggestion_error`. The saved value is included in the public `/publications/{pmid}/metadata` response.
- `backend/scripts/suggest_medical_specialty.py` for batch suggestions from the publications sheet export, with `--evaluate` against existing labels.

### Changed

- Database: new `publication_metadata.medical_specialty` column (migration `f2a1c0d9e8b7`).

## [0.4.6] - 2026-11-09

### Security

- Clears the Dependabot alerts that remained after 0.4.5: joserfc 1.8.0 (mcp, via authlib), qs 6.16.1 and minimatch 11 (frontend overrides), and dnspython 2.9.2 for every backend interpreter.

### Changed

- Backend now requires Python >= 3.11 (Python 3.10 reached end of life in October 2026; Docker and CI already run 3.11). The `tomli` fallback is removed.

### Fixed

- PubMed abstract fetch passed a bare float as the aiohttp request timeout; it now passes `aiohttp.ClientTimeout(total=...)`.

## [0.4.5] - 2026-11-09

### Fixed

- Variant DNA-distance analysis: Mann-Whitney U p-values were wrong on both paths. The normal approximation applied the erf approximation to `x` instead of `x/sqrt(2)` (p-values far too small), and the exact test double-counted cumulative arrangements. Both now match R's `wilcox.test` (#603, thanks @bfs2021).

### Security

- authlib 1.7.2 -> 1.9.5 (mcp) and dnspython 2.8.0 -> 2.9.2 (backend, mcp), clearing all open Dependabot alerts, including one critical.

### Changed

- MCP server upgraded to fastmcp 4 / MCP SDK 2 (#597).
- Faster, local-first CI pipeline (#587, #588); unused requirements exports removed (#601).
- Dependency updates: tiptap 3.32.1, axios 1.21.0, sass 1.107.0, eslint-plugin-vue 10.12.0, pydantic-settings 2.16.2, ruff 0.17.3, mypy 2.4.1, pytest 9.2.0, pytest-asyncio 1.4.1, setup-uv 10.3.3 (#604-#609).

## [0.4.4] - 2026-10-27

### Added

- 3D structure viewer: pin several variants at once. Each row in Variants in Structure has an eye toggle, and "show all listed" pins everything the current search and filters list; pinned variants appear as coloured beads (labelled while ten or fewer residues are pinned), and the clicked variant keeps its focus and large label.

### Changed

- Variants in Structure rows and the selected-variant chip show short classifications (VUS, Likely Path.) instead of raw values such as `UNCERTAIN_SIGNIFICANCE`.

### Fixed

- 3D residue labels were drawn twice (PDB 2H8R contains two copies of the protein); they now appear once, slightly in front of the ribbon.

## [0.4.3] - 2026-10-27

### Added

- Variants in Structure (3D viewer): free-text search over protein, transcript, genomic and variant ids.

### Fixed

- 3D structure viewer in dark mode: the canvas, residue labels and distance text follow the theme instead of staying white, and the variant list is readable (it rendered white text on a light background). Residue labels use Inter instead of a generic sans-serif.

### Security

- Dependency updates clearing all 20 open Dependabot alerts (#584).

## [0.4.2] - 2026-10-27

### Added

- `GET /api/v2/reference/genes/{symbol}/structure` serves the HNF1B experimental structure (PDB 2H8R, mmCIF) and `.../structure/dna-distances` the per-residue distance to DNA computed from it. The 3D viewer and the DNA distance analysis now read both from the API (the structure file moved from the frontend to the backend), and the distances are available to MCP clients.
- Pre-commit/CI guard `no-domain-data-in-frontend` rejects data and structure files in the frontend, and a unit test pins Vuetify's cascade-layer order to the installed version.

### Changed

- First paint shows the app bar immediately (static app shell in `index.html`) instead of a blank page while the bundle loads; mobile first contentful paint 5.0 s → 2.7 s.
- Main pages' code is prefetched when the browser is idle, so first clicks no longer wait on downloads; a thin progress bar appears under the app bar for navigations slower than 150 ms.
- Curator-only History and Discussion tabs load on demand; the public phenopacket page drops from 237 KB to 11 KB gzipped.
- The icon font is subset at build time to the icons in use (403 KB → 14 KB); icon and text fonts are preloaded.
- Loading skeletons appear only after 300 ms, so fast responses go straight to content.
- Home: the landing page is part of the main bundle, and the headline numbers show as soon as they load instead of counting up for 1.5 s.
- The app mounts once the first route has resolved, so the app bar, page and footer appear together instead of the footer showing under the app bar and jumping down.
- Aggregations: DNA distance analysis fetches per-residue distances from the API instead of loading the 3D viewer and structure file in the browser; the Variant Comparison and Survival data load in the background; tabs switch without animation, hold their height while loading and no longer show spinners for fast responses.

### Fixed

- Production builds loaded Vuetify's stylesheets in an order that let its reset beat component styles (e.g. small buttons rendered at 16 px). The cascade-layer order is now pinned.
- Table skeletons rendered as stacked dark-grey blocks.
- Registry tables (phenopackets, variants, publications) use fixed column widths, so columns no longer jump sideways when rows load.
- Aggregations: the Stacked Bar tab jumped (CLS 0.33) and briefly showed "No data available" while loading; distance-category bars had white text below WCAG AA contrast.
- Charts in dark mode: titles, axis labels, legends, gridlines and tooltips used fixed black/white/grey and were unreadable; they now follow the theme. PNG export uses the chart's own background so dark-mode exports stay legible.
- Charts on phones: dense charts (survival, stacked bar, variant comparison) scroll sideways at a readable size instead of shrinking text to a few pixels; the distance box plot redraws to its container instead of being clipped; long stacked-bar labels no longer overlap the next row; median labels on survival curves no longer overlap; "p = < 0.0001" reads "p < 0.0001".

## [0.4.1] - 2026-10-26

### Added

- Light/dark theme toggle in the app bar again (it was removed as dead code in 0.3.1); new visitors follow their OS setting until they choose.
- Unit test that fails on Material Design Icon names missing from `@mdi/font`.

### Changed

- Fonts (Inter, JetBrains Mono) are self-hosted instead of loaded from Google Fonts: no render-blocking third-party request, no visitor IPs sent to Google, and compatible with the production CSP.
- Light-theme brand primary moves to Teal 700 (`#00796B`) and semantic info/success/warning to 700–800 shades so text and tonal components pass WCAG AA.
- Production bundle no longer preloads route-only code (3D structure viewer, curator editor) on every page; only the ~240 icon rules in use ship in the render-blocking stylesheet.

### Fixed

- Dark mode readability across all pages: hard-coded light colours (footer, card headers, labels, variant page hero/background, chips, legends) are now theme-aware. Zero WCAG AA contrast failures across 15 pages in both themes.
- Layout shift on load (registry tables, pagination, footer, detail-page heroes, breadcrumbs, scrollbar appearance) — CLS ≤ 0.008.
- Missing chip spacing (`gap-N` is not a Vuetify utility; now `ga-N`), headings falling back to an unloaded Roboto, and three icons that rendered blank.
- Accessibility: unnamed tooltips and icon buttons, label-in-name mismatches, invalid list semantics in search results, diff lines that relied on colour alone, and horizontal overflow at 320 px. Lighthouse accessibility 100 on desktop.

## [0.4.0] - 2026-10-19

### Added

- Keyboard-first (`Cmd+K` / `/`) HPO quick-add bar with present/absent/onset toggles and clone cohort/sibling proband templates (`#549`, `#551`).
- Visual clinical diff summary cards and RFC-6901 path-aware side-by-side revision comparison in `PhenopacketReview` (`#550`).
- URL-synced saved searches and shareable cohort filters across Phenopackets, Variants, and Aggregations (`#553`).
- RAG-assisted phenotype suggestion from stored publication passages and interactive bulk import dry-run/commit workbench (`#552`, `#554`).
- Schema-drift CI checks (`alembic check`), OpenAPI contract snapshot enforcement, and APScheduler materialized-view refresh (`#517`, `#526`, `#536`).

### Changed

- Consolidated phenopacket repository queries, domain-partitioned frontend API clients, and extracted gene visualization sub-components (`#521`, `#532`, `#537`, `#542`, `#546`, `#547`, `#548`).
- Unified monorepo version tracking across `backend`, `frontend`, and `mcp` at `0.4.0` (`#545`).

### Fixed

- Hardened authentication, rate limiting, security headers, privacy redaction, and token storage (`#522`, `#523`, `#524`, `#525`, `#538`, `#539`).
- Corrected GA4GH Phenopacket v2 schema validation, VRS CNV representations, optimistic locking, survival analysis SQL paths, and cursor pagination (`#518`, `#519`, `#520`, `#527`, `#528`, `#529`, `#530`, `#531`, `#533`, `#534`, `#535`, `#540`, `#541`, `#543`, `#544`).

## [0.3.1] - 2026-10-19

### Changed

- Repo cleanup and dead code removal.
- MCP client cache bounding and security hardening.
- Added release management automation, citation metadata, and security policy.
