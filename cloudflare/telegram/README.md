# Collegeum Telegram webhook worker

The Worker answers owner browsing and private subscriber controls immediately.
Subscribers can choose roles and independent regions for Academic vacancies, select
career roles and their markets together, and enable the specialist continental-Europe
Life Sciences PhD feed. They can also change delivery preferences, switch
English/Persian, pause and unsubscribe. GitHub still collects vacancies and sends
checkpointed alerts on its schedule. Fast menus do not make collection continuous.

My matches is the canonical listings view: `/positions`, `/jobs`, `/list` and
`/matches` all use the same academic, Life Sciences PhD and career results,
filters and pagination. It uses selected academic and Life Sciences roles, and
selected career roles *plus* their Iran/remote market scopes. Career markets do not filter academic
positions. Academic roles have a separate **Academic → Regions** multi-select
(🌍 Worldwide by default; United States, Canada, Latin America, Europe including the UK,
Middle East, Asia, Oceania, Africa, and Other/unspecified). Only the record's
known country is used; unclassified countries are not silently guessed.
An empty legacy region selection means Worldwide and preserves every existing
subscriber. Explicitly resetting a previously filtered region to Worldwide
records an opt-in timestamp (internally `academic_regions.all`) so even the
reset cannot backfill older excluded vacancies. Academic region selection
applies to browsing and future alert eligibility without replaying receipts. The Life
Sciences PhD feed remains continental Europe only, independent of these regions.
The history window supports 7, 14, 30, 60 or 90 days (7 days, 14 days,
1 month, 2 months or 3 months). The default is 14 days, but **Settings →
Browsing → Default range** saves a preferred window in Cloudflare's private
per-chat storage.
Opening My matches or the owner's /menu uses that saved range. My matches
shows one full-width current-range button (for example, **Last 2 months**); tapping
it opens a dedicated five-choice range panel with a link to saved-default
settings. Previewing another range never changes the saved default or resends alerts.
**Newest / Deadline first** and **Page size** share one compact toolbar row.
**Newest / Deadline first** sorting preserves both the recent-discovery order of
My matches and the earliest-stated-deadline order of legacy `/positions`.
Next/Previous on academic detail cards, result-page pagination and lookback
changes retain the preview sort and range without updating saved preferences.
Detail navigation follows eligible academic results and skips career records
that have no tracking receipts. This is *browsing*, not an alert
backfill: it never re-notifies historical vacancies or alters the encrypted
delivery journal. Unsubscribe removes the stored preferred range and page size.

Results depend on the latest uploaded snapshot, not exhaustive provider coverage
or confirmation that every discovered vacancy is currently accepting
applications. The Worker uses the immutable first_seen_at for rolling history;
previously the academic browser erroneously filtered on a missing published_at.
The Python sync now also sends published_at for compatibility. The Worker warns
when no snapshot exists or the last sync is over eight hours old. Only safe
HTTPS application links appear; career availability and Life Sciences funding
are explicitly marked as unverified. Date-only deadlines include their UTC
calendar day. The authenticated /status endpoint reports snapshot age and
academic/career inventory counts without exposing private subscribers.
Saved, applied and hidden academic views retain explicitly tracked positions
even if subscriptions change.

Home summarizes role counts, career markets, academic regions, alert status and
saved browse window. The **Settings** landing page is a compact four-way hub:
Subscriptions, Browsing, Alerts and Account & help. Browsing groups the saved
history window and page size; Alerts retains notification controls; Account &
help contains the language switch, source status, help, privacy and the
confirmation-protected Unsubscribe action. Existing direct commands and older
Telegram buttons still reach their original settings; saving preferences does
not replay delivery receipts. **Edit subscriptions** has three clear destinations:
Academic (roles → regions), Careers (roles and job markets on one screen), and
Life Sciences PhD. The separate Markets destination is removed; old inline
buttons still open the Careers screen. Selected counts, region/market summaries,
and direct access to My matches and history make the state inspectable.
Career scopes remain required for career alerts only. Settings separates **Match history**, **Display
settings** (4, 6, 8 or 12 positions per page; default 4), **Alert delivery**, source status,
language and account controls. The mobile-first interface uses a short
Collegeum hero, separate Search/Alert status summaries, two-column role grids,
clear step labels for Academic roles → Regions and Careers → Job markets, and
type icons (🎓 academic, 💼 career, 🧬 specialist) on match cards. Selection
buttons have short bilingual labels and visible checked states. Page headers
show the total match count and current page; the 12-item compact display remains
within Telegram's message-size limit. Only text, supported HTML emphasis,
native keyboards and Telegram-provided emojis are styled: Telegram controls
the button colors, sizing, theme and background (not Worker CSS).
Owners can reach Saved & applications from home, settings and results without
cluttering every selection panel. In My matches, compact numbered Details & track
buttons retain the original academic detail cards (including advert links,
application notes, Save, Hide and Applied), with the chosen history window and
page preserved on return. The tracking actions operate on **academic listings
only**; career listings are browseable under My matches but do not have
application-tracking receipts. Old academic-only `/positions` pagination and
listing/detail/feedback buttons remain compatible after the command is unified. Owner
tracking includes direct paths back to My matches and Settings, and its More
panel links directly to Alert delivery. Back returns to the named parent
section. Shortcut commands `/matches`, `/subscriptions`, `/history`, `/display`
and `/notifications` open the corresponding private subscriber panels.
Alert delivery offers pause/resume, individual/digest mode, daily limits, quiet
hours and time zone independently of browse history.

The first authenticated protocol-v1 sync seeds existing preferences. Afterward,
Cloudflare owns preference edits; the encrypted Python journal keeps delivery
receipts. Academic regions are a backward-compatible optional preference: old
profiles use an implicit empty/worldwide selection, and the Python sync only sends
a nonempty region map so it remains compatible with older deployed Workers during
a staged rollout. Deploy the compatible Worker **before** users set regional
selections. Regional timestamps are preserved in the encrypted journal so newly
added regions do not replay older alerts. Sync imports preferences without
replacing receipts. Unsubscribe tombstones prevent stale snapshots from
reactivating a removed subscription. Older Workers are rejected before local
private state changes.

Optional instant Telegram browsing and database chat, backed by a SQLite Durable
Object. Valid AI questions are durably queued and acknowledged before the
OpenRouter request; an alarm processes and delivers the answer after receipt.
Owner browsing commands and callbacks are answered directly. The existing GitHub pipeline still discovers vacancies and owns the
committed listing journal; the worker stores its uploaded snapshot and private
feedback. [Protocol and access rules](../../docs/TELEGRAM_PROTOCOL.md).

## Local verification

The manual deployment workflow rotates its starting credential across the
GitHub secrets `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_API_TOKEN_2` and
`CLOUDFLARE_API_TOKEN_3`. Missing backup secrets are optional. It verifies an
active token with Worker access to the configured account and falls back before
deployment starts; it never retries a
deployment using another credential. This selects existing tokens, and does
not create, renew or revoke them or bypass Cloudflare account quotas.
All tokens require Workers Scripts Edit permission on that same intended account;
the read-only preflight confirms account access, not write authority.

```powershell
cd cloudflare/telegram
npm ci
npm test
npm run check
npm run dev
```

`check` performs a dry-run bundle, not a deployment. `.dev.vars`, `.wrangler`
and `node_modules` are gitignored. Never put real tokens in `wrangler.jsonc`.
`npm test` also runs the bundle in local `workerd` with SQLite Durable Object
storage. All Telegram/OpenRouter egress in that test is intercepted by the local
test service; it never sends a real chat message or spends a real API token.

## Runtime secrets and configuration

Set `OWNER_IDS` to comma-separated positive private Telegram chat IDs.
Keep `PUBLIC_HOURLY_CAP=100` unless changing the shared rolling-hour cap.
Public users always receive three requests per rolling minute; owners are exempt.
`OPENROUTER_MODEL` defaults to `openrouter/free`. Set the deployment variable
`TELEGRAM_AI_ENABLED=false` to disable all AI requests, or
`TELEGRAM_AI_PUBLIC_ENABLED=false` to keep AI owner-only. The manual deployment
workflow defaults public AI to **disabled** until it is explicitly enabled.
These map to the Worker's `AI_ENABLED` and `PUBLIC_AI_ENABLED` bindings.

Worker secrets:

- `TELEGRAM_BOT_TOKEN`: the existing bot token.
- `OPENROUTER_API_KEY`: reuse the existing OpenRouter token. Optional
  `OPENROUTER_API_KEYS` accepts comma, semicolon or whitespace separated tokens,
  or a JSON array of strings. Either setting can be used alone. Plural keys are
  tried first and duplicates are removed, matching the Python pipeline.
- `WEBHOOK_SECRET`: a random Telegram-compatible secret (letters, digits,
  underscores/hyphens; 1–256 characters) used in the webhook header.
- `SYNC_TOKEN`: a separate random secret used only by the pipeline.

Wrangler deployment additionally needs Cloudflare account authentication or a
scoped `CLOUDFLARE_API_TOKEN` with Workers/appropriate storage permissions.
It is never used by the runtime bot and must not be copied into user messages.
Verify the target account with `wrangler whoami` before deployment.
The manual `deploy-telegram-worker` workflow reuses the repository's existing
`OPENROUTER_API_KEY`, optional `OPENROUTER_API_KEYS`, and `TELEGRAM_BOT_TOKEN`.
Supply at least one OpenRouter key through either key setting, Cloudflare authentication,
`TELEGRAM_WEBHOOK_SECRET`, and `TELEGRAM_WORKER_SYNC_TOKEN` as GitHub Actions
secrets; set account ID and owner IDs as workflow variables. It is restricted to
reviewed `main` code and never registers the Telegram webhook automatically.
Each deployment replaces the Worker's OpenRouter keys with the keys currently
configured in GitHub, so switching between the two settings cannot retain old keys.

## Activation order

Prepare locally first; deployment, secrets and webhook changes modify external
resources and need the user's explicit approval.

1. Configure the intended owners; deploy the worker to the intended account.
2. Provide the required runtime secrets to deployment with Wrangler's
   `deploy --secrets-file`, so the code and secrets are uploaded together.
   Do not separately deploy unconfigured code.
3. Set pipeline/Telegram workflow variable `TELEGRAM_WORKER_URL` to the HTTPS
   worker origin and secret `TELEGRAM_WORKER_SYNC_TOKEN` to the matching sync
   token. Preserve the existing feedback encryption key and OpenRouter secret.
4. Enable `TELEGRAM_WEBHOOK_ENABLED=true` and run `telegram-sync` once to seed
   the snapshot and existing feedback. Confirm it completes before switching
   Telegram delivery. This mode sends `/sync`, never `getUpdates`.
5. Register `/webhook` using Telegram `setWebhook`, with the matching
   `secret_token`, `allowed_updates=["message","callback_query"]`, and
   `max_connections=40`. Preserve pending updates (`drop_pending_updates=false`).
6. Confirm `getWebhookInfo` reports the intended URL and no delivery error.
   Test an owner question, public refusal, public rate limit, mark/undo and the
   next scheduled feedback synchronization with the real bot.

`deploy-telegram-worker` defaults to **inspect only**. This read-only mode checks
accounts accessible to existing credentials and reports Telegram's current
delivery mode. Set `inspect_only=false` to deploy reviewed main code. Set
`activate_webhook=true` only after the Worker URL, sync token and webhook secret
are configured and webhook mode is enabled. Activation seeds the snapshot and
preferences, checks authenticated `/status`, registers the webhook without
dropping pending updates, and verifies Telegram reports the intended URL.
`python -S tools/telegram_connection.py` performs the same read-only diagnosis;
`--activate` explicitly enables the checked webhook.

One bot has one Telegram webhook URL. Independent Durable Objects in separate
accounts are not a replicated database. Cross-account load balancing requires
a shared public hostname, health checks and one authoritative state service;
do not point unrelated accounts at the bot and rotate webhook URLs per request.
The three existing tokens belong to different accounts and only credentials
authorized for the selected account can deploy that account's Worker.

Polling and webhooks must not consume updates simultaneously. For rollback,
remove the webhook without dropping pending updates, run a final authenticated
feedback sync, then disable `TELEGRAM_WEBHOOK_ENABLED` and resume polling.

Scheduled snapshot refresh is owned by the Telegram sync workflow; set
`ENABLE_TELEGRAM_SYNC=true` for that workflow. The scraper pipeline runs with
`--no-private-sync` and does not receive the Worker sync credential.

The unauthenticated `/health` endpoint exposes only a service name. `/webhook`
requires the Telegram secret header, and `/sync` requires its separate bearer
token. Neither endpoint serves a browser chat interface. No secret can be read
through the database query grammar.

The implementation bounds snapshots at 2,000 records and 2 MB. Oversized uploads
fail before replacing the existing inventory. Long-term archive growth needs
an explicit retention policy rather than silent truncation. Webhook delivery uses durable update checkpoints and Durable Object alarms to
resume after an interrupted request, even when Telegram stops retrying the
webhook. An interrupted outbound send has **at-least-once**, not exactly-once,
semantics: after a 90-second recovery lease, a retry may duplicate a message
whose first delivery was accepted but whose acknowledgement was lost. Monitor
recovery logs and verify the chat when reconciling ambiguous deliveries.
Pending updates temporarily store inbound command text in private Durable
Object storage until confirmed delivery; completed updates retain only replay
metadata. This is distinct from AI follow-up context, which keeps only
validated query filters.

References: [Telegram webhooks](https://core.telegram.org/bots/api#setwebhook),
[Cloudflare Durable Object storage](https://developers.cloudflare.com/durable-objects/best-practices/access-durable-objects-storage/),
[SQLite migrations](https://developers.cloudflare.com/durable-objects/reference/durable-object-class-migrations/),
[OpenRouter tool calling](https://openrouter.ai/docs/features/tool-calling).

## Non-US interdisciplinary doctoral vacancies and private favorites

The doctoral publisher adds eligible, known non-US Economics and adjacent computational human/social sciences, population studies and demography PhD vacancies to the **same Telegram channel as Predocs**, using the existing `TELEGRAM_PUBLIC_CHANNEL_ID` and bot token. Previously collected PhDs receive individual cards labelled “Previously collected PhD position”, not a grouped or Economics-only digest. No new Telegram channel or bot is created. It preserves the website/X route and original publication timestamp. US, unknown-location, unrelated, program-admission, postdoctoral, and already-PhD-qualified staff openings are excluded. Local settings remain opt-in; the scheduled production `predoc-pipeline` workflow is enabled by default for this authorized rollout unless the repository variable `TELEGRAM_NON_US_ECON_PHD_ENABLED` is explicitly `false`.

The first scheduled production batch defaults to **at most six eligible listings per cycle** (override with repository variable `TELEGRAM_NON_US_ECON_PHD_BACKFILL_LIMIT`). An explicitly set `TELEGRAM_NON_US_ECON_PHD_ENABLED=false` remains a kill switch. Each listing is published as its own channel card with **Open listing** and **🔖 Save** buttons, including large new batches and historical PhD backfills. Channel Save uses the Telegram callback's verified tapping user ID, not the channel ID; it no longer needs `TELEGRAM_BOT_USERNAME`. Deploy and test the compatible code to the **existing** Worker or polling bot *before* allowing new callback-bearing channel posts, retaining its webhook, durable state, and private encryption key. Never replace the bot/channel for this rollout. Historical cards carry **Previously collected PhD position** and a current-availability disclaimer. A successful link check is not independent proof of funding/open status.

The existing `data/listings.ndjson` journal is authoritative for per-item public Telegram delivery state: `not_attempted`, `pending`, `confirmed`, `uncertain`, or `permanent_failure`. Existing nonempty `telegram_message_id` remains proof of a confirmed send; a previously web-only position with a missing Telegram ID may be eligible for historical delivery. Never clear `uncertain` merely to retry; investigate the real channel history and use an independently verified reconciliation action. A runner interrupted after Telegram accepted a send but before committing the journal may still need manual audit. The feature does **not** promise unconditional exactly-once delivery.

All channel users may save independently. Webhook favorites are private Durable Object `favorite:<user>:<prefix>` records; polling uses the encrypted private `FeedbackStore`. A channel tap saves without opening a private conversation, with a private Telegram callback toast as confirmation. A first-time user may save before the latest authenticated listing snapshot and see the job details later. This neither opts the user into alerts nor shares owner tracking marks. `/favorites` and `/bookmarks` show per-user records; private `/delete` requires confirmation, while unsubscribe does not erase saved favorites. `/favorites`, and the owner Applied and Hidden views, have an off-by-default **Hide past deadline** switch (Worker only). It only filters the list: nothing is deleted, and bookmarks missing from the snapshot stay visible. Home links straight to Saved, Applied and favorites, and marking a position from a list redraws that list instead of opening the detail card. Preserve encryption keys and the same Worker account, Durable Object and webhook. Never run webhook and polling consumers simultaneously. The sync protocol backs up authoritative Worker favorites into encrypted private state and seeds them only on first activation. Verify two different private users cannot access or remove each other's bookmarks. Never copy user association data into public Git artifacts.

**Rollout and rollback:** This staged same-channel publication is authorized. Validate Python 3.11/3.12 and Worker tests, and review the historical candidates before the first send; the pipeline continues to enforce current policy, link checks, alias deduplication and existing receipts. Confirm the first-run `telegram_phd_published` log, confirmed journal receipts, and absence of duplicate sends on subsequent runs. Enabling publication does **not** deploy a Worker, activate a webhook, or enable private favorites. For rollback, set repository variable `TELEGRAM_NON_US_ECON_PHD_ENABLED=false`; never reset journal acknowledgements, favorites, subscriber state, or uncertain-delivery holds.
