# Reddit Data Access Reconsideration Request

Use this text as a reply to the existing support case. Do not submit duplicate
applications or represent the use case as purely non-commercial.

## Subject

Request for reconsideration with public source code and reduced data scope - Niche Scout

## Message

Hello Reddit Data Team,

Thank you for reviewing my earlier request. I am asking whether you can
reconsider the same use case based on a substantially reduced and now publicly
documented implementation. This is a follow-up to the existing request, not an
attempt to circumvent the prior decision.

Project source: https://github.com/soobwa/niche-scout

Privacy policy:
https://github.com/soobwa/niche-scout/blob/main/PRIVACY.md

Reddit-specific data-use specification:
https://github.com/soobwa/niche-scout/blob/main/docs/REDDIT_DATA_USE.md

Niche Scout is an operator-run product research assistant. It detects aggregate
patterns in public discussions, such as recurring software reliability issues,
feature requests, pricing objections, and requests for alternatives. Findings
may inform later commercial product decisions. Reddit data itself is not sold,
licensed, displayed as a data feed, used for advertising, or used to train or
fine-tune a model. I understand that this potential commercial use may require
explicit written approval and a separate agreement, and I am asking you to
direct me to that process if standard Data API access is not appropriate.

The Reddit integration is currently disabled and has not been used following
the denial. It cannot run unless explicit approval is recorded in configuration,
OAuth credentials are present, and an exact subreddit allowlist is configured.

Requested initial communities:

- r/SaaS
- r/selfhosted
- r/opensource
- r/SideProject

Requested access is read-only search of public submissions from the previous
month. Per result, the application needs only the post ID, title, up to 800
characters of self-text, canonical permalink, and aggregate post score. It does
not request usernames, profiles, comments, private messages, moderator data,
individual votes, deleted/private content, posting, commenting, voting, direct
messaging, or account automation.

Safeguards now enforced in code:

- OAuth/PRAW only; no RSS fallback, scraping, proxies, browser automation, or
  third-party archives.
- No r/all search; only communities explicitly approved by Reddit.
- Three bounded search templates per approved subreddit, up to 25 results each.
- Reddit content is classified locally and is never sent to a third-party LLM.
- Reddit-derived content cannot trigger automated product candidates and is not
  included in LLM synthesis prompts.
- No user profiling, sensitive-trait inference, identity matching, or automated
  outreach.
- Maximum retention is 30 days, with an immediate full-deletion command.
- Local databases, reports, and credentials are excluded from the repository.

What is missing from Devvit: this is a private, external, read-only operator
workflow that compares aggregate software-demand signals from four explicitly
listed communities with GitHub, GitLab, package registries, App Store, Hacker
News, and Stack Overflow. It does not create an on-Reddit experience, custom
post, game, or moderation function. Devvit installation-scoped access does not
provide the external multi-source workflow. If Reddit requires this feature to
be redesigned for Devvit despite those constraints, I will keep the external
collector disabled.

Reddit account name: soobwa

The application does not currently operate a separate bot username and will not
perform actions on Reddit.

Please let me know whether this reduced scope can be approved, whether a
commercial data agreement is required, or whether the use case is not eligible.

Thank you.

