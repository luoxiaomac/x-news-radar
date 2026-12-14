"""Inspiration-card briefing renderer. original_url always backfilled from SQLite."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any
from zoneinfo import ZoneInfo

from radar import ROOT, load_config
from radar.cards import slot_label
from radar.db import mark_pushed, original_url_by_id
from radar.form_blurb import fallback_form_blurb, form_option_label, form_option_value

UTC = timezone.utc
SHANGHAI = ZoneInfo("Asia/Shanghai")
FORM_PROMPT = "勾几条你感兴趣、想让我挖的"


def backfill_url(conn, article_id: int, claimed_url: str | None = None) -> str:
    """Ignore any model-claimed URL. Read the original from SQLite."""
    del claimed_url
    url = original_url_by_id(conn, int(article_id))
    if not url:
        raise KeyError(f"no original_url for article_id={article_id}")
    return url


def format_item(item: dict[str, Any], original_url: str) -> str:
    """Three-line inspiration card: hook / 切口 / source URL."""
    aid = int(item["article_id"])
    if item.get("breaking_pin"):
        label = "⚡快讯"
    else:
        label = slot_label(item.get("slot"))
    hook = " ".join(str(item.get("hook") or item.get("title") or "").split())
    cut = " ".join(str(item.get("cut") or item.get("angle") or "").split())
    suffix = str(item.get("card_suffix") or "")
    cut_line = f"💡 切口：{cut}{suffix}"
    return "\n".join(
        [
            f"【#{aid} {label}】{hook}",
            cut_line,
            f"🔗 {original_url}",
        ]
    )


SLOT_ORDER = ("exploit", "explore", "random")
DEFAULT_SLOT_WEIGHTS = {"exploit": 11, "explore": 7, "random": 2}


def _display_slot_quotas(
    display_max: int,
    slot_weights: dict[str, int] | None = None,
) -> dict[str, int]:
    """Compute proportional per-slot display quotas (Hamilton method)."""
    weights = {
        slot: max(0, int((slot_weights or DEFAULT_SLOT_WEIGHTS).get(slot, 0)))
        for slot in SLOT_ORDER
    }
    total_w = sum(weights.values())
    if display_max <= 0 or total_w <= 0:
        return {slot: 0 for slot in SLOT_ORDER}

    exact = {slot: display_max * weights[slot] / total_w for slot in SLOT_ORDER}
    quotas = {slot: int(exact[slot]) for slot in SLOT_ORDER}
    remainder = display_max - sum(quotas.values())
    by_frac = sorted(
        SLOT_ORDER,
        key=lambda s: (-(exact[s] - quotas[s]), SLOT_ORDER.index(s)),
    )
    for slot in by_frac[:remainder]:
        quotas[slot] += 1

    # Guarantee at least 1 random slot when display_max >= 3 and random has weight.
    if display_max >= 3 and weights["random"] > 0 and quotas["random"] == 0:
        donor = max(("exploit", "explore"), key=lambda s: quotas[s])
        if quotas[donor] > 1:
            quotas[donor] -= 1
            quotas["random"] = 1
    return quotas


def _is_breaking_item(item: dict[str, Any]) -> bool:
    track = str(item.get("track") or "").strip().lower()
    freshness = str(item.get("freshness") or "").strip().lower()
    return track in {"breaking", "news"} or freshness in {"breaking", "news"}


def pick_breaking_pins(
    items: list[dict[str, Any]],
    *,
    pin_max: int = 2,
    max_age_hours: float = 4.0,
    min_score: float = 8.0,
) -> list[dict[str, Any]]:
    """Pick up to pin_max heavy breaking items; never pad empty seats."""
    if pin_max <= 0 or not items:
        return []
    rank_key = lambda c: (-float(c.get("final_score") or 0.0), int(c["article_id"]))
    eligible: list[dict[str, Any]] = []
    for item in items:
        if not _is_breaking_item(item):
            continue
        age = float(item.get("hours_since_seen") or 0.0)
        if age > float(max_age_hours):
            continue
        if float(item.get("ai_base_score") or 0.0) < float(min_score):
            continue
        eligible.append(item)
    eligible.sort(key=rank_key)
    pinned: list[dict[str, Any]] = []
    for item in eligible[: int(pin_max)]:
        picked = dict(item)
        picked["breaking_pin"] = True
        pinned.append(picked)
    return pinned


DEFAULT_WEEKLY_SOURCES = {
    "the_conversation",
    "marginal_revolution",
    "aeon_essays",
    "public_domain_review",
    "astral_codex",
    "psyche_co",
    "crossing_cw",
    "jstor_daily",
    "ruanyifeng_blog",
    "import_ai",
    "kexue_fm",
    "sspai_main",
    "gcores_all",
    "infoq_cn",
}


def is_weekly_commentary(
    item: dict[str, Any],
    *,
    source_ids: set[str] | None = None,
    title_markers: list[str] | None = None,
) -> bool:
    sources = source_ids if source_ids is not None else DEFAULT_WEEKLY_SOURCES
    markers = title_markers if title_markers is not None else ["周刊"]
    if str(item.get("source_id") or "") in sources:
        return True
    title = str(item.get("title") or "")
    return any(marker and marker in title for marker in markers)


def weekly_commentary_cap(display_max: int, max_per_8: int = 3) -> int:
    if display_max <= 0 or max_per_8 < 0:
        return 0
    return max(0, int(round(display_max * max_per_8 / 8)))


def limit_weekly_commentary(
    shown: list[dict[str, Any]],
    pool: list[dict[str, Any]],
    *,
    display_max: int,
    max_per_8: int = 3,
    source_ids: set[str] | None = None,
    title_markers: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep at most 3 weekly/commentary items per 8 displayed; fill gaps from the pool."""
    cap = weekly_commentary_cap(display_max, max_per_8)
    weekly_idx = [
        i
        for i, item in enumerate(shown)
        if is_weekly_commentary(item, source_ids=source_ids, title_markers=title_markers)
    ]
    if len(weekly_idx) <= cap:
        return shown
    drop_n = len(weekly_idx) - cap
    drop = set(
        sorted(weekly_idx, key=lambda i: float(shown[i].get("final_score") or 0.0))[:drop_n]
    )
    kept_ids = {int(item["article_id"]) for i, item in enumerate(shown) if i not in drop}
    replacements = sorted(
        [
            item
            for item in pool
            if int(item["article_id"]) not in kept_ids
            and not is_weekly_commentary(
                item, source_ids=source_ids, title_markers=title_markers
            )
        ],
        key=lambda c: (-float(c.get("final_score") or 0.0), int(c["article_id"])),
    )
    out: list[dict[str, Any]] = []
    ri = 0
    for i, item in enumerate(shown):
        if i in drop and ri < len(replacements):
            out.append(dict(replacements[ri]))
            ri += 1
        elif i in drop:
            out.append(dict(item))
        else:
            out.append(dict(item))
    pins = [item for item in out if item.get("breaking_pin")]
    rest = [item for item in out if not item.get("breaking_pin")]
    rest.sort(key=lambda c: (-float(c.get("final_score") or 0.0), int(c["article_id"])))
    return (pins + rest)[: int(display_max)]


def pick_for_display(
    items: list[dict[str, Any]],
    *,
    display_max: int = 8,
    slot_weights: dict[str, int] | None = None,
    breaking_pin_max: int = 2,
    breaking_pin_max_age_hours: float = 4.0,
    breaking_pin_min_score: float = 8.0,
    weekly_commentary_max_per_8: int = 3,
    weekly_commentary_sources: list[str] | None = None,
    weekly_title_markers: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep ~8 items with optional ⚡快讯 pins on top, then 4:3:1 slot balance.

    Breaking pins take seats only when heavy breaking news exists; they are not padded.
    """
    if display_max <= 0 or not items:
        return []
    cap = int(display_max)
    rank_key = lambda c: (-float(c.get("final_score") or 0.0), int(c["article_id"]))

    pins = pick_breaking_pins(
        items,
        pin_max=breaking_pin_max,
        max_age_hours=breaking_pin_max_age_hours,
        min_score=breaking_pin_min_score,
    )
    pinned_ids = {int(c["article_id"]) for c in pins}
    remain_cap = max(0, cap - len(pins))

    by_slot: dict[str, list[dict[str, Any]]] = {slot: [] for slot in SLOT_ORDER}
    for item in items:
        if int(item["article_id"]) in pinned_ids:
            continue
        slot = str(item.get("slot") or "")
        if slot in by_slot:
            by_slot[slot].append(item)
    for slot in SLOT_ORDER:
        by_slot[slot].sort(key=rank_key)

    quotas = _display_slot_quotas(remain_cap, slot_weights=slot_weights)
    picked: list[dict[str, Any]] = []
    picked_ids: set[int] = set(pinned_ids)
    for slot in SLOT_ORDER:
        for item in by_slot[slot][: quotas[slot]]:
            picked.append(dict(item))
            picked_ids.add(int(item["article_id"]))

    if len(picked) < remain_cap:
        leftovers = sorted(
            [c for c in items if int(c["article_id"]) not in picked_ids],
            key=rank_key,
        )
        for item in leftovers[: remain_cap - len(picked)]:
            picked.append(dict(item))
            picked_ids.add(int(item["article_id"]))

    picked.sort(key=rank_key)
    # Pins stay on top in pin score order; remaining follow score order.
    shown = (pins + picked)[:cap]
    source_ids = (
        {str(s) for s in weekly_commentary_sources}
        if weekly_commentary_sources is not None
        else None
    )
    return limit_weekly_commentary(
        shown,
        items,
        display_max=cap,
        max_per_8=int(weekly_commentary_max_per_8),
        source_ids=source_ids,
        title_markers=weekly_title_markers,
    )


def render_briefing(conn, items: list[dict[str, Any]], *, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    local = now.astimezone(SHANGHAI).replace(microsecond=0)
    header = f"雷达灵感卡 · {local.strftime('%Y-%m-%d %H:%M')} Asia/Shanghai"
    if not items:
        return header + "\n\n本轮没有可推的新条目。\n"

    cards: list[str] = []
    for item in items:
        try:
            url = backfill_url(conn, int(item["article_id"]), item.get("original_url"))
        except KeyError:
            # Never invent a URL; drop the card if SQLite has none.
            continue
        cards.append(format_item(item, url))

    if not cards:
        return header + "\n\n本轮没有可推的新条目。\n"

    body = "\n\n---\n\n".join(cards)
    return f"{header}\n\n---\n\n{body}\n\n---\n"


def build_briefing_payload(
    conn,
    items: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Structured JSON payload for bots (cards + checkbox form options, SQLite URLs only)."""
    now = now or datetime.now(UTC)
    local = now.astimezone(SHANGHAI).replace(microsecond=0)
    out_items: list[dict[str, Any]] = []
    for item in items:
        aid = int(item["article_id"])
        try:
            url = backfill_url(conn, aid, item.get("original_url"))
        except KeyError:
            continue
        hook = " ".join(str(item.get("hook") or item.get("title") or "").split())
        cut = " ".join(str(item.get("cut") or item.get("angle") or "").split())
        title = " ".join(str(item.get("title") or hook).split())
        blurb = str(item.get("form_blurb") or "").strip() or fallback_form_blurb(
            title=title, summary=item.get("summary")
        )
        if item.get("breaking_pin"):
            slot_lbl = "⚡快讯"
        else:
            slot_lbl = slot_label(item.get("slot"))
        out_items.append(
            {
                "article_id": aid,
                "slot": str(item.get("slot") or "exploit"),
                "slot_label": slot_lbl,
                "breaking_pin": bool(item.get("breaking_pin")),
                "track": item.get("track"),
                "title": title,
                "hook": hook,
                "cut": cut,
                "card_suffix": str(item.get("card_suffix") or ""),
                "form_blurb": blurb,
                "form_label": form_option_label(hook or title),
                "form_value": form_option_value(aid, hook or title),
                "original_url": url,
                "source_id": item.get("source_id"),
                "category": item.get("category"),
                "freshness": item.get("freshness"),
                "ai_base_score": item.get("ai_base_score"),
                "final_score": (
                    round(float(item["final_score"]), 4)
                    if item.get("final_score") is not None
                    else None
                ),
                "preference_multiplier": item.get("preference_multiplier", 1.0),
            }
        )
    return {
        "generated_at": local.isoformat(),
        "count": len(out_items),
        "form_prompt": FORM_PROMPT,
        "items": out_items,
    }


def notify(
    conn,
    items: list[dict[str, Any]],
    cfg: dict | None = None,
    *,
    write_file: bool = True,
    briefing_name: str | None = None,
    mark_as_pushed: bool = True,
) -> str:
    cfg = cfg or load_config()
    now = datetime.now(UTC)
    briefing = render_briefing(conn, items, now=now)
    payload = build_briefing_payload(conn, items, now=now)
    print("[notify]")
    print(briefing)
    if write_file:
        out_dir = ROOT / "data" / "briefings"
        out_dir.mkdir(parents=True, exist_ok=True)
        if briefing_name:
            path = out_dir / briefing_name
        else:
            stamp = now.strftime("%Y%m%d-%H%M%S")
            path = out_dir / f"{stamp}.txt"
        path.write_text(briefing, encoding="utf-8")
        latest = ROOT / "data" / "last_briefing.txt"
        latest.write_text(briefing, encoding="utf-8")
        latest_json = ROOT / "data" / "last_briefing.json"
        latest_json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[notify] wrote {path}")
    if mark_as_pushed and items:
        # Only mark items that actually appear in the briefing (had a DB URL).
        shown_ids: list[int] = []
        slot_by_id: dict[int, str] = {}
        for item in items:
            aid = int(item["article_id"])
            try:
                backfill_url(conn, aid, item.get("original_url"))
            except KeyError:
                continue
            shown_ids.append(aid)
            slot_by_id[aid] = str(item.get("slot") or "")
        if shown_ids:
            mark_pushed(conn, shown_ids, slot_by_id)
    return briefing
