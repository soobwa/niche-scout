# Reddit Data Use and Access Scope

## Status

Reddit integration is disabled. This repository does not claim approved access.
It may be enabled only after Reddit grants explicit written approval for the
described use case and scope.

## Purpose

Niche Scout is an operator-run product research assistant. It detects aggregate
patterns such as recurring feature requests, reliability complaints, pricing
objections, and requests for alternatives. Findings may inform later commercial
product decisions, so the access request must be reviewed under Reddit's rules
for commercial use. The application does not sell or expose Reddit data itself.

## Requested communities

Initial requested scope:

- `r/SaaS`
- `r/selfhosted`
- `r/opensource`
- `r/SideProject`

The runtime allowlist must exactly match the communities Reddit approves. The
collector cannot search `r/all` or communities absent from that allowlist.

## Data and actions requested

Read-only search of public posts created within the previous month:

- Reddit post ID
- title
- up to 800 characters of self-text
- canonical permalink
- aggregate post score

No usernames, profiles, comments, private messages, individual votes, moderator
data, posting, commenting, voting, messaging, or account automation are needed.

## Processing

- Reddit text is classified locally with deterministic keyword rules.
- Reddit title and body are never included in third-party LLM requests.
- No Reddit-derived title, body, URL, category, or aggregate is included in an
  LLM synthesis prompt.
- The tool does not train or fine-tune any model.
- The tool does not infer sensitive user characteristics or track users.
- The tool does not contact Redditors or automate engagement.

## Retention and deletion

Reddit-derived rows are stored in a private local SQLite database for at most 30
days and are not committed to Git. Expired rows can be purged automatically; all
rows can be deleted immediately using `purge-reddit --all`. If approval is
revoked, the operator will disable access and delete all Reddit-derived rows.

## Rate and access controls

- OAuth/PRAW only after approval
- descriptive, stable user agent
- three bounded query templates per approved subreddit
- maximum 25 results per query
- platform rate limits are respected
- no RSS fallback, scraping, proxy rotation, browser automation, Pushshift, or
  attempts to circumvent access controls

## Contact

Operator: `soobwa`  
Contact: `eeweb.ru@gmail.com`
