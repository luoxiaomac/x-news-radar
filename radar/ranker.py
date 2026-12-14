"""Rank scored articles and fill 11 exploit / 7 explore / 2 random slots."""

from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timezone
from typing import Any

from radar import load_config, normalize_track
from radar.db import feedback_stats, rank_pool

UTC = timezone.utc

FRESHNESS_TIERS = ("breaking", "news", "evergreen")
DEFAULT_FRESHNESS = "evergreen"
# Fallbacks when neither the tier nor legacy top-level keys are configured.
BUILTIN_DECAY = {
    "breaking": (4.0, 2.2),
    "news": (24.0, 1.6),  # legacy alias; prefer breaking when track is available
    "evergreen": (168.0, 0.35),
}


def resolve_freshness(
    ranker: dict[str, Any],
    freshness: str | None,
    track: str | None = None,
) -> str:
    """Map track/freshness onto a decay tier.

    - If `track` is set, prefer it (breaking|evergreen); freshness=news == breaking.
    - If only `freshness` is set and it names a configured tier (news/breaking/evergreen),
      keep that tier so legacy config keys and unit tests still work.
    """
    cfg_fresh = ranker.get("freshness") or {}
    default = str(cfg_fresh.get("default") or DEFAULT_FRESHNESS).strip().lower()
    if default not in FRESHNESS_TIERS:
        default = DEFAULT_FRESHNESS

    if track is not None and str(track).strip() != "":
        resolved = normalize_track(track, freshness)
        if resolved == "breaking":
            return "breaking" if isinstance(cfg_fresh.get("breaking"), dict) else "news"
        return "evergreen"

    tier = str(freshness or "").strip().lower()
    if tier in FRESHNESS_TIERS and (
        isinstance(cfg_fresh.get(tier), dict) or tier in BUILTIN_DECAY
    ):
        return tier
    if tier in {"news", "breaking"}:
        return "breaking" if isinstance(cfg_fresh.get("breaking"), dict) else "news"
    if tier == "evergreen":
        return "evergreen"
    return default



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


def max_age_hours(ranker: dict[str, Any], freshness: str | None) -> float | None:
    """Return max age in hours for a freshness tier, or None if unbounded."""
    tier = resolve_freshness(ranker, freshness)
    cfg_fresh = ranker.get("freshness") or {}
    tier_cfg = cfg_fresh.get(tier) if isinstance(cfg_fresh.get(tier), dict) else {}
    raw_days = tier_cfg.get("max_age_days")
    if raw_days is None:
        return None
    days = float(raw_days)
    if days <= 0:
        return None
    return days * 24.0


def _parse_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    raw = str(ts).strip().replace("Z", "+00:00")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def hours_since_seen(first_seen_at: str, now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    seen = _parse_utc(first_seen_at)
    if seen is None:
        return 0.0
    delta = (now - seen).total_seconds() / 3600.0
    return max(0.0, delta)


def effective_age_hours(
    published_at: str | None,
    first_seen_at: str,
    now: datetime | None = None,
) -> float:
    """Prefer published_at when present and not in the future; never younger than seen age."""
    now = now or datetime.now(UTC)
    seen_h = hours_since_seen(first_seen_at, now=now)
    pub = _parse_utc(published_at)
    if pub is None or pub > now:
        return seen_h
    pub_h = max(0.0, (now - pub).total_seconds() / 3600.0)
    return max(seen_h, pub_h)


def _bucket_affinity(bucket: dict[str, int] | None, *, prior: float) -> float:
    if not bucket:
        return 0.0
    pos = (
        4.0 * bucket.get("x_hits", 0)
        + 2.0 * bucket.get("used", 0)
        + 1.0 * bucket.get("good", 0)
    )
    neg = 3.0 * bucket.get("muted", 0) + 2.0 * bucket.get("garbage", 0)
    if pos == 0.0 and neg == 0.0:
        return 0.0
    return (pos - neg) / (pos + neg + prior)


def preference_multiplier(
    source_id: str,
    category: str,
    stats: dict[str, dict[str, dict[str, int]]] | None,
    *,
    max_boost: float = 0.15,
    min_mult: float | None = None,
    max_mult: float | None = None,
    source_prior: float = 5.0,
    category_prior: float = 8.0,
) -> float:
    """Bounded Bayesian preference multiplier (default [0.85, 1.15] or [min_mult, max_mult])."""
    low = float(min_mult) if min_mult is not None else max(0.1, 1.0 - float(max_boost))
    high = float(max_mult) if max_mult is not None else (1.0 + float(max_boost))
    if not stats or (high <= 1.0 and low >= 1.0):
        return 1.0
    src_delta = _bucket_affinity(
        (stats.get("by_source") or {}).get(source_id), prior=source_prior
    )
    cat_delta = _bucket_affinity(
        (stats.get("by_category") or {}).get(category), prior=category_prior
    )
    blended = 0.7 * src_delta + 0.3 * cat_delta
    if blended >= 0.0:
        mult = 1.0 + (high - 1.0) * blended
    else:
        mult = 1.0 + (1.0 - low) * blended
    return max(low, min(high, mult))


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


def news_recency_factor(hours: float, boost_cfg: dict[str, Any]) -> float:
    """Retention of an undecayed news score, higher inside 8h and 24h."""
    f8 = float(boost_cfg.get("within_8h_factor", 0.90))
    f24 = float(boost_cfg.get("within_24h_factor", 0.72))
    f48 = float(boost_cfg.get("at_48h_factor", 0.40))
    age = max(0.0, float(hours))
    if age <= 8.0:
        return 1.0 - (1.0 - f8) * (age / 8.0)
    if age <= 24.0:
        return f8 - (f8 - f24) * ((age - 8.0) / 16.0)
    if age <= 48.0:
        return f24 - (f24 - f48) * ((age - 24.0) / 24.0)
    return f48


def apply_news_recency_boost(
    score: float,
    hours: float,
    freshness: str,
    ranker: dict[str, Any],
) -> float:
    """Lift breaking/news items inside 8h and 24h without changing the stored decay curve."""
    boost_cfg = ranker.get("news_recency_boost") or {}
    if not boost_cfg.get("enabled", False):
        return score
    if freshness not in {"breaking", "news"}:
        return score
    offset, exp = decay_params(ranker, freshness)
    if offset <= 0:
        return score
    current = ((float(hours) + offset) / offset) ** exp
    target = news_recency_factor(hours, boost_cfg)
    return float(score) * current * target


def _as_candidate(
    row: sqlite3.Row,
    cfg: dict[str, Any],
    now: datetime,
    *,
    pref_stats: dict[str, dict[str, dict[str, int]]] | None = None,
) -> dict[str, Any]:
    ranker = cfg["ranker"]
    published_at = row["published_at"] if "published_at" in row.keys() else None
    hours = effective_age_hours(published_at, row["first_seen_at"], now=now)
    keys = set(row.keys())
    source_freshness = row["freshness"] if "freshness" in keys else None
    source_track = row["track"] if "track" in keys else None
    freshness = resolve_freshness(ranker, source_freshness, track=source_track)
    hours_offset, recency_exp = decay_params(ranker, freshness)
    pref_cfg = ranker.get("preference") or {}
    if pref_cfg.get("enabled", True) and pref_stats:
        pref_mult = preference_multiplier(
            str(row["source_id"]),
            str(row["category"]),
            pref_stats,
            max_boost=float(pref_cfg.get("max_boost", 0.15)),
            min_mult=(
                float(pref_cfg["min_mult"]) if pref_cfg.get("min_mult") is not None else None
            ),
            max_mult=(
                float(pref_cfg["max_mult"]) if pref_cfg.get("max_mult") is not None else None
            ),
        )
    else:
        pref_mult = 1.0
    score = (
        final_score(
            float(row["ai_base_score"]),
            float(row["health_score"]),
            hours,
            health_base=float(ranker["health_base"]),
            health_coef=float(ranker["health_coef"]),
            hours_offset=hours_offset,
            recency_exp=recency_exp,
        )
        * pref_mult
    )
    score = apply_news_recency_boost(score, hours, freshness, ranker)
    return {
        "article_id": int(row["article_id"]),
        "is_core": bool(row["is_core"]),
        "ai_base_score": float(row["ai_base_score"]),
        "health_score": float(row["health_score"]),
        "hours_since_seen": hours,
        "preference_multiplier": round(pref_mult, 4),
        "final_score": score,
        "title": row["title"],
        "angle": row["angle"],
        "summary": row["summary"] if "summary" in row.keys() else None,
        "fact_certainty": row["fact_certainty"] if "fact_certainty" in row.keys() else None,
        "source_id": row["source_id"],
        "category": row["category"],
        "freshness": freshness,
        "track": "breaking" if freshness in {"breaking", "news"} else "evergreen",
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
    pref_cfg = ranker.get("preference") or {}
    pref_stats = (
        feedback_stats(conn, window_days=int(pref_cfg.get("window_days", 90)))
        if pref_cfg.get("enabled", True)
        else None
    )
    candidates: list[dict[str, Any]] = []
    stale_skipped = 0
    for row in pool:
        cand = _as_candidate(row, cfg, now, pref_stats=pref_stats)
        limit_h = max_age_hours(ranker, cand["freshness"])
        if limit_h is not None and cand["hours_since_seen"] > limit_h:
            stale_skipped += 1
            continue
        candidates.append(cand)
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
    stale_note = f" stale_skipped={stale_skipped}" if stale_skipped else ""
    print(
        f"[rank] selected={len(selected)} "
        f"exploit={counts['exploit']} explore={counts['explore']} random={counts['random']}"
        f"{stale_note}"
    )
    return selected
