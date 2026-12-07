"""Inspiration-card briefing renderer. original_url always backfilled from SQLite."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from radar import ROOT, load_config
from radar.cards import slot_label
from radar.db import mark_pushed, original_url_by_id

UTC = timezone.utc
SHANGHAI = ZoneInfo("Asia/Shanghai")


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


def pick_for_display(
    items: list[dict[str, Any]],
    *,
    display_max: int = 8,
) -> list[dict[str, Any]]:
    """Keep the most striking N items; leave the rest unmarked in the backup pool."""
    if display_max <= 0 or not items:
        return []
    ranked = sorted(
        items,
        key=lambda c: (-float(c.get("final_score") or 0.0), int(c["article_id"])),
    )
    return ranked[: int(display_max)]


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
    briefing = render_briefing(conn, items)
    print("[notify]")
    print(briefing)
    if write_file:
        out_dir = ROOT / "data" / "briefings"
        out_dir.mkdir(parents=True, exist_ok=True)
        if briefing_name:
            path = out_dir / briefing_name
        else:
            stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
            path = out_dir / f"{stamp}.txt"
        path.write_text(briefing, encoding="utf-8")
        latest = ROOT / "data" / "last_briefing.txt"
        latest.write_text(briefing, encoding="utf-8")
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
