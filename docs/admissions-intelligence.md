# Admissions intelligence and public evidence

## Inventory reviewed on 3 December 2026

The catalogue contains **462 programmes**, including twelve institute and joint
programme additions. The stored-evidence audit records **57 current supported
application deadlines**, **89 structured claims across 25 programme profiles**,
and **14 individually scoped deadline records**. A profile can have useful
requirements without having an open call. Missing fields mean unknown; neither
an inaccessible page nor the absence of a test requirement proves a waiver.

The remaining 405 programmes do not currently have a supported, current scalar deadline.
Their individual reasons remain visible in `data/phd_admissions_coverage.json`:
unpublished or inconclusive dates, stale checks, failed access, robots restrictions,
and unsafe redirects. The changes do not claim complete policy coverage of every
university or turn stored discovery hints into official requirements.

The profile-aware dashboard counts **62 current programme/date observations
across 60 programmes**. HEC has three separately labelled dates instead of its
one scalar deadline; the three Munich institutes each display a reviewed,
shared MGSE application-route date. These five additional observations do not
represent five independent application routes or five new publisher-eligible
institute calls. Both the UI's scalar validator and the stored-evidence audit
agree on the 57 scalar deadlines.

### Added programmes

| Programme | Reviewed result | Primary public sources |
| --- | --- | --- |
| IWH Doctoral Programme in Economics | Fall 2027 cutoff 15 January; relevant master's; two references; GRE encouraged but optional; employment extension conditional | [Current call](https://www.iwh-halle.de/en/doctoral-programme/admission/open-calls-for-phd-intake), [Application requirements](https://www.iwh-halle.de/en/doctoral-programme/admission/how-to-apply) |
| IAB/FAU GradAB | Regular 2027 cutoff 14 March; EUR 1,650 monthly scholarship plus EUR 130 research allowance; supplementary employment not guaranteed | [Current application and schedule](https://iab.de/en/gradab/application/) |
| Kiel ASP | September 2027 cutoff 15 January; now a full doctoral programme; GRE recommended; conditional English evidence; scholarship then employment subject to examinations | [Application](https://www.kielinstitut.de/de/institut/advanced-studies-program/how-to-apply/), [Programme](https://www.kielinstitut.de/de/institut/advanced-studies-program), [Funding](https://www.kielinstitut.de/de/institut/advanced-studies-program/why-choose-our-program/) |
| Ruhr Graduate School in Economics | 2027 PhD application cutoff 14 March; partner institutions identified | [Current programme homepage](https://www.rgs-econ.org/) |
| RFBerlin applied/labour economics | 15 January 2027; BSE application with RFBerlin preference; track-specific English policy; BSE and RFBerlin funding phases | [2027 track](https://www.rfberlin.com/job/phd-27/) |
| IMPRS-SPCE | Public certificate policy recorded; two referees; 2027 schedule remains provisional, so no confirmed cutoff is asserted | [Applicants](https://imprs.mpifg.de/12581/information-for-applicants), [FAQ](https://imprs.mpifg.de/22304/faq), [Procedure](https://imprs.mpifg.de/22293/how-to-apply) |
| IMPRS Economics / Behavioral Economics | PhD-stage application window ends 15 March 2027; Cologne application route | [Institute application page](https://www.econ.mpg.de/419085/application), [Cologne programme](https://cgs.uni-koeln.de/en/economics/phd-programme) |
| IMPRS Population, Health and Data Science | Next call pending; no invented future cutoff | [School applications](https://www.imprs-phds.mpg.de/) |
| MPI Innovation and Competition, economics | Separate institute programme identity; shared MGSE route; old 2024 institute date retained as historical | [Institute doctoral studies](https://www.ip.mpg.de/en/research/innovation-and-entrepreneurship-research/doctoral-studies) |
| MPI Tax Law and Public Finance, public economics | Admission through MGSE; institute interest recorded separately; no inference from the tax-law department's rolling route | [Public economics PhD](https://www.tax.mpg.de/en/institute/phd/public_economics) |
| ifo doctoral programme | MGSE affiliation; 75% E13 employment, initially three years with conditional extension; no independent open vacancy inferred | [ifo programme](https://www.ifo.de/en/ifo-doctoral-program) |
| HKU–MPIDR educational placement | The 1 December 2026 cutoff is closed and historical, for 2027/28 entry; single HKU degree, two hosts, dependent forms, host-specific support and continuing HKU fees | [HKU instructions](https://web.socsc.hku.hk/hku-max-planck-joint-educational-placement-programme/), [MPG call](https://www.mpg.de/27030733/hku-mpidr-phd-stundentship) |

The three Munich institute records show the
[31 January 2027 shared MGSE cutoff](https://www.econ.lmu.de/en/latest-news/news/call-for-applications-doctoral-program-in-economics-at-mgse-lmu-bba7106b.html)
inside the explicitly scoped application route. That does not establish an
independent institute vacancy, so these rows are not separately marked verified
for Telegram delivery.

### Named public policies

- [HEC Paris](https://www.hec.edu/en/phd-program/admissions): the published Iranian
  citizenship exception is scoped to Round I of the 2026/27 application cycle
  (2027 entry). GRE, GMAT and English test exceptions require all three matching
  selectors: applicant country, intake and round. The preferred and final dates
  of Round I and the Round II deadline remain distinct.
- [Berlin School of Economics](https://berlinschoolofeconomics.de/phd-program/application)
  and its [FAQ](https://berlinschoolofeconomics.de/faqs): recommended tests are not
  presented as mandatory. Its policy is distinct from RFBerlin's track-specific
  English statement.
- [Queen Mary](https://www.qmul.ac.uk/doctoralcollege/applying-for-a-phd/): English
  evidence may follow the application. The stored stage is `after_application`;
  the source does not establish a permanent exemption or a specific later stage.
- [DIW](https://www.diw.de/en/diw_01.c.799242.en/application.html): 2027 funding and
  recommended test policies retain their intake and later employment conditions.
- No private NHH correspondence or personal waiver is included in official
  policy. Production community reports are empty.

## Programme identity and delivery continuity

`programme_id` is the stable identity of a programme. `programme_name` is the
display label. `application_route_id` can be shared by multiple tracks using the
same admissions process. A shared application portal does not collapse separate
institute programmes into one row.

Each of the original 450 rows retains its exact legacy country/institution
receipt hash in `legacy_delivery_key`. New publication uses a programme-specific
hash. The publisher and recovery watchdog consult the current key first and then
the reviewed legacy alias. Existing receipt entries remain untouched, and new
tracks cannot claim their sibling's old receipt. Conflicting current deadlines
for the same programme still hold publication. An explicit programme ID can be
provided to the operator reissue API, while its required confirmation of actual
message removal remains unchanged.

There is no 500-programme eligibility ceiling. Resource controls are a 64 MiB
catalogue read budget, 64 KiB per programme record, bounded profile arrays, four
pages per investigation, at most 40 selected programmes per refresh and one to
four workers. Existing per-host serialization and robots rules remain in force.

## Structured profile contract

`admissions_profile` version 1 carries:

- `programme_type`: an evidenced route type, or `unknown`. Old seed structure
  hints alone do not prove direct or integrated entry. Barcelona's documented
  first-year master's PhD route is a `doctoral_track`.
- `claims`: a supported field, bounded value, readable label, scope and evidence.
  Test values distinguish required, recommended, optional and not required.
  Deferred evidence submission is separate from exemption. Funding, references,
  academic eligibility, fees, tuition, duration and residence use their own fields.
- `deadlines`: explicit ISO dates, date roles, scope, source and current/historical
  status. Priority, application, funding, reference and document deadlines are
  separate; dates are not generated from recurring schedules.
- `partners`: host, degree-awarding and partner roles with country and provenance.
- `application_routes`: official URLs and acyclic dependencies between forms.

Evidence identifies the official URL, check time, source text or clearly marked
reviewed source summary, and `kind: official_public`. Reviewed summaries are
paraphrases, not purported quotations. Numeric support is retained with amount
and fee claims. Exact deadline evidence keeps the printed date. Partner hosts are
authorized in the seed's `official_partner_urls`; a profile cannot authorize an
arbitrary source for itself.

Scopes can name intake, round, applicant countries, applicant group and application
route. All named conditions must match before a claim participates in policy
resolution. More specific applicable policy supersedes a general claim only when
its conditions narrow the broader policy, including any citizenship set.
Conflicting policies with equal or incomparable conditions stay unresolved.
Checks must be aware, not future dated,
and no more than fourteen days old. Successful source rechecks replace that
source's previous facts, including withdrawn exceptions. Unvisited partner
evidence retains its original timestamp and expires after fourteen days. Facts
the conservative extractor cannot re-establish require renewed review.

The existing monitor enriches the pages already inside its page budget; it does
not create a second crawl or publication engine. The original single-date and
`official_details` contracts remain supported. Labelled roles and distinct
rounds can disambiguate multiple dates; contradictory unlabelled deadlines remain
held.

## Reviewed community reports

`data/admissions_community_reports.json` is a separate public feed. Its current
`reports` array is empty. A report requires an existing programme ID, a supported
claim field, a brief deidentified summary, scope, `report_kind`, explicit
`publication_consent: true`, `review_status: approved`, and an aware review time.
The two report kinds are `individual_decision` and `community_report`.

Moderators must obtain publication consent and review a deidentified summary
before normal repository review. Do not copy raw emails, screenshots, names,
student IDs, application numbers, contact details or internal moderation notes
into this feed. The schema rejects extra fields and obvious identifiers in its
public text, including applicant-group, round and application-route labels.
The browser applies the same contact-detail and length restrictions. Human review
remains necessary to catch contextual identification
that a string validator cannot determine. These reports never become official
test policies or publisher evidence.

Offline checks:

```bash
python3 -S tools/update_phd_admissions.py --check
python3 -S tools/check_admissions_community_reports.py
PYTHONPATH=src python3 -m unittest tests.core.test_admissions_profiles_20261203
PYTHONPATH=src python3 -m unittest tests.core.test_admissions_reviewed_inventory_20261203
```
