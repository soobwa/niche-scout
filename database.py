"""
SQLite database layer for niche-scout.
 Tables: raw_posts, ideas, watch_topics, trend_runs, project_candidates
"""

import aiosqlite
import hashlib
import json
import os
from config import DB_PATH, REDDIT_RETENTION_DAYS


async def init_db():
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS raw_posts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                source      TEXT NOT NULL,          -- reddit / hn / github
                external_id TEXT,                   -- original post id
                topic       TEXT NOT NULL,           -- search topic
                title       TEXT NOT NULL,
                body        TEXT,
                url         TEXT,
                score       INTEGER DEFAULT 0,       -- upvotes / points / stars
                category    TEXT,                    -- Pain / Fear / Need / Objection
                relevance   INTEGER DEFAULT 0,       -- product research usefulness 0-10
                created_at  TEXT DEFAULT (datetime('now'))
            )
        """)
        await _ensure_column(db, "raw_posts", "relevance", "INTEGER DEFAULT 0")
        await db.execute("DROP INDEX IF EXISTS idx_posts_source_id")
        await db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                idx_posts_source_id_topic ON raw_posts(source, external_id, topic)
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ideas (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                topic           TEXT NOT NULL,
                title           TEXT NOT NULL,
                type            TEXT,               -- revive_oss / improve_paid / new_niche / free_alternative
                summary         TEXT,
                pain_points     TEXT,               -- JSON list
                opportunity     TEXT,
                competitors     TEXT,               -- JSON list
                two_percent_edge TEXT,
                sources_count   INTEGER DEFAULT 0,
                score           INTEGER DEFAULT 0,  -- computed relevance score
                created_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await _ensure_column(db, "ideas", "fingerprint", "TEXT")
        await _ensure_column(db, "ideas", "evidence_quality", "TEXT")
        await _ensure_column(db, "ideas", "evidence_warnings", "TEXT")
        await db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                idx_ideas_topic_fingerprint ON ideas(topic, fingerprint)
            WHERE fingerprint IS NOT NULL AND fingerprint != ''
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS watch_topics (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                topic           TEXT NOT NULL UNIQUE,
                sources         TEXT,
                priority        INTEGER DEFAULT 5,
                cadence         TEXT DEFAULT 'daily',
                full_scan       INTEGER DEFAULT 0,
                active          INTEGER DEFAULT 1,
                last_scanned_at TEXT,
                created_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS trend_runs (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                topic           TEXT NOT NULL,
                run_type        TEXT NOT NULL,
                sources         TEXT,
                posts_collected INTEGER DEFAULT 0,
                new_posts       INTEGER DEFAULT 0,
                high_relevance  INTEGER DEFAULT 0,
                avg_relevance   REAL DEFAULT 0,
                top_keywords    TEXT,
                top_sources     TEXT,
                should_synthesize INTEGER DEFAULT 0,
                created_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await _ensure_column(db, "trend_runs", "source_health", "TEXT")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS project_candidates (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                topic           TEXT NOT NULL,
                status          TEXT NOT NULL DEFAULT 'pending',
                reason          TEXT,
                evidence        TEXT,
                trend_run_id    INTEGER,
                report_path     TEXT,
                idea_ids        TEXT,
                created_at      TEXT DEFAULT (datetime('now')),
                updated_at      TEXT DEFAULT (datetime('now')),
                decided_at      TEXT,
                evaluated_at    TEXT
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_project_candidates_status
            ON project_candidates(status, updated_at DESC)
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS opportunity_runs (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                topic           TEXT NOT NULL,
                fingerprint     TEXT NOT NULL,
                opportunity_key TEXT NOT NULL,
                signals_count   INTEGER DEFAULT 0,
                origins_count   INTEGER DEFAULT 0,
                new_signals     INTEGER DEFAULT 0,
                score           INTEGER DEFAULT 0,
                created_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS classification_retries (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                topic       TEXT NOT NULL,
                posts       TEXT NOT NULL,
                error       TEXT,
                status      TEXT DEFAULT 'pending',
                attempts    INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now')),
                updated_at  TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS repository_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                repo_key TEXT NOT NULL,
                full_name TEXT NOT NULL,
                url TEXT,
                description TEXT,
                stars INTEGER DEFAULT 0,
                forks INTEGER DEFAULT 0,
                open_issues INTEGER DEFAULT 0,
                created_at_remote TEXT,
                pushed_at TEXT,
                language TEXT,
                captured_at TEXT DEFAULT (datetime('now')),
                UNIQUE(platform, repo_key, captured_at)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS digital_products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                product_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                price_cents INTEGER DEFAULT 0,
                currency TEXT DEFAULT 'USD',
                package_path TEXT NOT NULL,
                manifest TEXT DEFAULT '{}',
                platform TEXT,
                external_id TEXT,
                external_url TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(candidate_id) REFERENCES project_candidates(id)
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_repository_snapshots_lookup
            ON repository_snapshots(platform, repo_key, captured_at DESC)
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS candidate_outcomes (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id    INTEGER NOT NULL,
                result          TEXT NOT NULL,
                interviews      INTEGER DEFAULT 0,
                registrations   INTEGER DEFAULT 0,
                preorders       INTEGER DEFAULT 0,
                notes           TEXT,
                created_at      TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(candidate_id) REFERENCES project_candidates(id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS discovery_hits (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint     TEXT NOT NULL UNIQUE,
                mode            TEXT NOT NULL,
                topic           TEXT NOT NULL,
                product         TEXT NOT NULL,
                score           INTEGER DEFAULT 0,
                payload         TEXT NOT NULL,
                notified_at     TEXT,
                created_at      TEXT DEFAULT (datetime('now')),
                updated_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS system_state (
                key             TEXT PRIMARY KEY,
                value           TEXT,
                updated_at      TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS project_lifecycle (
                candidate_id    INTEGER PRIMARY KEY,
                stage           TEXT NOT NULL DEFAULT 'discovered',
                project_path    TEXT,
                repository_url  TEXT,
                release_path    TEXT,
                metadata        TEXT DEFAULT '{}',
                created_at      TEXT DEFAULT (datetime('now')),
                updated_at      TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(candidate_id) REFERENCES project_candidates(id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS project_events (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id    INTEGER NOT NULL,
                event           TEXT NOT NULL,
                details         TEXT DEFAULT '{}',
                created_at      TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(candidate_id) REFERENCES project_candidates(id)
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_opportunity_runs_fingerprint
            ON opportunity_runs(fingerprint, created_at DESC)
        """)
        await _ensure_column(db, "project_candidates", "opportunity_key", "TEXT")
        await _ensure_column(db, "project_candidates", "opportunity_title", "TEXT")
        await _ensure_column(db, "project_candidates", "fingerprint", "TEXT")
        await _ensure_column(db, "project_candidates", "metrics", "TEXT")
        await _ensure_column(db, "project_candidates", "claims", "TEXT")
        await _ensure_column(db, "project_candidates", "score", "INTEGER DEFAULT 0")
        await _ensure_column(db, "project_candidates", "score_details", "TEXT")
        await _ensure_column(db, "project_candidates", "verdict", "TEXT")
        await _ensure_column(db, "project_candidates", "evaluation", "TEXT")
        await _ensure_column(db, "project_candidates", "documented_at", "TEXT")
        await _ensure_column(db, "project_candidates", "evidence_reviewed_at", "TEXT")
        await _ensure_column(db, "project_candidates", "evidence_review_notes", "TEXT")
        await db.execute(
            "DELETE FROM raw_posts WHERE source = 'reddit' "
            "AND created_at < datetime('now', ?)",
            (f"-{REDDIT_RETENTION_DAYS} days",),
        )
        await db.commit()


async def get_system_state(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT value FROM system_state WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return str(row[0]) if row else default


async def set_system_state(key: str, value: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO system_state(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')
        """, (key, value))
        await db.commit()


async def upsert_discovery_hit(hit: dict) -> tuple[int, bool]:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT id FROM discovery_hits WHERE fingerprint = ?", (hit["fingerprint"],)
        )
        row = await cursor.fetchone()
        payload = json.dumps(hit, ensure_ascii=False)
        if row:
            hit_id = int(row[0])
            await db.execute("""
                UPDATE discovery_hits SET score = MAX(score, ?), payload = ?,
                    updated_at = datetime('now') WHERE id = ?
            """, (int(hit.get("score") or 0), payload, hit_id))
            created = False
        else:
            cursor = await db.execute("""
                INSERT INTO discovery_hits(fingerprint, mode, topic, product, score, payload)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                hit["fingerprint"], hit["mode"], hit["topic"], hit["product"],
                int(hit.get("score") or 0), payload,
            ))
            hit_id, created = int(cursor.lastrowid), True
        await db.commit()
        return hit_id, created


async def get_discovery_hits(limit: int = 20, only_new: bool = False) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        where = "WHERE notified_at IS NULL" if only_new else ""
        cursor = await db.execute(f"""
            SELECT * FROM discovery_hits {where}
            ORDER BY score DESC, updated_at DESC LIMIT ?
        """, (limit,))
        rows = []
        for row in await cursor.fetchall():
            item = dict(row)
            item["payload"] = json.loads(item.get("payload") or "{}")
            rows.append(item)
        return rows


async def mark_discovery_notified(ids: list[int]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE discovery_hits SET notified_at = datetime('now') WHERE id IN ({placeholders})",
            ids,
        )
        await db.commit()


async def ensure_lifecycle(candidate_id: int, stage: str = "discovered") -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO project_lifecycle(candidate_id, stage) VALUES (?, ?)
        """, (candidate_id, stage))
        await db.commit()
    return await get_lifecycle(candidate_id)


async def get_lifecycle(candidate_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM project_lifecycle WHERE candidate_id = ?", (candidate_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return None
        item = dict(row)
        item["metadata"] = json.loads(item.get("metadata") or "{}")
        return item


async def update_lifecycle(
    candidate_id: int, stage: str, *, project_path: str | None = None,
    repository_url: str | None = None, release_path: str | None = None,
    details: dict | None = None,
) -> dict:
    await ensure_lifecycle(candidate_id)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE project_lifecycle
            SET stage = ?, project_path = COALESCE(?, project_path),
                repository_url = COALESCE(?, repository_url),
                release_path = COALESCE(?, release_path),
                metadata = ?, updated_at = datetime('now')
            WHERE candidate_id = ?
        """, (
            stage, project_path, repository_url, release_path,
            json.dumps(details or {}, ensure_ascii=False), candidate_id,
        ))
        await db.execute("""
            INSERT INTO project_events(candidate_id, event, details) VALUES (?, ?, ?)
        """, (candidate_id, f"stage:{stage}", json.dumps(details or {}, ensure_ascii=False)))
        await db.commit()
    return await get_lifecycle(candidate_id)


async def save_post(source: str, external_id: str, topic: str,
                    title: str, body: str, url: str,
                    score: int, category: str = None,
                    relevance: int = 0) -> int | None:
    """Insert a post. If it exists, refresh metadata but return None."""
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            cursor = await db.execute("""
                INSERT OR IGNORE INTO raw_posts
                    (source, external_id, topic, title, body, url, score, category, relevance)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (source, external_id, topic, title, body, url, score, category, relevance))
            inserted = cursor.rowcount > 0
            if not inserted:
                await db.execute("""
                    UPDATE raw_posts
                    SET
                        title = ?,
                        body = ?,
                        url = ?,
                        score = MAX(score, ?),
                        category = CASE
                            WHEN ? > relevance THEN ?
                            WHEN category IS NULL OR category = '' THEN ?
                            ELSE category
                        END,
                        relevance = MAX(relevance, ?)
                    WHERE source = ? AND external_id = ? AND lower(topic) = lower(?)
                """, (
                    title,
                    body,
                    url,
                    score,
                    relevance,
                    category,
                    category,
                    relevance,
                    source,
                    external_id,
                    topic,
                ))
            await db.commit()
            return cursor.lastrowid if inserted else None
        except Exception:
            return None


async def purge_reddit_data(*, all_data: bool = False) -> int:
    """Delete Reddit-derived rows on request or after the retention window."""
    async with aiosqlite.connect(DB_PATH) as db:
        if all_data:
            cursor = await db.execute("DELETE FROM raw_posts WHERE source = 'reddit'")
        else:
            cursor = await db.execute(
                "DELETE FROM raw_posts WHERE source = 'reddit' "
                "AND created_at < datetime('now', ?)",
                (f"-{REDDIT_RETENTION_DAYS} days",),
            )
        await db.commit()
        return max(0, cursor.rowcount)


async def get_post_id(source: str, external_id: str, topic: str) -> int | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id FROM raw_posts
            WHERE source = ? AND external_id = ? AND lower(topic) = lower(?)
            LIMIT 1
        """, (source, external_id, topic))
        row = await cursor.fetchone()
        return int(row[0]) if row else None


async def get_posts_for_topic(topic: str, limit: int = 200) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM raw_posts
            WHERE lower(topic) = lower(?)
            ORDER BY relevance DESC, score DESC
            LIMIT ?
        """, (topic, limit))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def save_idea(topic: str, title: str, idea_type: str,
                    summary: str, pain_points: list, opportunity: str,
                    competitors: list, two_percent_edge: str,
                    sources_count: int, score: int,
                    evidence_quality: str | None = None,
                    evidence_warnings: list | None = None) -> int:
    fingerprint = _idea_fingerprint(
        title=title,
        idea_type=idea_type,
        opportunity=opportunity,
        competitors=competitors,
        two_percent_edge=two_percent_edge,
    )
    async with aiosqlite.connect(DB_PATH) as db:
        existing = await db.execute("""
            SELECT id, score FROM ideas
            WHERE lower(topic) = lower(?) AND fingerprint = ?
            LIMIT 1
        """, (topic, fingerprint))
        row = await existing.fetchone()
        if row:
            idea_id, old_score = int(row[0]), int(row[1] or 0)
            if score > old_score:
                await db.execute("""
                    UPDATE ideas
                    SET score = ?, sources_count = MAX(sources_count, ?),
                        evidence_quality = COALESCE(?, evidence_quality),
                        evidence_warnings = COALESCE(?, evidence_warnings)
                    WHERE id = ?
                """, (
                    score,
                    sources_count,
                    evidence_quality,
                    json.dumps(evidence_warnings or [], ensure_ascii=False),
                    idea_id,
                ))
                await db.commit()
            return idea_id
        cursor = await db.execute("""
            INSERT INTO ideas
                (topic, title, type, summary, pain_points, opportunity,
                 competitors, two_percent_edge, sources_count, score,
                 fingerprint, evidence_quality, evidence_warnings)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            topic, title, idea_type, summary,
            json.dumps(pain_points, ensure_ascii=False),
            opportunity,
            json.dumps(competitors, ensure_ascii=False),
            two_percent_edge,
            sources_count, score,
            fingerprint,
            evidence_quality,
            json.dumps(evidence_warnings or [], ensure_ascii=False),
        ))
        await db.commit()
        return cursor.lastrowid


async def get_ideas(limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM ideas
            ORDER BY score DESC, created_at DESC
            LIMIT ?
        """, (limit,))
        rows = await cursor.fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["pain_points"] = json.loads(d["pain_points"] or "[]")
            d["competitors"] = json.loads(d["competitors"] or "[]")
            d["evidence_warnings"] = json.loads(d.get("evidence_warnings") or "[]")
            result.append(d)
        return result


async def get_ideas_for_topic(topic: str, limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM ideas
            WHERE lower(topic) = lower(?)
            ORDER BY score DESC, created_at DESC
            LIMIT ?
        """, (topic, limit))
        rows = await cursor.fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["pain_points"] = json.loads(d["pain_points"] or "[]")
            d["competitors"] = json.loads(d["competitors"] or "[]")
            d["evidence_warnings"] = json.loads(d.get("evidence_warnings") or "[]")
            result.append(d)
        return result


async def get_idea_by_id(idea_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM ideas WHERE id = ?", (idea_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        d["pain_points"] = json.loads(d["pain_points"] or "[]")
        d["competitors"] = json.loads(d["competitors"] or "[]")
        d["evidence_warnings"] = json.loads(d.get("evidence_warnings") or "[]")
        return d


async def update_idea(
    idea_id: int,
    *,
    title: str,
    summary: str,
    pain_points: list,
    opportunity: str,
    competitors: list,
    two_percent_edge: str,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE ideas
            SET title = ?,
                summary = ?,
                pain_points = ?,
                opportunity = ?,
                competitors = ?,
                two_percent_edge = ?
            WHERE id = ?
        """, (
            title,
            summary,
            json.dumps(pain_points, ensure_ascii=False),
            opportunity,
            json.dumps(competitors, ensure_ascii=False),
            two_percent_edge,
            idea_id,
        ))
        await db.commit()


def _idea_fingerprint(
    *,
    title: str,
    idea_type: str,
    opportunity: str,
    competitors: list,
    two_percent_edge: str,
) -> str:
    text = " ".join([
        str(title or ""),
        str(idea_type or ""),
        str(opportunity or ""),
        " ".join(str(item) for item in competitors or []),
        str(two_percent_edge or ""),
    ]).lower()
    words = [
        word
        for word in __import__("re").findall(r"[a-z0-9а-яё][a-z0-9а-яё_-]{2,}", text)
        if word not in {
            "the", "and", "for", "with", "that", "this", "users", "user",
            "tool", "tools", "product", "solution", "modern", "build",
            "для", "или", "это", "как", "что", "пользователи", "инструмент",
        }
    ]
    normalized = " ".join(sorted(set(words))[:40])
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


async def get_sources_for_topic(topic: str, limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT source, title, url, score, category
            FROM raw_posts
            WHERE lower(topic) = lower(?)
            ORDER BY relevance DESC, score DESC
            LIMIT ?
        """, (topic, limit))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def add_watch_topic(
    topic: str,
    sources: str | None,
    priority: int = 5,
    cadence: str = "daily",
    full_scan: bool = False,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO watch_topics(topic, sources, priority, cadence, full_scan, active)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(topic) DO UPDATE SET
                sources = excluded.sources,
                priority = excluded.priority,
                cadence = excluded.cadence,
                full_scan = excluded.full_scan,
                active = 1
        """, (topic, sources, priority, cadence, int(full_scan)))
        await db.commit()


async def remove_watch_topic(topic: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE watch_topics SET active = 0 WHERE lower(topic) = lower(?)",
            (topic,),
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_watch_topics(active_only: bool = True) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        where = "WHERE active = 1" if active_only else ""
        cursor = await db.execute(f"""
            SELECT * FROM watch_topics
            {where}
            ORDER BY priority DESC, topic ASC
        """)
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def touch_watch_topic(topic: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE watch_topics SET last_scanned_at = datetime('now')
            WHERE lower(topic) = lower(?)
        """, (topic,))
        await db.commit()


async def save_trend_run(
    topic: str,
    run_type: str,
    sources: str,
    posts_collected: int,
    new_posts: int,
    high_relevance: int,
    avg_relevance: float,
    top_keywords: list[str],
    top_sources: list[dict],
    should_synthesize: bool,
    source_health: dict | None = None,
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO trend_runs
                (topic, run_type, sources, posts_collected, new_posts, high_relevance,
                 avg_relevance, top_keywords, top_sources, should_synthesize, source_health)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            topic,
            run_type,
            sources,
            posts_collected,
            new_posts,
            high_relevance,
            avg_relevance,
            json.dumps(top_keywords, ensure_ascii=False),
            json.dumps(top_sources, ensure_ascii=False),
            int(should_synthesize),
            json.dumps(source_health or {}, ensure_ascii=False),
        ))
        await db.commit()
        return cursor.lastrowid


async def get_trend_runs(limit: int = 20) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM trend_runs
            ORDER BY created_at DESC
            LIMIT ?
        """, (limit,))
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["top_keywords"] = json.loads(item.get("top_keywords") or "[]")
            item["top_sources"] = json.loads(item.get("top_sources") or "[]")
            item["source_health"] = json.loads(item.get("source_health") or "{}")
            result.append(item)
        return result


async def save_opportunity_run(
    *, topic: str, fingerprint: str, opportunity_key: str,
    signals_count: int, origins_count: int, new_signals: int, score: int,
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO opportunity_runs(
                topic, fingerprint, opportunity_key, signals_count,
                origins_count, new_signals, score
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (topic, fingerprint, opportunity_key, signals_count,
              origins_count, new_signals, score))
        await db.commit()
        return int(cursor.lastrowid)


async def get_latest_opportunity_run(fingerprint: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM opportunity_runs
            WHERE fingerprint = ? ORDER BY created_at DESC, id DESC LIMIT 1
        """, (fingerprint,))
        row = await cursor.fetchone()
        return dict(row) if row else None


async def get_opportunity_window_stats(fingerprint: str) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN created_at >= datetime('now', '-7 days') THEN new_signals ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN created_at >= datetime('now', '-30 days') THEN new_signals ELSE 0 END), 0),
                COALESCE(MAX(score), 0)
            FROM opportunity_runs WHERE fingerprint = ?
        """, (fingerprint,))
        row = await cursor.fetchone()
        return {"new_7d": int(row[0]), "new_30d": int(row[1]), "peak_score_30d": int(row[2])}


async def get_outcome_adjustment(opportunity_key: str) -> int:
    """Small bounded feedback adjustment from real validation outcomes."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT
                COALESCE(SUM(CASE
                    WHEN o.result IN ('validated', 'launched') THEN 1
                    WHEN o.result = 'invalidated' THEN -1
                    ELSE 0 END), 0)
            FROM candidate_outcomes o
            JOIN project_candidates c ON c.id = o.candidate_id
            WHERE c.opportunity_key = ?
        """, (opportunity_key,))
        row = await cursor.fetchone()
        return max(-10, min(5, int(row[0] or 0) * 5))


async def save_classification_retry(topic: str, posts: list[dict], error: str) -> int:
    compact = [
        {
            "source": post.get("source"),
            "external_id": post.get("external_id"),
            "title": post.get("title"),
            "body": (post.get("body") or "")[:1000],
            "url": post.get("url"),
            "score": post.get("score", 0),
        }
        for post in posts
    ]
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO classification_retries(topic, posts, error)
            VALUES (?, ?, ?)
        """, (topic, json.dumps(compact, ensure_ascii=False), error[:1000]))
        await db.commit()
        return int(cursor.lastrowid)


async def get_pending_classification_retries(limit: int = 3) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM classification_retries
            WHERE status = 'pending'
            ORDER BY created_at ASC, id ASC
            LIMIT ?
        """, (max(1, int(limit)),))
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["posts"] = json.loads(item.get("posts") or "[]")
            result.append(item)
        return result


async def complete_classification_retry(
    retry_id: int, topic: str, posts: list[dict], labels: list[tuple[str, int]]
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        for post, (category, relevance) in zip(posts, labels):
            await db.execute("""
                UPDATE raw_posts SET category = ?, relevance = ?
                WHERE topic = ? AND source = ? AND external_id = ?
            """, (
                category, int(relevance), topic,
                post.get("source"), post.get("external_id"),
            ))
        await db.execute("""
            UPDATE classification_retries
            SET status = 'completed', attempts = attempts + 1,
                error = NULL, updated_at = datetime('now')
            WHERE id = ?
        """, (retry_id,))
        await db.commit()


async def fail_classification_retry(retry_id: int, error: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE classification_retries
            SET attempts = attempts + 1, error = ?, updated_at = datetime('now')
            WHERE id = ?
        """, (str(error)[:1000], retry_id))
        await db.commit()


async def save_repository_snapshot(repo: dict) -> dict | None:
    """Return the previous snapshot and persist the current repository state."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM repository_snapshots
            WHERE platform = ? AND repo_key = ?
            ORDER BY captured_at DESC, id DESC LIMIT 1
        """, (repo["platform"], repo["repo_key"]))
        previous = await cursor.fetchone()
        await db.execute("""
            INSERT INTO repository_snapshots(
                platform, repo_key, full_name, url, description, stars, forks,
                open_issues, created_at_remote, pushed_at, language
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            repo["platform"], repo["repo_key"], repo["full_name"], repo.get("url"),
            repo.get("description"), int(repo.get("stars") or 0), int(repo.get("forks") or 0),
            int(repo.get("open_issues") or 0), repo.get("created_at"), repo.get("pushed_at"),
            repo.get("language"),
        ))
        await db.commit()
        return dict(previous) if previous else None


async def save_digital_product(
    *, candidate_id: int, title: str, product_type: str, price_cents: int,
    currency: str, package_path: str, manifest: dict,
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO digital_products(
                candidate_id, title, product_type, price_cents, currency,
                package_path, manifest
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            candidate_id, title, product_type, price_cents, currency,
            package_path, json.dumps(manifest, ensure_ascii=False),
        ))
        await db.commit()
        return int(cursor.lastrowid)


async def get_digital_product(product_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM digital_products WHERE id = ?", (product_id,))
        row = await cursor.fetchone()
        if not row:
            return None
        item = dict(row)
        item["manifest"] = json.loads(item.get("manifest") or "{}")
        return item


async def mark_digital_product_platform(
    product_id: int, *, platform: str, external_id: str, external_url: str = ""
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE digital_products SET status = 'platform_draft', platform = ?,
                external_id = ?, external_url = ?, updated_at = datetime('now')
            WHERE id = ?
        """, (platform, external_id, external_url, product_id))
        await db.commit()


async def upsert_project_candidate(
    *, topic: str, reason: str, evidence: list[dict], trend_run_id: int,
    opportunity_key: str, opportunity_title: str, fingerprint: str,
    metrics: dict, claims: list[dict], score: int, score_details: dict,
) -> tuple[int | None, bool]:
    """Create one decision candidate per topic, or refresh the pending one."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT id FROM project_candidates
            WHERE fingerprint = ? AND status IN ('pending', 'approved')
            ORDER BY updated_at DESC LIMIT 1
        """, (fingerprint,))
        row = await cursor.fetchone()
        evidence_json = json.dumps(evidence, ensure_ascii=False)
        if row:
            candidate_id = int(row[0])
            await db.execute("""
                UPDATE project_candidates
                SET reason = ?, evidence = ?, trend_run_id = ?, metrics = ?, claims = ?,
                    score = ?, score_details = ?,
                    updated_at = datetime('now')
                WHERE id = ?
            """, (reason, evidence_json, trend_run_id, json.dumps(metrics),
                  json.dumps(claims, ensure_ascii=False), score,
                  json.dumps(score_details, ensure_ascii=False), candidate_id))
            created = False
        else:
            import product_pipeline
            semantic_cursor = await db.execute("""
                SELECT * FROM project_candidates
                WHERE status IN ('pending', 'approved', 'evaluated', 'documented')
                  AND lower(topic) = lower(?)
                ORDER BY updated_at DESC
            """, (topic,))
            incoming = {
                "topic": topic,
                "reason": reason,
                "evidence": evidence,
                "opportunity_title": opportunity_title,
                "score_details": score_details,
            }
            semantic_match = None
            for existing_row in await semantic_cursor.fetchall():
                existing = _decode_candidate(dict(existing_row))
                if product_pipeline.same_opportunity(existing, incoming):
                    semantic_match = existing
                    break
            if semantic_match:
                candidate_id = int(semantic_match["id"])
                merged = _merge_evidence(semantic_match.get("evidence") or [], evidence)
                await db.execute("""
                    UPDATE project_candidates
                    SET evidence = ?, updated_at = datetime('now')
                    WHERE id = ?
                """, (json.dumps(merged, ensure_ascii=False), candidate_id))
                await db.commit()
                return candidate_id, False
            recent = await db.execute("""
                SELECT id FROM project_candidates
                WHERE fingerprint = ?
                  AND status IN ('evaluated', 'rejected')
                  AND updated_at >= datetime('now', '-30 days')
                ORDER BY updated_at DESC LIMIT 1
            """, (fingerprint,))
            if await recent.fetchone():
                return None, False
            cursor = await db.execute("""
                INSERT INTO project_candidates(
                    topic, reason, evidence, trend_run_id, opportunity_key,
                    opportunity_title, fingerprint, metrics, claims, score, score_details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (topic, reason, evidence_json, trend_run_id, opportunity_key,
                  opportunity_title, fingerprint, json.dumps(metrics),
                  json.dumps(claims, ensure_ascii=False), score,
                  json.dumps(score_details, ensure_ascii=False)))
            candidate_id = int(cursor.lastrowid)
            created = True
        await db.commit()
        return candidate_id, created


def _merge_evidence(left: list[dict], right: list[dict]) -> list[dict]:
    merged = []
    seen = set()
    for item in left + right:
        key = str(item.get("url") or item.get("external_id") or item.get("title") or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            merged.append(item)
    return merged


async def get_project_candidates(status: str | None = None, limit: int = 20) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        where = "WHERE status = ?" if status else ""
        params = (status, limit) if status else (limit,)
        cursor = await db.execute(f"""
            SELECT * FROM project_candidates {where}
            ORDER BY updated_at DESC LIMIT ?
        """, params)
        rows = await cursor.fetchall()
        return [_decode_candidate(dict(row)) for row in rows]


async def get_project_candidate(candidate_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM project_candidates WHERE id = ?", (candidate_id,)
        )
        row = await cursor.fetchone()
        return _decode_candidate(dict(row)) if row else None


async def set_candidate_status(candidate_id: int, status: str) -> bool:
    if status not in {"pending", "approved", "rejected", "evaluated", "documented"}:
        raise ValueError(f"Unsupported candidate status: {status}")
    async with aiosqlite.connect(DB_PATH) as db:
        decided = "datetime('now')" if status in {"approved", "rejected"} else "decided_at"
        cursor = await db.execute(f"""
            UPDATE project_candidates
            SET status = ?, updated_at = datetime('now'), decided_at = {decided}
            WHERE id = ?
        """, (status, candidate_id))
        await db.commit()
        return cursor.rowcount > 0


async def confirm_candidate_evidence(candidate_id: int, notes: str = "") -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            UPDATE project_candidates
            SET evidence_reviewed_at = datetime('now'), evidence_review_notes = ?,
                updated_at = datetime('now')
            WHERE id = ? AND status IN ('evaluated', 'documented')
        """, (notes, candidate_id))
        await db.commit()
        return cursor.rowcount > 0


async def merge_candidate_evidence(target_id: int, duplicate_id: int) -> bool:
    """Merge unique evidence into the canonical candidate and reject the duplicate."""
    if target_id == duplicate_id:
        raise ValueError("Candidate cannot be merged into itself")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, evidence, reason FROM project_candidates WHERE id IN (?, ?)",
            (target_id, duplicate_id),
        )
        rows = {int(row["id"]): dict(row) for row in await cursor.fetchall()}
        if target_id not in rows or duplicate_id not in rows:
            return False

        target_evidence = json.loads(rows[target_id]["evidence"] or "[]")
        duplicate_evidence = json.loads(rows[duplicate_id]["evidence"] or "[]")
        merged = _merge_evidence(target_evidence, duplicate_evidence)

        duplicate_reason = str(rows[duplicate_id]["reason"] or "").strip()
        marker = f"Дубликат кандидата #{target_id}; evidence объединены."
        reason = f"{duplicate_reason} {marker}".strip()
        await db.execute("""
            UPDATE project_candidates
            SET evidence = ?, updated_at = datetime('now')
            WHERE id = ?
        """, (json.dumps(merged, ensure_ascii=False), target_id))
        await db.execute("""
            UPDATE project_candidates
            SET status = 'rejected', reason = ?, decided_at = datetime('now'),
                updated_at = datetime('now')
            WHERE id = ?
        """, (reason, duplicate_id))
        await db.commit()
        return True


async def mark_candidate_evaluated(
    candidate_id: int, *, report_path: str, idea_ids: list[int]
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE project_candidates
            SET status = 'evaluated', report_path = ?, idea_ids = ?,
                evaluated_at = datetime('now'), updated_at = datetime('now')
            WHERE id = ?
        """, (report_path, json.dumps(idea_ids), candidate_id))
        await db.commit()


async def save_candidate_evaluation(candidate_id: int, evaluation: dict, report_path: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE project_candidates
            SET status = 'evaluated', verdict = ?, evaluation = ?, report_path = ?,
                evaluated_at = datetime('now'), updated_at = datetime('now')
            WHERE id = ?
        """, (evaluation.get("verdict"), json.dumps(evaluation, ensure_ascii=False),
              report_path, candidate_id))
        await db.commit()


async def upgrade_candidate_opportunity(candidate_id: int, opportunity: dict) -> None:
    """Backfill an old topic-level candidate with opportunity-level evidence."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE project_candidates
            SET opportunity_key = ?, opportunity_title = ?, fingerprint = ?,
                evidence = ?, metrics = ?, claims = ?, score = ?, score_details = ?,
                updated_at = datetime('now')
            WHERE id = ?
        """, (
            opportunity.get("key"), opportunity.get("title"), opportunity.get("fingerprint"),
            json.dumps(opportunity.get("evidence") or [], ensure_ascii=False),
            json.dumps(opportunity.get("metrics") or {}, ensure_ascii=False),
            json.dumps(opportunity.get("claims") or [], ensure_ascii=False),
            int(opportunity.get("score") or 0),
            json.dumps({
                "components": opportunity.get("score_components") or {},
                "penalties": opportunity.get("score_penalties") or [],
            }, ensure_ascii=False),
            candidate_id,
        ))
        await db.commit()


async def mark_candidate_documented(
    candidate_id: int, *, report_path: str, idea_ids: list[int]
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE project_candidates
            SET status = 'documented', report_path = ?, idea_ids = ?,
                documented_at = datetime('now'), updated_at = datetime('now')
            WHERE id = ?
        """, (report_path, json.dumps(idea_ids), candidate_id))
        await db.commit()


async def save_candidate_outcome(
    candidate_id: int, *, result: str, interviews: int = 0,
    registrations: int = 0, preorders: int = 0, notes: str = "",
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO candidate_outcomes(
                candidate_id, result, interviews, registrations, preorders, notes
            ) VALUES (?, ?, ?, ?, ?, ?)
        """, (candidate_id, result, interviews, registrations, preorders, notes))
        await db.commit()
        return int(cursor.lastrowid)


async def get_candidate_outcomes(candidate_id: int) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT * FROM candidate_outcomes
            WHERE candidate_id = ? ORDER BY created_at DESC, id DESC
        """, (candidate_id,))
        return [dict(row) for row in await cursor.fetchall()]


def _decode_candidate(item: dict) -> dict:
    item["evidence"] = json.loads(item.get("evidence") or "[]")
    item["idea_ids"] = json.loads(item.get("idea_ids") or "[]")
    item["metrics"] = json.loads(item.get("metrics") or "{}")
    item["claims"] = json.loads(item.get("claims") or "[]")
    item["score_details"] = json.loads(item.get("score_details") or "{}")
    item["evaluation"] = json.loads(item.get("evaluation") or "{}")
    return item


async def _ensure_column(db: aiosqlite.Connection, table: str, column: str, ddl: str) -> None:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    rows = await cursor.fetchall()
    existing = {row[1] for row in rows}
    if column not in existing:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
