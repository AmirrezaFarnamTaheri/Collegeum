# Collegeum release checks

The December 31 review covered the publication pipeline, admissions, delivery, operations, dashboard and distribution. The implementation starts at d7610e34 in [PR 274](https://github.com/AmirrezaFarnamTaheri/Collegeum/pull/274). The snapshot below uses ingestion run 52997893831. No provider, deployment or direct message is required to reproduce the offline checks.

## Follow-up verification

The [merged baseline](https://github.com/AmirrezaFarnamTaheri/Collegeum/commit/2d76c7bfb5b8335dc972fd222b1ed069676a79a8) passed [CI](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53025610505), [Pages](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53025610344) and the [hosted dashboard check](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53025687774). Chrome at 390 and 1280 pixels showed 463 programmes and 49 verified deadlines. The [observer inventory](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53025610506) found a deployed scheduled handler with a missing GitHub credential binding and disabled recovery. Recovery remains unverified.

[PR 275](https://github.com/AmirrezaFarnamTaheri/Collegeum/pull/275) merged at eb8eb6dd. The [Pages build](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53034881423), [browser verification](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53034946976) and [CI](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/53034881397) passed. Private delivery and Worker changes still require operator verification.

To reproduce the Pages check, copy the dashboard and data to the staging directory and run `python -m tools.stage_dashboard build/pages` once after generating the calendar. The local bundle passed both widths. Its status response was about 15 KB compared with 1.08 MB for the retained operations history. The calendar contained 33 all-day and five timed events. Counts can change on each refresh.

Run `python -m tools.recheck_admissions_claims` for the manual evidence queue. The read-only check compared 51 claims across 22 URLs. Seven claim rows had a verified page deadline, 35 lacked an explicit date and nine were unavailable under the robots checks. None yielded an exact claim, scope and source match. These results do not invalidate or renew the historical evidence.

## Operations and issue triage

- **Admissions (A05).** The route selector distinguishes 14 known routes and 449 unknowns in the December snapshot. Run `python -S -m tools.recheck_admissions_claims --queue` for the offline field queue. Scheduled refreshes upload the queue as a seven-day artifact. Recheck expired claims first and review upcoming expirations within three days. A page refresh alone cannot renew a claim.
- **Schedule (#52).** For eight days ending 2026-12-31 16:30 UTC, the Actions history contained scheduled creations in 24 of 48 four-hour slots. All 24 completed successfully, 20 were created more than 30 minutes after the slot began. The slot match is heuristic. Missing creations do not establish the reason for a gap.
- **Sources (#32, #80, #150).** [Run 52997893831](https://github.com/AmirrezaFarnamTaheri/Collegeum/actions/runs/52997893831) encountered access challenges at jobs_ac_uk, mit_blueprint and bde_spain, HTTP 403 at piie and connection failure at gothenburg_jobs. Keep blocked results unverified. Obtain approval before activating EconJobMarket public ads.
- **Coverage (#56, #183).** Check the existing feeds and verify individual scholarship documents before expanding. Do not equate an index response with a confirmed call.
- **Private delivery (#144, #155).** Keep these issues open through the backup, consenting-account and receipt checks below.
- **Maintenance (M11, M14, M23, M24, M26).** The dashboard uses the package author address. Four historical one-off probes are retained in `archive/workflows`. Active probes with registry or test consumers remain available. The [GNU AGPL v3 text](https://www.gnu.org/licenses/agpl-3.0.txt) matches the declared AGPL-3.0-or-later project license. The example model matches the runtime default. Account availability is unverified. The setup-uv pin incorporates the version proposed by #273.

## Release sequence

1. Check both Python versions, browser tests, Worker dry builds, distribution and publication audit on the PR head. Compare new publication warnings with the reviewed history. Late state IDs 1, 21 and 27 and 32 exact unlinked decision hashes are grandfathered. Never replay a historical record from a missing ID alone.
2. Before enabling new subscriber preferences, deploy the compatible Worker through the existing operator workflow and verify that the private backup and authoritative subscriber counts agree. Exercise opt-in, unsubscribe, deletion, quiet hours, pause, a blocked account and explicit resume with a consenting test account. Inspect a changed or withdrawn deadline between reservation and submission.
3. If persistence fails after a send, stop further delivery and retain the runner checkpoint. Reconcile remote IDs and each unresolved intent against the destination. Compare the public delivery journal artifact with the current main checkout. Restore only confirmed facts and keep ambiguous sends held. The artifact contains only journals already destined for public Git. It cannot recover private subscriber state or cover termination before upload.
4. Stage Pages with the workflow checks. Confirm the deployed JSON and RSS match the staging output. Subscribe to deadlines.ics and verify corrections, withdrawals and refresh behavior in a real client. The feed covers verified application dates and timed cutoffs with an explicit supported zone. A changed record alone does not establish an official extension.
5. Confirm scheduled ingestion, source recovery and the independent heartbeat on subsequent runs. Do not mark an unavailable source healthy or close an advert solely because of age.

## Implementation and outstanding evidence

| Review IDs | State | Implementation and next check |
| --- | --- | --- |
| P01–P04, P06–P11 | Implemented offline | CLI and direct-run dry mode, isolated SQLite, eligibility reload, URL identity, cache replacement, recovery ordering, policy fingerprints and Unicode journal boundaries. Exercise provider cooldowns on a controlled run. |
| P05, P12 | Partial | Bounded Git retries and public receipt checkpoint. Strict audit rejects new history violations. A local competing-writer drill and a simulated receipt passed. Live failure recovery, restricted backup configuration and legacy adjudication remain open. |
| A01–A03, A07–A08, A11–A12, M01–M03, N01 | Implemented offline | Removed seven unsupported claims, including three fee-waiver misclassifications. Corrected four pay periods and three upper bounds. Removed 83 self links. Normalized six sets of institution variants. Check refreshed data and Reading fee support after deployment. |
| A04–A06, R07 | Partial | HEC Paris has historical manual evidence in this checkout. Preserve its observation date. Refresh expired claims from permitted primary sources. The stored audit confirmed 48 of 463 dates. A missing date can be correct. |
| A09–A10, M04–M06, M19 | Partial | Detail view records the last readable advert. Undated and pending queues distinguish missing evidence from closure. Future deferrals record blocked access or a first 404. Verify 14 pending LinkedIn records against permitted employer pages and compare requisitions before resolving possible mirrors. |
| T01–T09 | Implemented offline | Live profile counting, durable block and resume, current activation checkout, reviewed mirrors, search replay, deletion, forget fencing, X settings and retry rotation. Production migration, credential rotation and remote acknowledgement behavior remain unverified. |
| O01–O03, O06, O09 | Implemented offline | Increased bounded raw heartbeat input, staged reconciliation and checks, historical source separation and collector extras. Pages passed. The observer remains blocked as described above. |
| O04–O05, O07–O08, M07–M09 | Partial | Thirty partial runs, 13 gaps over eight hours, 11 failed and seven partial checks at the snapshot. Fifteen sources had at least three consecutive degraded checks. Review transport, policy, empty results and parser failures separately. Verify real recovery, IEB documents, life-sciences detail results and funding diversity before expansion. |
| U01–U11, M12 | Implemented offline | Sector, field search, focus, collapsed panels, slash input, rendering, labels, rolling dates, reset, fetch errors and mobile layout. Recheck keyboard and screen-reader behavior after hosting. |
| Q01–Q10, Q13 | Implemented offline | Fixed browser and admissions inputs, valid pagination fixture, clock, stdin, UTF-8 and platform checks, release inventory and missing-registry error. Wheel users need the matching configuration directory. |
| Q11–Q12, M10 | Partial | Gate examples increased from 37 to 47 including 17 board examples. Shared fixtures, smaller evidence checks and browser caching are in place. Pages now emits hashed JS and CSS and compact status data. Source HTML still embeds both. Expand contract coverage as providers change. |
| M13, M15–M16, M18, M25 | Implemented offline | Archived the one-use dispatcher, pinned remote actions, refreshed audited dependencies, stopped tracking empty feedback and corrected site configuration commentary. |
| M11, M14, M17, M20–M24, M26 | Partial | Confirm account model access, private-state migration, retention and data branch ownership. Reviewed 80 broad handlers and added diagnostics for feed parsing, robots decisions, vacancy checks and model metadata. Confirm probe consumers before retiring workflows. Keep independent dependency PR and issue triage separate. |
| R01, R05, R09–R10, R19 | Implemented offline | Previous deadline and observation time, display aliases, local self-assessment and a deliberate issue draft. No CV or grade storage. |
| R02–R03, R12–R13, R16, R18 | Partial | Sampling queues and model quotation checks are in place. The dashboard cites dated employer facts only when both the field and source text agree. Historical evidence remains sparse. Calendar subscriptions, private owner searches and opt-in saved deadline changes need real client and delivery checks. Independent labels remain outstanding. |
| R04, R06, R08, R11, R14–R15, R17, R20–R23 | Deferred | Keep the parked capabilities deferred. Expand sources after recovery. Keep measuring current delivery without a new reporting service. |

## Private features and review boundaries

Owners can use `/savesearch name keywords`, `/searches`, `/runsearch name` and `/dropsearch name` in a private chat. Each owner can keep ten queries of up to 160 characters. Confirmed account deletion removes the named searches and search pagination records.

Saved deadline changes require a separate opt-in. The two employer reviews must agree on identity, requisition, URL and start date, with different content hashes and different deadlines. The existing private delivery queue applies limits, quiet hours, pause and final eligibility checks. A change expires after 24 hours. Test the compatible Worker and backup before enabling these settings.

Pending cross-post checks found separate Cambridge topics for 578 and 624 and different LSE groups for 523 and 608. ID 478 lacks enough detail to distinguish its LSE group. These summaries alone cannot justify merging or closing records.

## Offline review protocol

Run `python -m tools.review_snapshot` from the project environment. It creates CSVs under `build/review` without overwriting annotations. Archive that directory before another run. Use the same frozen checkout for each reviewer.

- **Published sample.** Review 150 distinct routes for the configured research audiences. Collapse confirmed cross-posts by official requisition, replace duplicates using the same sample order and record unresolved examples separately. At least 147 correct out of 150 meets 98% observed precision. For the 96 dated listings in this snapshot, a target below 0.5% wrong dates permits zero errors.
- **Rejected sample.** Match 150 hashed decisions to permitted source captures. Record missing captures as unavailable. Review without looking at the original decision reason. A second reviewer resolves disputed labels.
- **Independent recall.** Before collection, fix the study window to the next seven complete UTC days. Enumerate eligible economics research positions on the official Chicago BFI, Duke and Amsterdam pages daily. Record source URLs, provider IDs and first observations independently. Count discoveries within 48 hours and report the denominator and unresolved cases. Rejected decisions alone cannot estimate recall.
- **Initial screen.** Reviewed the first twelve sampled titles and summaries. IDs 251 and 140 need audience adjudication. ID 140 contains navigation text. ID 98 needs a closer industrial-policy scope check. This screen establishes neither current availability nor measured precision.
- **Delivery.** Of 287 publications since November 1, current routing assigns 197 without a Telegram ID to web and three to Telegram. IDs 495 and 502 subsequently closed. ID 430 is Duke requisition 277033. The captured employer location “Durham, NC, US, 27710” supports correcting the country to United States. No historical receipt was inferred. Another 18 web-routed records have Telegram IDs. Reconstruct the historical routing configuration before deciding whether any receipt was missed.
