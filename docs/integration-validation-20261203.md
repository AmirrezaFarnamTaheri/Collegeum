# Collegeum integration validation — 3 December 2026

This record describes the local validation of the complete admissions, institute
source, employer-evidence and dashboard integration. It incorporates the bounded
admissions refresh work from PR #263 and the EURAXESS RSS contract from PR #264.
GitHub Actions remains the independent check of the published integration commit.

## Implemented scope

| Work package | Result and implementation record |
| --- | --- |
| Admissions requirements and exemptions | Typed, scoped, public official evidence for tests, conditions, stages, references, qualifications, funding and fees; [contract and reviewed inventory](admissions-intelligence.md). |
| Programme expansion and identity | 462 programme records, twelve additions, stable programme and application-route IDs, and all 450 legacy receipt aliases retained. |
| Joint programmes | Separate host and degree roles, countries, dependent forms, funding phases and fees; historical HKU–MPIDR application date remains closed. |
| Multiple dates and bounded refresh | Deadline roles and rounds, four-worker bounded refresh with host serialization, explicit catalogue/row/page limits, and removal of the silent 500-row ceiling. |
| Public and community evidence | Public official evidence is distinct from a reviewed, consented community feed. The production community feed is empty; private NHH correspondence is excluded. |
| Institute vacancies and GradAB | Exact vacancy identities, mandatory detail evidence, truthful access/empty/guidance states, and a separately scoped GradAB scholarship exception; [source review](source-review-20261203.md). |
| Four listing corrections | Reviewed employer facts for listings 366, 395, 219 and 527, preserving IDs, URL hashes, discovery provenance, receipts and lifecycle; [evidence and continuity](official-employer-evidence.md). |
| Automatic employer follow-up | Bounded existing-link follow-up, official-host and vacancy identity checks, redirect/robots controls, durable evidence, field-level authority precedence, and cross-cohort mutation protection. |
| EURAXESS integration | Official feeds retain exact vacancy URLs and numeric deduplication identity, a 20-item cap, a 15-day window, 12-hour per-source cooldown and honest cached outcomes; [RSS contract](EURAXESS_RSS_CONTRACT.md). |
| Dashboard | Twelve labelled admissions refinements, intake-specific funding, scoped exception resolution, joint routes, multiple dates, closed historical calls and separate official-employer proof. |

## Gate results

The final Python run completed in 131.74 seconds in this workspace. The test
environment was installed from the repository lockfile. No tests were removed
to obtain these results.

| Gate | Result |
| --- | --- |
| Complete Python test suite | **3,336 passed, 1,089 subtests passed, 8 skipped**. |
| Python coverage | **86%** of 16,220 measured statements. |
| Standard-library core suite | **547 tests passed**, including isolated no-third-party contracts. |
| Ruff, `src tests tools` | Passed. |
| Mypy, `src` | Passed for all **98 source files**. |
| Lockfile consistency, `uv lock --check` | Passed, 109 packages resolved. |
| Golden eligibility evaluation | 37 fixtures; precision **1.000**, recall **1.000**; 16 true positives and 21 true negatives. |
| Offline application smoke | Passed. |
| Admissions catalogue/provenance check | Passed with `python -S tools/update_phd_admissions.py --check`. |
| Official-call catalogue check | Passed with `python -S tools/update_official_calls.py --check`. |
| Community report validation | Passed; **0** approved public reports. |
| Reviewed vacancy reapplication | Passed; **0** changes on repeat application. |
| Telegram Worker tests | **115 passed**. |
| Ingestion watchdog tests | **30 passed**. |
| Watchdog deployment dry run | Passed; no deployment performed and recovery remains disabled. |
| Single-file distribution build and verification | Passed. |
| Wheel/source archive build and verification | Passed; no private state or credentials included. |
| Publication audit | **0 errors**, five documented historical/snapshot warnings. |
| Public-output audit | No invalid public listing IDs or RSS links. |

The eight skipped tests are the rendered dashboard layout cases requiring
Playwright. The browser package was unavailable, and the attempted Chromium
download returned HTTP 403. A separate full DOM runtime check executed the
actual page against the production JSON: all 462 programme and 215 listing
records loaded, all twelve refinement labels and unique element IDs were
checked, and HEC scope selection, funding intake isolation, the closed joint
programme and all four employer dossiers behaved correctly. This verifies DOM
behavior, not pixel layout or browser rendering.

Regression coverage includes the real production pipeline path for a different
cohort sharing a generic URL, evidence on new rows, accepted existing-vacancy
updates, journal/cache reconciliation in both orders, receipt continuity,
withdrawn claims, sentence/programme scope, future/private proof rejection,
negated funding, redirect/robots restrictions and user-agent consistency.

## Data reconciliation

| Dataset or check | Retained result |
| --- | --- |
| Listing journal | **540 records**; only the four reviewed records received fact corrections. |
| Public dashboard | **215 listings**, preserving existing public membership. |
| RSS | **100 items**. |
| Seen journal | **1,354 entries** retained. |
| Programme catalogue | **462 records**. |
| Scalar current verified admissions deadlines | **57**. |
| Structured admissions profiles | **89 claims across 25 profiles**, with **14 individually scoped deadline records**. |
| Profile-aware current dates | **62 programme/date observations across 60 programmes**; not 62 independent application routes. |
| Legacy admissions delivery aliases | All **450** original aliases preserved. |
| Community reports | **0**, with no private correspondence copied. |

The difference between 57 scalar deadlines and 62 dashboard date observations
is fully accounted for: HEC contributes two additional round/priority dates and
three Munich institute profiles each show the shared MGSE application-route
deadline. Those institute rows do not become independent verified open calls.
The other 405 scalar catalogue rows keep their unknown, stale, inconclusive or
access-limited state; complete implementation is not a claim that every
institution has published a current deadline.

The five publication warnings are historical published-after-deadline receipts
for IDs 1, 21 and 27; 32 old accepted decisions lacking back-references; and the
time difference between the manual dashboard export and the existing health
snapshot. Historical journal candidates 25, 333, 340, 341, 353 and 441 remain
outside the public dashboard and RSS. Receipt and closure history was not
rewritten to conceal these observations.

## Operational limits

Public official pages and permitted adverts were reviewed, but this workspace's
production HTTP client stopped at its public-DNS safety check before live source
ingestion. Fixture replay verifies parser contracts; it does not establish that
a deployed runner has fetched every new source. IAB, DIW's recruitment ATS, PIK,
MPI Study of Societies and MPI Tax vacancy documents retain explicit access
restrictions. Guidance-only WIFO and IFN pages are not advertised as healthy
empty vacancy feeds.

The stored health history still describes actual pipeline run `47097786894`,
whose outcome was partial: seven failed sources, six partial sources, 24 source
errors, ten expected empty sources and one skipped source. A manual employer
review or a passing test does not replace that run with invented healthy data.

Local validation and reviewed data application did not send Telegram, X or email
messages or replay an existing delivery. The integration does not require a Worker source change
or manual Worker deployment. Normal repository automation and delivery rules
continue to govern later production runs.
