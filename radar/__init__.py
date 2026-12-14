"""x-news-radar: personal long-tail information discovery."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parent.parent

DIM_FIELDS = (
    "dim_counterintuitive",
    "dim_mechanism",
    "dim_isomorphism",
    "dim_obscurity",
    "dim_story",
)

STATUSES = ("pending", "scored", "pushed", "dropped")
CORE_TIERS = frozenset({"S", "A"})


def source_is_core(item: dict) -> bool:
    """Exploit vs explore: explicit is_core, else S/A tiers are core."""
    if "is_core" in item:
        return bool(item["is_core"])
    return str(item.get("source_tier") or "").upper() in CORE_TIERS


def feed_url_of(item: dict) -> str:
    return str(item.get("feed_url") or item.get("url") or "").strip()


TRACK_BREAKING = "breaking"
TRACK_EVERGREEN = "evergreen"
TRACK_VALUES = frozenset({TRACK_BREAKING, TRACK_EVERGREEN})


def normalize_track(track: str | None = None, freshness: str | None = None) -> str:
    """Map track/freshness aliases onto breaking|evergreen.

    Compatibility: freshness=news == track=breaking; evergreen stays evergreen.
    """
    raw = str(track or "").strip().lower()
    if raw in {"breaking", "news"}:
        return TRACK_BREAKING
    if raw == "evergreen":
        return TRACK_EVERGREEN
    fresh = str(freshness or "").strip().lower()
    if fresh in {"news", "breaking"}:
        return TRACK_BREAKING
    if fresh == "evergreen":
        return TRACK_EVERGREEN
    return TRACK_EVERGREEN


def freshness_of_track(track: str | None, freshness: str | None = None) -> str:
    """Keep legacy freshness column in sync with track (news <-> breaking)."""
    resolved = normalize_track(track, freshness)
    return "news" if resolved == TRACK_BREAKING else "evergreen"
FEEDBACK_MAP = {
    "用了": "used",
    "好": "good",
    "垃圾": "garbage",
    "展开": "expand",
    "别推": "muted",
}


def load_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or (ROOT / "config.yaml")
    with cfg_path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError("config.yaml must be a mapping")
    return data
