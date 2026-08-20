# Privacy Policy

Last updated: August 21, 2026

Niche Scout is an open-source, operator-run product research tool. It has no
public user accounts and does not collect passwords, private messages, email
addresses, precise location, advertising identifiers, or payment information.

## Public source data

The tool processes limited public metadata from configured sources: content ID,
title, short body excerpt, canonical URL, public engagement count, source name,
research topic, local category, and relevance score. It does not attempt to
identify authors, build user profiles, infer sensitive traits, or join public
content to off-platform identities.

## Reddit-specific safeguards

Reddit access is disabled by default and cannot run without explicit approval,
OAuth credentials, and an allowlist of approved subreddits. Niche Scout reads
recent public posts only. It does not read profiles, comments, private messages,
moderator data, votes by individual users, or deleted/private content. Reddit
content is classified locally and is never sent to a third-party LLM.

Reddit-derived rows are retained for no more than 30 days. The operator can
delete all Reddit-derived rows immediately with:

```bash
python niche_scout_cli.py purge-reddit --all
```

Access revocation or termination requires immediately disabling the collector
and deleting all Reddit-derived rows.

## Purpose and disclosure

Data is used only to identify aggregate product problems and maintenance gaps.
Raw source data is not sold, licensed, used for advertising profiles, or used to
train machine-learning models. Generated reports are private operator artifacts
unless manually reviewed and deliberately published.

## Security and requests

Credentials are stored outside the repository. Local databases and reports are
excluded from version control. To request deletion or ask a privacy question,
contact `eeweb.ru@gmail.com` and include the relevant canonical URL or content ID.

