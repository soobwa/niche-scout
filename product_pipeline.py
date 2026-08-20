"""Product discovery rotation, lifecycle rules, and release package generation."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse


DISCOVERY_TOPICS = [
    "AI meeting notes", "appointment scheduling", "browser automation",
    "client reporting", "creator analytics", "customer feedback",
    "customer support inbox", "email marketing", "expense tracking",
    "field service software", "form builder", "inventory management",
    "invoice automation", "knowledge base", "local first CRM",
    "newsletter platform", "no-code database",
    "open source design tool", "password manager", "podcast editing",
    "proposal software", "recruiting workflow", "screen recording",
    "self-hosted analytics", "social media scheduler", "survey tool",
    "team wiki", "teleprompter", "time tracking", "video captioning",
    "website monitoring", "workflow automation", "writing assistant",
    "YouTube productivity",
]

DISCOVERY_LANES = {
    "demand-gap": "Новый подтверждённый спрос без нормального решения",
    "near-miss": "Недооценённый или почти взлетевший продукт",
    "winners": "Успешный продукт с повторяющимся незакрытым разрывом",
}

STAGES = (
    "discovered", "approved", "validated", "building", "beta",
    "release_ready", "published", "promoting", "archived", "rejected",
)

TRANSITIONS = {
    "discovered": {"approved", "rejected"},
    "approved": {"validated", "rejected"},
    "validated": {"building", "archived"},
    "building": {"beta", "archived"},
    "beta": {"release_ready", "building", "archived"},
    "release_ready": {"published", "beta", "archived"},
    "published": {"promoting", "archived"},
    "promoting": {"archived"},
    "archived": set(),
    "rejected": set(),
}


def rotate_topics(cursor: int, count: int) -> tuple[list[str], int]:
    count = max(1, min(count, len(DISCOVERY_TOPICS)))
    cursor = cursor % len(DISCOVERY_TOPICS)
    selected = [
        DISCOVERY_TOPICS[(cursor + offset) % len(DISCOVERY_TOPICS)]
        for offset in range(count)
    ]
    return selected, (cursor + count) % len(DISCOVERY_TOPICS)


def fingerprint(mode: str, topic: str, product: str) -> str:
    # A product can surface through several rotating topics. Its identity must
    # remain stable or the same repository becomes a new candidate every day.
    raw = "|".join((mode.lower(), product.strip().lower()))
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


OPPORTUNITY_TERMS = {
    "api", "automation", "backup", "collaboration", "control", "dashboard",
    "export", "import", "integration", "offline", "privacy", "remote",
    "reliability", "retry", "self-hosted", "sync", "webhook",
}


def same_opportunity(left: dict, right: dict) -> bool:
    """Detect one product opportunity expressed through different discovery lanes."""
    if _normalized_topic(left.get("topic")) != _normalized_topic(right.get("topic")):
        return False
    left_terms = _opportunity_terms(left)
    right_terms = _opportunity_terms(right)
    shared_terms = left_terms & right_terms
    if not shared_terms:
        return False
    left_origins = _evidence_products(left.get("evidence") or [])
    right_origins = _evidence_products(right.get("evidence") or [])
    if left_origins & right_origins:
        return True
    union = left_terms | right_terms
    return len(shared_terms) >= 2 and len(shared_terms) / max(1, len(union)) >= 0.5


def _normalized_topic(value) -> str:
    return re.sub(r"[^a-z0-9а-яё]+", " ", str(value or "").lower()).strip()


def _opportunity_terms(candidate: dict) -> set[str]:
    details = candidate.get("score_details") or {}
    text = " ".join([
        str(candidate.get("opportunity_title") or ""),
        str(candidate.get("reason") or ""),
        str(details.get("feature_edge") or ""),
        str(details.get("segment_wedge") or ""),
    ]).lower()
    return {term for term in OPPORTUNITY_TERMS if term in text}


def _evidence_products(evidence: list[dict]) -> set[str]:
    products = set()
    for item in evidence:
        parsed = urlparse(str(item.get("url") or ""))
        parts = [part.lower() for part in parsed.path.split("/") if part]
        if parsed.netloc.lower() == "github.com" and len(parts) >= 2:
            products.add(f"github:{parts[0]}/{parts[1]}")
        elif parsed.netloc:
            products.add(f"host:{parsed.netloc.lower()}")
    return products


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())


def release_package(candidate: dict, project_path: str, output_root: Path) -> dict:
    project = Path(project_path).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f"Project directory not found: {project}")
    candidate_id = int(candidate["id"])
    slug = _slug(candidate.get("opportunity_title") or candidate.get("topic") or f"candidate-{candidate_id}")
    target = output_root / f"{slug}-candidate-{candidate_id}"
    target.mkdir(parents=True, exist_ok=True)

    title = candidate.get("opportunity_title") or candidate.get("topic") or slug
    reason = candidate.get("reason") or "Product opportunity supported by public demand signals."
    evidence = candidate.get("evidence") or []
    metrics = candidate.get("metrics") or {}
    edge = next(
        (claim.get("claim") for claim in candidate.get("claims") or [] if isinstance(claim, dict)),
        "A narrower workflow with simpler remote control.",
    )
    source_lines = "\n".join(
        f"- [{item.get('title') or item.get('url')}]({item.get('url')})"
        for item in evidence[:8] if item.get("url")
    ) or "- Add verified evidence links before publication."

    artifact_names = [
        "README_DRAFT.md", "RELEASE_CHECKLIST.md", "PRODUCT_HUNT_DRAFT.md",
        "COMMUNITY_OUTREACH_DRAFT.md", "DEVTO_HN_DRAFT.md",
        "VALIDATION_SCORECARD.md", "release.json",
    ]
    files = {
        "README_DRAFT.md": f"""# {title}

{reason}

## Problem

Users have a repeated workflow problem that existing products leave unresolved.

## Product

Describe the current working product in 2-3 concrete sentences. Do not publish
claims that are not demonstrated by the repository or live beta.

## Differentiation

{edge}

## Evidence

{source_lines}

## Status

Private beta. Feedback and reproducible issues are welcome.

## Local development

Add exact installation and run commands from `{project}` before publication.
""",
        "RELEASE_CHECKLIST.md": f"""# Release Checklist: {title}

- [ ] Candidate has a GO/ALPHA_GO validation report
- [ ] License selected and third-party licenses reviewed
- [ ] Secrets, local data, certificates and credentials excluded
- [ ] Fresh install tested from README
- [ ] Automated tests pass
- [ ] Product screenshots contain no private data
- [ ] Security and abuse boundaries documented
- [ ] Public roadmap has only validated scope
- [ ] Domain and trusted TLS configured
- [ ] Analytics and feedback collection disclosed
- [ ] GitHub repository publication explicitly approved
- [ ] Launch posts reviewed by a human
""",
        "PRODUCT_HUNT_DRAFT.md": f"""# Product Hunt Draft

## Name
{title}

## Tagline
A focused tool for the workflow validated by real user requests.

## First comment
We built {title} after reviewing public requests and unresolved product issues.
The beta focuses on one job: {edge.lower()} We are looking for practitioners
who can test it in a real workflow and report what blocks repeat use.

## Required before posting
- Replace generic wording with demonstrated functionality.
- Add a public URL, 3 screenshots and a short demo.
- Disclose beta limitations.
""",
        "COMMUNITY_OUTREACH_DRAFT.md": f"""# Community Outreach Draft

## Direct message to an evidence contributor

Hi. I found your public request while researching {candidate.get('topic')}.
We built a narrow beta that attempts to solve the same workflow. I am not asking
you to promote it; would you be willing to test one real use case and tell us
where it fails? I can send a private room and a short test checklist.

## Community post

Title: Built a small beta for [specific workflow] — looking for critical testers

Body:
I reviewed repeated public requests around {candidate.get('topic')} and built a
working beta focused on {edge.lower()} This is not a finished launch. I am
looking for people who already use this workflow and can identify blockers.
Include screenshots, limitations, source/license disclosure and a feedback link.

Do not mass-post. Adapt the message to each community and follow its rules.
""",
        "DEVTO_HN_DRAFT.md": f"""# Build Story Draft

## Working title
From public product requests to a testable beta: building {title}

## Outline
1. The repeated problem and evidence
2. Why existing approaches stalled
3. The deliberately narrow product decision
4. What the beta can demonstrate today
5. What failed during testing
6. Metrics that determine whether development continues

Avoid presenting generated market analysis as fact. Link primary evidence and
separate observations from hypotheses.
""",
        "VALIDATION_SCORECARD.md": _scorecard(title, metrics),
        "release.json": json.dumps({
            "candidate_id": candidate_id,
            "title": title,
            "topic": candidate.get("topic"),
            "project_path": str(project),
            "stage": "release_ready",
            "generated_at": datetime.now(UTC).isoformat(),
            "artifacts": artifact_names,
        }, ensure_ascii=False, indent=2),
    }
    for name, content in files.items():
        (target / name).write_text(content.rstrip() + "\n", encoding="utf-8")
    return {"path": str(target), "files": sorted(files)}


def _scorecard(title: str, metrics: dict) -> str:
    return f"""# Validation Scorecard: {title}

## Current evidence

- Pain: {metrics.get('pain_score', 0)}/10
- Demand: {metrics.get('demand_score', 0)}/10
- Switching: {metrics.get('switching_score', 0)}/10
- Payment: {metrics.get('payment_score', 0)}/10
- Buildability: {metrics.get('buildability_score', 0)}/10

## Beta gates

- [ ] 10 relevant testers invited
- [ ] 8 complete first use without developer help
- [ ] 6 use it in a real workflow
- [ ] 4 request repeat access
- [ ] 3 confirm the primary differentiator matters
- [ ] 2 state a non-zero acceptable price
- [ ] Critical failure rate below 10%

Move to public release only when the measured result, not enthusiasm, clears the gate.
"""


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:60] or "project"
