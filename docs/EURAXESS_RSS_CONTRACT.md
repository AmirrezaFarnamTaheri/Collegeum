# EURAXESS public job RSS contract

Provider clarification: 2026-12-02 (supersedes the 2026-11-25 daily-limit description).

- Official public discovery endpoints: `https://euraxess.ec.europa.eu/job-feed` and `/job-feed/extra` with documented query parameters. No public API or complete export is offered.
- At most **20 items from the preceding 15 days** per response, regardless of filter choice; only platform-approved vacancies can appear. Neither a full nor an empty response establishes completeness or availability. No guaranteed history or global/per-filter partitioning beyond the stated response limit.
- Responses may be cached and identical across different filters; record overlap as an observation, never as proof of broken filtering or proof of correct filtering. Keep real network, parse, detail and cap-related diagnostics.
- The provider recommends one or two refreshes a day. Production scheduled selections use a persisted 12-hour minimum interval per configured EURAXESS source; life-science views receive due-source priority within the existing run budget. Explicit maintainer probes/manual economics scans are not scheduler-driven and should honor the same recommendation. Retain the existing host pacing, robots and access restrictions; no extra scraping to bypass the cap.
- Case-insensitive multi-word keywords are supported. Combine country with one position key, e.g. `positions=undergraduate_positions&country=Portugal`. Never request multiple position types in a single query. Keep explicit documented position keys, including `php_positions`; omitted-position behavior and multi-word Boolean semantics were not confirmed. Avoid unsupported assumptions.
- Provider vacancy URLs are stable: retain the exact validated original for detail fetch and outgoing links. Numeric official job identity remains separately normalized for deduplication and existing journal keys. Do not fetch lookalike domains, arbitrary links or generic search pages.
- A disappeared or aged-out item is not proof of closure. Keep durable prior observations and use explicit vacancy-level closure/deadline evidence. Public metadata/link reuse terms were not clarified; continue minimal attribution and linking, not wholesale copying.

This is a provider-confirmed interface contract, not live verification of all configured filters or complete vacancy coverage. Existing source IDs, query partitions and classification gates remain unchanged.
