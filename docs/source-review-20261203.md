# Institute source and funded-call review — 3 December 2026

This change reviews each employer's public vacancy index and the linked advert separately. A recruitment page, a programme description, an archived advert, a subscriber alert, and a verified zero-result search have different outcomes. All new active vacancy adapters require a matching official advert before a candidate can pass eligibility checks. Institution-wide descriptions do not establish the vacancy's field.

## Source outcomes

| Source | Registry outcome | Public evidence and implemented behavior |
| --- | --- | --- |
| IAB | Disabled: robots unavailable at recruitment provider | [Official careers index](https://iab.de/karriere/) exposes stable `#/posting/<numeric ID>` BA identities. Discovery parser implemented; `recruiting.arbeitsagentur.de/robots.txt` returned HTTP 403. No restricted detail request. GradAB is a separate funded call. |
| LISER | Enabled, advert evidence required | [Public search results](https://jobs.liser.lu/search/) replace the navigation-only homepage. Six actual vacancy identities were observed; research and non-research roles remain separate. Numeric ID, title, final URL, project, role, and profile are verified. Employer biography and cookie text are excluded from field evidence. |
| VATT | Enabled, explicit verified empty | [Employer-filtered government search](https://valtiolle.fi/fi/tyopaikat/valtion-taloudellinen-tutkimuskeskus-vatt/) contains employer ID `222`, pagination total `0`, and `Ei tuloksia`. All three are required together. Future custom-element cards must match the employer and numeric vacancy ID. |
| DIW | Disabled: recruitment provider robots denial | [Canonical jobs index](https://www.diw.de/de/diw_01.c.618535.de/karriere/stellenangebote.html) is readable and contains two UUID routes into P&I. Discovery IDs and original URLs are retained; `diwberl.pi-asp.de/robots.txt` disallows `/bewerber-web/`. No ATS request. This restriction does not apply to separate readable DIW admissions pages. |
| ifo | Enabled, endpoint repaired | The current endpoint is [karriere-am-ifo-institut](https://www.ifo.de/karriere-am-ifo-institut). Existing `qz-link` and legacy card parsing remains in place. Four current cards were observed; the source's ordinary role/field rules still decide eligibility. |
| WIFO | Enabled monitor; current page is guidance | [Career page](https://www.wifo.ac.at/en/latest-news/career/) is no longer restricted to one doctoral title. Assistant, associate, doctoral and economist candidates can be discovered. The currently visible alert subscription and applicant pool are not jobs; this known directory state is skipped, never labelled verified empty. Matching job detail is mandatory. |
| RFBerlin | Enabled, advert evidence required | [Careers](https://www.rfberlin.com/careers/) has separate research officer, 2027 doctoral, and postdoctoral adverts. Exact `/job/<slug>` identity is required. Research duties/qualifications and doctoral application/funding phases are scoped separately from employer marketing and testimonials. |
| IFN Stockholm | Enabled guidance monitor | [Careers](https://www.ifn.se/en/careers/) describes research assistant and doctoral-affiliation routes. Its seasonal guidance is not an active appointment or a claim that every job category is empty. The recognized directory-only page is skipped. A future specific official vacancy must have its own identity and detail. |
| PIK Potsdam | Disabled: recruitment provider robots denial | [Official positions page](https://www.pik-potsdam.de/de/aktuelles/stellen) embeds `potsdam.pi-asp.de`; its robots policy disallows `/bewerber-web/`. No iframe-shell vacancy or speculative economics opportunity is published. |
| MPI Demographic Research | Enabled, advert evidence required | [Jobs & Fellowships](https://www.demogr.mpg.de/en/career_6122/jobs_fellowships_1910/) has three identified cards. Numeric suffix IDs, titles and scoped content are verified. Actual enrolment requirements and rolling-language remain in detail evidence; general institutional affiliation does not remove them. |
| MPI Study of Societies | Disabled: robots unavailable | [Official jobs index](https://www.mpifg.de/karriere/ausschreibungen_en) exists, but robots retrieval returned HTTP 503. It is not marked healthy or empty. IMPRS-SPCE admissions are maintained separately. |
| MPI Behavioral Economics | Enabled, advert evidence required | [Vacancies](https://www.econ.mpg.de/en/vacancies) embeds a public B-ite widget. One research-assistant advert was observed. The existing B-ite adapter now reads this exact published widget and employer host, checks pagination, preserves ID/deadline, and verifies tasks/profile on the matching advert. No browser key is committed. |
| MPI Innovation and Competition | Enabled, reviewed PDF adverts | [Employment opportunities](https://www.ip.mpg.de/en/the-institute/employment-opportunities) explicitly links two distinct student-assistant PDFs for Innovation & Entrepreneurship and Net Zero Lab. The published robots policy allows these documents. Both remain distinct by document identity; German-university enrolment is preserved. Generic PhD or postdoctoral guidance is not converted into a vacancy. |
| MPI Tax Law and Public Finance | Disabled: vacancy documents disallowed | [Job offers](https://www.tax.mpg.de/en/institute/job_offers) links a specific public-finance assistant PDF, but robots disallows `/fileadmin/`. Its identity is reviewed, but the document was not fetched and the vacancy source remains disabled. Programme admissions remain separate. |
| MPI Geoanthropology | Enabled, advert evidence required | [Job offers](https://www.gea.mpg.de/12033/job-offers) embeds the public B-ite widget. Four current adverts were observed, including economic impacts of complex climate risks. Exact employer/vendor host, ID, count/pagination, deadline, and tasks/profile are checked. Physics or climate branding alone cannot establish economics eligibility. |

## GradAB funding call

The [official GradAB application page](https://iab.de/en/gradab/application/) supports a 2027 intake, programme commencement on 1 October 2027, and the regular scholarship deadline of **14 March 2027**. The production call catalogue now includes this verified observation and its source summary. Other existing observations and source check times were preserved, and no delivery receipts were changed.

The extra scholarship accepting applications throughout the year applies only to candidates with a certificate of severe disability. It is represented as an evidence-backed, narrowly scoped exception. The general deadline remains unchanged. After the dated regular cutoff, the ordinary call is closed; the exception does not keep it eligible for automatic publication. The shared policy rejects a widened or unsupported exception, and adding this metadata cannot create a new receipt key or replay an existing call. Telegram message generation shows the scope explicitly; no messages were sent during this work.

## Validation and operational limits

- Public official HTML, provider widgets, read-only search responses, and permitted sample adverts were inspected on 3 December 2026. Replay fixtures retain the relevant source structures and job IDs; public browser widget keys are not stored.
- New tests cover mismatched IDs/titles, foreign hosts, conflicting cards, missing/contradictory empty-state evidence, source quotas, repeated pages, detail requirements, restricted robots access, marketing exclusion, doctoral funding phases, and GradAB deadline/exception/replay semantics.
- The final integrated Python suite passed 3,336 tests and 1,089 subtests, including the source and funding-policy regressions. Eight rendered-browser tests were skipped because Playwright/Chromium was unavailable. Ruff and source-module mypy checks pass; the full gate record is in [integration-validation-20261203.md](integration-validation-20261203.md).
- A production `HttpClient` smoke in this managed workspace stopped at its public-DNS safety check (`DNS lookup failed`) before making network requests. That protection was retained. Public-read research and fixture replay are therefore evidence of endpoint/parser contracts, not a claim that a GitHub runner has already completed an ingestion run.
- Actual access restrictions remain explicit. No CAPTCHA, robots rule, authentication boundary, or restricted recruitment endpoint was bypassed. A future runner fetch may still report a real source outage, and it must not be relabelled healthy empty.

### Recovery review correction

The shared institute/B-ite access wrapper now checks robots permission before
each HTTP redirect destination using the existing HTTP client's URL policy.
Robots retrieval remains on its original source origin, and the shared parser
rejects empty, HTML, JSON and malformed successful responses as unavailable
permission. The source-wide request lock and stop-after-denial behavior remain
in place. Regression tests reproduced both unchecked redirect requests and
malformed robots bodies granting access before the correction; permitted
redirects still preserve the descriptive Collegeum identity and cached policy.
