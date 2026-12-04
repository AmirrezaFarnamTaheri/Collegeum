# Official employer evidence and listing continuity

## Reviewed corrections

Four existing listings were reviewed against the employer's public advert on
3 December 2026. `config/official_vacancy_reviews.json` records their original
listing IDs and URL hashes, source URLs, verification timestamps, content
digests and the facts actually supported by the review.

| Listing | Employer evidence | Correction |
| --- | --- | --- |
| 366, TU Dresden | [Official advert w26-278](https://www.verw.tu-dresden.de/stellaus/download.asp?file=12-2026%5CEichler_WIMI_us_w26-278.pdf) | 16 December 2026 deadline; 65% E13 TV-L; three years from 1 March 2027, with possible extension; economics or related master's/Diplom, quantitative preparation, and very good German and English. The employer supplies a calendar date, not a clock time; the stored cutoff is explicitly described as a local end-of-day normalization. |
| 395, MPI Geoanthropology | [Official climate-risk advert](https://www.mpg.de/27057371/phd-researcher-m-f-d-economic-impacts-from-complex-climate-risks) | Open until filled; 65% EG13 TVöD Bund; flexible 1 January 2027 start. Required preparation includes climate or related scientific study, atmospheric dynamics, programming and large climate datasets. A general economics degree does not establish eligibility. |
| 219, DIW Graduate Center | [Official 2027 application and funding rules](https://www.diw.de/en/diw_01.c.799242.en/application.html) | 15 January 2027 at **23:59 CET**, stored as **22:59 UTC**. The first-year EUR 1,650 monthly scholarship is distinct from normally funded 75% EG13 employment in years 2–5, which depends on performance. No tuition; university semester fees apply. Both academic references share the application cutoff. |
| 527, TU Darmstadt | [Official advert T472-2026 / 57908](https://www.career.tu-darmstadt.de/tu-darmstadt/job/57908) | Three years from 15 February 2027; 100% E13 TV TU Darmstadt, with part-time possible; optional two-year qualification extension; economics-related master's, very good English and good German. The public employer index explicitly supplies `endDateUtc=2026-12-28T22:59:59`. |

Darmstadt's public JavaScript advert loads unauthenticated job information from
the provider endpoints recorded in the review. The job number, employer,
reference, start, duration and pay group were matched between its public index
and advert response. This manual public review does not enable a new automated
ATS crawler: the API robots endpoint returned 401, so an unattended fetch remains
unverified under the fail-closed robots policy.

The original discovery sources remain LinkedIn or Academics. Employer links
replace only the application destination. Listing IDs, permanent URL hashes,
first-seen timestamps, publication states, saved-item identities, Telegram and X
receipts, delivery revisions and closure evidence are unchanged. Previous and
current URLs remain lookup aliases. No messages were sent or replayed.

## Automatic enrichment

The existing detail budget can follow an employer link already present in an
aggregator advert. It requires a reviewed employer-name/domain mapping and a
matching single primary advert title. A matching domain alone is insufficient.
Incompatible predoc, doctoral, postdoctoral and research-staff roles cannot
share qualifications merely because their subject words overlap. Pages with
multiple primary advert headings are not accepted as one vacancy.

The defaults are 40 employer lookups per run, at most two linked candidates per
lookup, and a 20-second lookup timeout, within the ordinary detail concurrency
limit. Text is bounded to 24,000 characters, HTTP responses retain the shared
size bound, and redirects remain bounded. There is no runtime search-engine
query or guessed employer URL. An employer not in the reviewed mapping, an
advert without an employer link, an ambiguous title or a JavaScript-only shell
does not acquire an official label.

Every official request uses a descriptive `Collegeum` user agent. Robots rules
are checked for that same identity, including redirect destinations. Employer
domain checks and public-network validation apply before each request. Failed
robots retrieval, login pages, HTTP 200 challenges, denied requests and 429s do
not become an empty source or successful verification. A removed 404 candidate
can be followed by the next already-linked candidate within the same bound.

The existing listing must also match before an update: a current employer
advert cannot overwrite an older cohort merely because they share an
application/programme URL. Conflicting explicit cohort years or incompatible
discovery identities record `official-identity-conflict` and withhold the update.
An accepted matching vacancy retains its old ID and delivery history.

## Persistence and precedence

SQLite schema version 12 adds the optional `official_evidence` object. The field
is retained on a new insert, journal export/import, fact refresh and public
projection. Older journals without it remain valid.

Only named facts receive precedence. A reviewed official observation outranks
an automatic matched-advert extraction, and a newer observation wins among
comparable authorities. A newer aggregator crawl cannot overwrite a reviewed
deadline, funding statement or qualification. Strong evidence also survives
reconciliation in either journal/cache order. Equally ranked, equally timed
contradictory proofs fail closed for review; replaying identical or weaker proof
does not pretend a new observation occurred.

Evidence has an explicit public-field allowlist. It rejects arbitrary metadata,
private correspondence, receipt/lifecycle mutations, malformed source URLs,
oversized values and verification times more than five minutes in the future.
The UI shows the checked employer advert and date separately from discovery.
Full degree/language and conditional funding notes remain visible.

To validate or reapply the four reviewed observations offline:

```bash
PYTHONPATH=src python tools/apply_official_vacancy_reviews.py
PYTHONPATH=src python tools/apply_official_vacancy_reviews.py --write
```

The first command reports changes without writing. The second requires every
reviewed ID/hash to exist and compares protected identities and receipts before
an atomic journal replacement. It cannot create, reopen or publish a vacancy.
Use the existing dashboard export with the deployment's normal private-state
configuration for future production refreshes.

The integration reconciliation retained all **540 journal records**, **215
public listings** and **100 RSS items**. Existing public membership was preserved
while updating the four records; private feedback was neither accessed nor
reset. Health history continues to describe the actual last ingestion run,
not the manual data review. Publication auditing reports no errors; historical
receipt/deadline warnings and the separate export time remain visible.

## Verification

Regression coverage exercises new-row persistence, receipt/URL continuity,
both cache/journal replay orders, authority precedence, conflicting cohort
identities through the production pipeline, public metadata validation,
redirect/robots restrictions, user-agent consistency through retries, role
matching, multiple-advert rejection and the four public dossiers. The release
validation record is in `docs/integration-validation-20261203.md`.
