---
name: niche-scout
description: >
  Finds undervalued product opportunities from public user signals. Use when the
  user asks to research a niche, find a product idea, revive an abandoned OSS
  project, detect complaints on approved public sources, or
  generate a product opportunity brief with pain points, competitors, and a +2% edge.
---

# Niche Scout

Niche Scout collects public signals from App Store reviews, Hacker News,
GitHub issues/repos, GitHub Discussions, GitLab, npm, crates.io, Dev.to, and Stack Overflow, classifies them as
Pain/Fear/Need/Objection, then generates product opportunities:

- `revive_oss` — abandoned open-source project with live demand
- `improve_paid` — paid tool users dislike because of price, UX, or missing features
- `new_niche` — gap with no good modern solution
- `free_alternative` — paid tool that could be replaced with a free/open-source option

## Usage

```bash
{baseDir}/scripts/scan.sh "teleprompter"
{baseDir}/scripts/scan.sh "teleprompter app" --sources appstore,github,github_discussions,stackoverflow,hackernews --limit 120
{baseDir}/scripts/scan.sh "self-hosted analytics" --sources hackernews,github,github_discussions,gitlab,npm,stackoverflow --limit 120
{baseDir}/scripts/collect.sh "open source figma" --sources github,github_discussions,hackernews,stackoverflow --limit 30
{baseDir}/scripts/watch.sh "teleprompter" --sources github,stackoverflow,hackernews --priority 8
{baseDir}/scripts/watch.sh "teleprompter" --sources github,github_discussions,stackoverflow,hackernews,appstore --priority 8 --full-scan
{baseDir}/scripts/radar.sh "teleprompter" --sources github,stackoverflow,hackernews --limit 80
{baseDir}/scripts/daily.sh --limit 80
{baseDir}/scripts/daily.sh --limit 80 --auto-scan --max-full-scans 1
{baseDir}/scripts/weekly.sh
{baseDir}/scripts/watchlist.sh
{baseDir}/scripts/trends.sh --limit 20
{baseDir}/scripts/health.sh
{baseDir}/scripts/install-daily-timer.sh
{baseDir}/scripts/install-weekly-timer.sh
{baseDir}/scripts/ideas.sh --limit 10
{baseDir}/scripts/candidates.sh --status pending
{baseDir}/scripts/candidate.sh 12
{baseDir}/scripts/approve.sh 12
{baseDir}/scripts/reject.sh 12
{baseDir}/scripts/evaluate.sh 12
{baseDir}/scripts/context.sh 12
{baseDir}/scripts/confirm-evidence.sh 12
{baseDir}/scripts/document.sh 12
{baseDir}/scripts/outcome.sh 12 --result validated --interviews 5 --registrations 20
{baseDir}/scripts/plan.sh "teleprompter"
{baseDir}/scripts/plan.sh --idea-id 12
{baseDir}/scripts/translate-ideas.sh --limit 20
{baseDir}/scripts/sources.sh "teleprompter" --limit 20
{baseDir}/scripts/scout-winners.sh "teleprompter" --sources producthunt,trustmrr,appstore,github
{baseDir}/scripts/scout-near-miss.sh "teleprompter" --sources producthunt,github,gitlab,appstore,hackernews
{baseDir}/scripts/discover-daily.sh --topics-per-day 3 --telegram
{baseDir}/scripts/repo-momentum.sh --telegram
{baseDir}/scripts/digital-product.sh 12 --type guide --price 9
{baseDir}/scripts/digital-publish.sh 1 --platform shopify --confirm-draft
{baseDir}/scripts/pipeline.sh 12
{baseDir}/scripts/stage.sh 12 validated --project-path /root/project
{baseDir}/scripts/release-pack.sh 12 --project-path /root/project
{baseDir}/scripts/publish-github.sh 12 --repo owner/project --public --confirm-public
```

## Telegram Commands

```text
/scan <topic>
/radar <topic> [--sources github,stackoverflow,appstore] [--limit 80]
/watch <topic> [--sources github,appstore] [--priority 8] [--full-scan]
/unwatch <topic>
/watchlist
/trends [limit]
/ideas
/candidates
/candidate <candidate_id>
/approve <candidate_id>
/reject <candidate_id>
/evaluate <candidate_id>
/context <candidate_id>
/confirm_evidence <candidate_id>
/document <candidate_id>
/detail <id>
/sources <topic>
```

Use `scout-winners.sh` when the user wants successful products that can be
repackaged for a narrower audience. Use `scout-near-miss.sh` for products with
historical traction and a fixable reason they stalled. Neither mode may recommend
a clone: every result must contain a segment wedge, a concrete improvement, and
an explicit list of what must not be copied. Successful products are benchmarks:
record which core workflow, packaging, or monetization signal is already proven,
then combine only the relevant mechanic with the selected candidate. They do not
create a separate integration workflow or Telegram command.

`discover-daily.sh` is the rotating discovery lane. It checks new categories
every day for fresh demand, near-miss products and winner-remix opportunities.
It creates deduplicated candidates and sends Telegram only when a new candidate
requires `/approve` or `/reject`.

`repo-momentum.sh` runs a separate daily repository lane. It stores GitHub and
GitLab star snapshots and distinguishes fast young projects, measured star
bursts, successful benchmarks, and popular but underbuilt repositories. A first
run is a baseline; measured growth requires a later snapshot. Only star bursts
or strong underbuilt signals can create a decision candidate.

Reddit is not a default source. Its collector must remain disabled unless Reddit
has explicitly approved this use case and `REDDIT_ACCESS_APPROVED=true` is set
with valid Data API credentials. Do not use RSS, browser automation, proxies, or
third-party archives to bypass a denied data-access request.

`digital-product.sh` creates an evidence-backed PDF guide package only from an
evaluated GO/ALPHA_GO or documented candidate. The package includes the PDF,
editable Markdown, listing metadata, source links, a manifest and a human
publication checklist. `digital-publish.sh` may create a Shopify DRAFT only
after `--confirm-draft`; it never publishes a product or attaches a download
automatically. Gumroad and Lemon Squeezy use the generated manual-upload bundle.
Generated copy is not considered fact-checked: free models can invert a feature
gap into a claim that the feature already exists. Before any marketplace action,
compare product and competitor claims with every URL in `content.md`, correct the
editable Markdown, regenerate the PDF, and record human approval. Never describe
the package as ready for sale merely because automated format checks passed.

Product stages are:
`discovered → approved → validated → building → beta → release_ready →
published → promoting`. Use `stage.sh` only after the preceding gate has real
evidence. `release-pack.sh` creates reviewable GitHub, Product Hunt, community
outreach and validation artifacts. `publish-github.sh` must never be called
without explicit user approval, `--confirm-public`, a clean secret scan and an
authenticated GitHub CLI. Community posts remain drafts for human review.

Use `/radar` before `/scan` when the user only wants to check whether a niche has
fresh signal. Use `/watch` for recurring monitoring. Radar creates a candidate;
it does not approve or evaluate a project on the user's behalf.

`scan.sh` runs full synthesis and writes a Russian Markdown report under
`/root/niche-scout/reports/`. When a strong opportunity is found, the scan also
adds `Шаг 2: предварительный план реализации` with target users, MVP scope,
implementation steps, validation plan, risks, and the next 72 hours. `radar.sh` is the lightweight daily path:
collect, classify, trend metrics, and a recommendation on whether full synthesis
is worth running. Use generated Markdown as Paperclip context for follow-up tasks
such as landing pages, MVP specs, competitor analysis, or outreach drafts.

`install-daily-timer.sh` installs and starts a user-level systemd timer that runs
`daily.sh --limit 80 --synthesize-threshold 6 --telegram` every day at 09:15
server time. Telegram is an action inbox: routine monitoring, empty reports,
and degraded LLM diagnostics are saved locally but are not sent. A message is
sent only when a newly created candidate requires approval or rejection.

Daily full analysis requires at least three fresh strong signals from two
independent origins. If more than 10% of a topic was classified by the local
heuristic because LLM providers were unavailable, step 2 is blocked and the
report is marked `model_quality: degraded`.

`install-weekly-timer.sh` installs and starts a weekly user-level systemd timer
for `weekly.sh` every Monday at 09:45 server time. Scheduled daily and weekly
runs only monitor and create decision candidates. They never generate a project
plan before explicit user approval.

An evaluated or rejected topic has a 30-day candidate cooldown. Repeated signal
for the same topic continues to be stored, but does not create duplicate project
notifications during that period. A pending candidate is also notified once.

## Platform LLM

The scripts load the route selected by the daily model health check. NVIDIA NIM
is preferred when its structured-output probe succeeds; OpenRouter is fallback.
Niche Scout only permits `openrouter/free` or OpenRouter model IDs ending in
`:free`, and catalog candidates must report zero pricing. A paid OpenRouter
model is rejected before the network request.

For Telegram reports, scripts first use explicit `TELEGRAM_BOT_TOKEN` /
`TELEGRAM_REPORT_CHAT_ID`, then fall back to OpenClaw bridge variables
`MANAGER_BOT_TOKEN` / `MANAGER_CHAT_ID` from `/opt/openclaw/bridge/tg-bridge.env`.

To override:

```bash
LLM_PROVIDER=openai \
OPENAI_API_KEY=... \
OPENAI_BASE_URL=https://openrouter.ai/api/v1 \
OPENAI_MODEL=openai/gpt-oss-20b:free \
{baseDir}/scripts/scan.sh "crm tool"
```

## Agent Workflow

0. Trigger this skill when the user asks to check a hypothesis, validate demand,
   research a niche, find product opportunities, inspect pain points, find
   abandoned OSS to revive, or evaluate whether a product idea has market pull.
1. For quick hypothesis checks, run `radar.sh "<topic>" --limit 80`. Return one
   conclusion, the evidence count, and one next action.
2. When radar creates a candidate, show its ID and wait for an explicit decision.
   Do not synthesize, create Paperclip tasks, or document a pending candidate.
3. On explicit approval run `approve.sh <id>`. Approval means that this candidate
   was selected for deeper work; it does not authorize coding or publication. It performs the preliminary
   deterministic evaluation automatically; use `evaluate.sh <id>` only to rerun it. Evaluation
   assigns `GO`, `ALPHA_GO`, `HOLD`, or `REJECT` using deterministic evidence scores and a
   human-review checklist; it does not create a PRD.
   `ALPHA_GO` means technical demand and buildability are strong enough for a
   narrow prototype, while commercial willingness to pay is still unproven.
4. After evaluation, ask the user to open the saved evidence links. Run
   `context.sh <id>` to produce a readable validation brief for the user or an
   external AI model. The brief does not count as human evidence confirmation.
   `confirm-evidence.sh <id> [notes]` only after the user explicitly confirms
   that the links support the claims. Never infer this confirmation.
5. Run `document.sh <id>` only after a `GO` or `ALPHA_GO` verdict and evidence
   confirmation. The resulting
   document must be development-ready: product thesis, target users, MVP boundaries,
   functional and non-functional requirements, architecture, data model, acceptance
   criteria, implementation sequence, risks, validation checklist, and a coding CLI handoff.
   For a deliberate exception,
   require the user to explicitly request `document.sh <id> --force`.
6. Use `outcome.sh` to record interviews, registrations, preorders, and whether
   the hypothesis was validated. This feedback is retained for score calibration.
7. On rejection run `reject.sh <id>` and take no further action. Keep useful
   successful-product research as a benchmark in the candidate history.
7. Use `candidates.sh` when the user asks what requires a decision or what is next,
   and `candidate.sh <id>` for the full evidence and current next action.
8. Run `collect.sh` first when testing a broad or unfamiliar topic.
9. Run `health.sh` when debugging configuration, Telegram delivery, model keys,
   or whether the daily timer is writing trend history.
8. Add recurring niches with `watch.sh`; inspect them with `watchlist.sh`.
9. Scheduled `daily.sh` and `weekly.sh` create candidates only. Never infer user
   approval from a high score or from a previous scan.
7. Use `trends.sh` to inspect recent daily/radar history before deciding
   whether a topic deserves deeper analysis.
8. Run `scan.sh` with a focused topic: category-level queries work best.
9. Use `plan.sh "<topic>"` or `plan.sh --idea-id <id>` to generate step-2
   implementation plans from already saved data without collecting new sources.
10. For developer-facing niches, keep `stackoverflow` enabled; it often finds
   clean API/integration/library gaps that Reddit and HN miss.
11. For consumer/mobile niches, add `appstore`; low-star reviews often expose
   pricing, UX, missing-feature, and subscription fatigue signals.
12. Read the generated report and check `Top Evidence` links before treating an
   idea as validated.
13. If the user speaks Russian, keep summaries, recommendations, and follow-up
   Paperclip context in Russian.
14. For Paperclip, paste or attach the report and create follow-up tasks:
   product spec, MVP roadmap, competitor table, landing page, or outreach queue.
15. Do not automate posting to Reddit or communities. Generate draft replies only
   after human review.
16. If old saved ideas are in English, run `translate-ideas.sh --limit 20`.

## Good Topics

- `teleprompter app`
- `self-hosted analytics`
- `open source figma`
- `email marketing tool`
- `notion alternative`
- `local first CRM`

Avoid very broad topics like `software` or very narrow version-specific queries.
