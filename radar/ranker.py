"""Rank scored articles and fill 11 exploit / 7 explore / 2 random slots."""

from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timezone
from typing import Any

from radar import load_config
from radar.db import rank_pool

UTC = timezone.utc

FRESHNESS_TIERS = ("news", "evergreen")
DEFAULT_FRESHNESS = "evergreen"
# Fallbacks when neither the tier nor legacy top-level keys are configured.
BUILTIN_DECAY = {
    "news": (24.0, 1.6),
    "evergreen": (168.0, 0.35),
}


def resolve_freshness(ranker: dict[str, Any], freshness: str | None) -> str:
    """Map a source's freshness tag to a known tier; unknown/missing -> default tier."""
    cfg_fresh = ranker.get("freshness") or {}
    default = str(cfg_fresh.get("default") or DEFAULT_FRESHNESS).strip().lower()
    if default not in FRESHNESS_TIERS:
        default = DEFAULT_FRESHNESS
    tier = str(freshness or "").strip().lower()
    return tier if tier in FRESHNESS_TIERS else default


def decay_params(ranker: dict[str, Any], freshness: str | None) -> tuple[float, float]:
    """Return (hours_offset, recency_exp) for the source's freshness tier.

    Order: ranker.freshness.<tier> -> legacy ranker.hours_offset/recency_exp -> builtin.
    """
    tier = resolve_freshness(ranker, freshness)
    cfg_fresh = ranker.get("freshness") or {}
    tier_cfg = cfg_fresh.get(tier) if isinstance(cfg_fresh.get(tier), dict) else {}
    builtin_offset, builtin_exp = BUILTIN_DECAY[tier]
    offset = tier_cfg.get("hours_offset", ranker.get("hours_offset", builtin_offset))
    exp = tier_cfg.get("recency_exp", ranker.get("recency_exp", builtin_exp))
    return float(offset), float(exp)


def hours_since_seen(first_seen_at: str, now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    raw = (first_seen_at or "").replace("Z", "+00:00")
    try:
        seen = datetime.fromisoformat(raw)
    except ValueError:
        return 0.0
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    delta = (now - seen.astimezone(UTC)).total_seconds() / 3600.0
    return max(0.0, delta)


def final_score(
    ai_base_score: float,
    health_score: float,
    hours: float,
    *,
    health_base: float = 0.8,
    health_coef: float = 0.02,
    hours_offset: float = 2.0,
    recency_exp: float = 1.3,
) -> float:
    """final = ai * (health_base + health_coef * health) / ((hours + offset) / offset) ** exp

    The recency multiplier is normalized: at hours=0 every tier divides by 1.0.
    """
    numerator = float(ai_base_score) * (health_base + health_coef * float(health_score))
    if hours_offset <= 0:
        raise ValueError("hours_offset must be > 0 for normalized recency decay")
    denom = ((float(hours) + hours_offset) / hours_offset) ** recency_exp
    if denom <= 0:
        return 0.0
    return numerator / denom


def _as_candidate(row: sqlite3.Row, cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    ranker = cfg["ranker"]
    hours = hours_since_seen(row["first_seen_at"], now=now)
    source_freshness = row["freshness"] if "freshness" in row.keys() else None
    freshness = resolve_freshness(ranker, source_freshness)
    hours_offset, recency_exp = decay_params(ranker, freshness)
    score = final_score(
        float(row["ai_base_score"]),
        float(row["health_score"]),
        hours,
        health_base=float(ranker["health_base"]),
        health_coef=float(ranker["health_coef"]),
        hours_offset=hours_offset,
        recency_exp=recency_exp,
    )
    return {
        "article_id": int(row["article_id"]),
        "is_core": bool(row["is_core"]),
        "ai_base_score": float(row["ai_base_score"]),
        "health_score": float(row["health_score"]),
        "hours_since_seen": hours,
        "final_score": score,
        "title": row["title"],
        "angle": row["angle"],
        "summary": row["summary"] if "summary" in row.keys() else None,
        "fact_certainty": row["fact_certainty"] if "fact_certainty" in row.keys() else None,
        "source_id": row["source_id"],
        "category": row["category"],
        "freshness": freshness,
        "row": row,
        "slot": None,
    }


def allocate_slots(
    candidates: list[dict[str, Any]],
    *,
    exploit_n: int = 11,
    explore_n: int = 7,
    random_n: int = 2,
    min_score: float = 6.5,
    random_floor: float = 6.0,
    max_items: int = 20,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    rng = rng or random.Random()
    selected: list[dict[str, Any]] = []
    used: set[int] = set()

    exploit_pool = sorted(
        [
            c
            for c in candidates
            if c["is_core"] and c["ai_base_score"] >= min_score
        ],
        key=lambda c: (-c["final_score"], c["article_id"]),
    )
    for item in exploit_pool[:exploit_n]:
        picked = dict(item)
        picked["slot"] = "exploit"
        selected.append(picked)
        used.add(picked["article_id"])

    explore_pool = sorted(
        [
            c
            for c in candidates
            if (not c["is_core"])
            and c["ai_base_score"] >= min_score
            and c["article_id"] not in used
        ],
        key=lambda c: (-c["final_score"], c["article_id"]),
    )
    for item in explore_pool[:explore_n]:
        picked = dict(item)
        picked["slot"] = "explore"
        selected.append(picked)
        used.add(picked["article_id"])

    random_pool = [
        c
        for c in candidates
        if c["article_id"] not in used and c["ai_base_score"] >= random_floor
    ]
    rng.shuffle(random_pool)
    for item in random_pool[:random_n]:
        picked = dict(item)
        picked["slot"] = "random"
        selected.append(picked)
        used.add(picked["article_id"])

    return selected[:max_items]


def select(
    conn: sqlite3.Connection,
    cfg: dict | None = None,
    rng: random.Random | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    cfg = cfg or load_config()
    ranker = cfg["ranker"]
    now = now or datetime.now(UTC)
    pool = rank_pool(conn, min_score=0.0)
    candidates = [_as_candidate(row, cfg, now) for row in pool]
    slots = ranker["slots"]
    selected = allocate_slots(
        candidates,
        exploit_n=int(slots["exploit"]),
        explore_n=int(slots["explore"]),
        random_n=int(slots["random"]),
        min_score=float(ranker["min_score"]),
        random_floor=float(ranker["random_floor"]),
        max_items=int(ranker["max_items"]),
        rng=rng,
    )
    counts = {"exploit": 0, "explore": 0, "random": 0}
    for item in selected:
        counts[item["slot"]] += 1
    print(
        f"[rank] selected={len(selected)} "
        f"exploit={counts['exploit']} explore={counts['explore']} random={counts['random']}"
    )
    return selected
