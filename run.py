#!/usr/bin/env python3
"""Run the personal information radar pipeline."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from radar import ROOT, load_config, source_is_core
from radar.analyzer import analyze_pending
from radar.cards import generate_card_fields
from radar.db import connect, insert_article, sync_sources
from radar.dedup import soft_dedup, url_hash
from radar.fetcher import fetch_all
from radar.form_blurb import generate_form_blurbs
from radar.notifier import build_briefing_payload, notify, pick_for_display
from radar.ranker import select
from radar.summarizer import enrich_and_summarize


def seed_mock_articles(conn) -> int:
    """Insert differentiated pending fixtures so a mock loop can fill 11:7:2."""
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    core = [s["source_id"] for s in sources if source_is_core(s)]
    explore = [s["source_id"] for s in sources if not source_is_core(s)]
    titles = [
        "Bee colonies vote with electric fields, not just dances",
        "A quiet proof that some slime molds solve timeout retries",
        "Why desert ants count steps even when the sun is hidden",
        "A 12th-century map that encodes tides as musical intervals",
        "Microbes that pause evolution by freezing mutation rate",
        "The same math behind bird murmurations and packet loss",
        "A moth hears bat sonar as a texture, not a warning siren",
        "Clay tablets that track debt like a distributed ledger",
        "Octopus skin computes edges before the brain sees them",
        "A forgotten 1890 paper on crowds as heat engines",
        "River deltas copy the branching of lung airways",
        "A beetle that navigates by the milky way's brightness gradient",
        "Why some languages bury the agent and still keep causation",
        "A medieval lock that implements two-factor possession",
        "Coral bleaching as a mismatch of symbiotic clocks",
        "The isomorphism between kelp forests and city canyons",
        "A silent earthquake that rearranged a coastline overnight",
        "How manuscript palimpsests leak older tax records",
        "Termites air-condition mounds with stochastic vents",
        "A public-domain diagram that accidentally shows a neural net",
        "Foxes cache food using a spatial hash, not a list",
        "The folklore motif that maps onto error-correcting codes",
        "A museum beetle that eats only the glue of history",
        "When a coastline's fractal dimension predicts fish yield",
        "A thought experiment that became a lab protocol by accident",
        "Pigeons that treat magnetic noise as a calendar",
        "Why some archives smell like a chemical clock",
        "A coastal village that prices storms as options",
        "The odd symmetry of left-handed snail shells and chiral drugs",
        "A catalog of vanished words for kinds of silence",
    ]
    inserted = 0
    for i, title in enumerate(titles):
        source_id = core[i % len(core)] if i % 2 == 0 else explore[i % len(explore)]
        url = f"https://fixtures.local/radar/{i+1}?utm_source=seed&ref=mock"
        article_id = insert_article(
            conn,
            source_id=source_id,
            original_url=f"https://fixtures.local/radar/{i+1}",
            url_hash=url_hash(url),
            title=title,
            content_snapshot=title + " Fixture snapshot for mock DeepSeek scoring.",
            published_at=None,
        )
        if article_id is not None:
            inserted += 1
    print(f"[seed] inserted {inserted} fixture articles")
    return inserted


def _prepare_display(conn, selected, *, mock_llm: bool, cfg: dict, display_max: int):
    """Summarize + card + form_blurb only the items that will be shown; leave the rest unmarked."""
    slot_weights = (cfg.get("ranker") or {}).get("slots")
    notifier_cfg = cfg.get("notifier") or {}
    to_show = pick_for_display(
        selected,
        display_max=display_max,
        slot_weights=slot_weights,
        breaking_pin_max=int(notifier_cfg.get("breaking_pin_max", 2)),
        breaking_pin_max_age_hours=float(
            notifier_cfg.get("breaking_pin_max_age_hours", 4)
        ),
        breaking_pin_min_score=float(notifier_cfg.get("breaking_pin_min_score", 8.0)),
        weekly_commentary_max_per_8=int(
            notifier_cfg.get("weekly_commentary_max_per_8", 3)
        ),
        weekly_commentary_sources=notifier_cfg.get("weekly_commentary_sources"),
        weekly_title_markers=notifier_cfg.get("weekly_title_markers"),
    )
    print(
        f"[display] showing={len(to_show)} "
        f"backup_pool={max(0, len(selected) - len(to_show))} "
        f"(selected={len(selected)} cap={display_max})"
    )
    if to_show:
        stats = enrich_and_summarize(conn, to_show, mock=mock_llm, cfg=cfg)
        print(
            f"[summarize] done enriched={stats['enriched']} "
            f"summarized={stats['summarized']} fallback={stats['fallback']}"
        )
        card_stats = generate_card_fields(conn, to_show, mock=mock_llm, cfg=cfg)
        print(
            f"[cards] done carded={card_stats['carded']} "
            f"fallback={card_stats['fallback']}"
        )
        blurb_stats = generate_form_blurbs(conn, to_show, mock=mock_llm, cfg=cfg)
        print(
            f"[form_blurb] done blurbed={blurb_stats['blurbed']} "
            f"fallback={blurb_stats['fallback']}"
        )
    return to_show


def run(
    *,
    mock_llm: bool = False,
    seed_fixtures: bool = False,
    skip_fetch: bool = False,
    db_path: str | None = None,
    next_batch: bool = False,
    json_output: bool = False,
) -> str:
    cfg = load_config()
    conn = connect(db_path)
    notifier_cfg = cfg.get("notifier") or {}
    display_max = int(notifier_cfg.get("display_max", 8))
    next_batch_size = int(notifier_cfg.get("next_batch_size", 6))

    log_ctx = contextlib.redirect_stdout(sys.stderr) if json_output else contextlib.nullcontext()
    with log_ctx:
        if next_batch:
            # 换一批：不再抓取/打分，只从已 scored 未推送池里再吐一批卡片。
            print("[next-batch] skip fetch/analyze; drawing from unpublished scored pool")
            selected = select(conn, cfg)
            to_show = _prepare_display(
                conn,
                selected,
                mock_llm=mock_llm,
                cfg=cfg,
                display_max=next_batch_size,
            )
            briefing = notify(conn, to_show, cfg)
            payload = build_briefing_payload(conn, to_show) if json_output else None
        else:
            n_sources = sync_sources(conn)
            print(
                f"[init] sources synced={n_sources} "
                f"db={cfg['db_path'] if db_path is None else db_path}"
            )

            if seed_fixtures:
                seed_mock_articles(conn)

            if not skip_fetch:
                stats = fetch_all(conn, cfg)
                print(
                    f"[fetch] done inserted={stats['inserted']} "
                    f"ok={stats['ok']} failures={stats['failures']}"
                )
            else:
                print("[fetch] skipped")

            dropped = soft_dedup(conn, cfg)
            print(f"[dedup] soft-dropped={dropped}")

            analyzed = analyze_pending(conn, mock=mock_llm, cfg=cfg)
            print(
                f"[analyze] done batches={analyzed.get('batches', 1)} "
                f"scored={analyzed['scored']} "
                f"dropped={analyzed['dropped']} unchanged={analyzed['unchanged']}"
            )

            selected = select(conn, cfg)
            to_show = _prepare_display(
                conn,
                selected,
                mock_llm=mock_llm,
                cfg=cfg,
                display_max=display_max,
            )
            briefing = notify(conn, to_show, cfg)
            payload = build_briefing_payload(conn, to_show) if json_output else None

    if json_output and payload is not None:
        rendered = json.dumps(payload, ensure_ascii=False, indent=2)
        print(rendered)
        return rendered
    return briefing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Personal Information Radar")
    parser.add_argument(
        "--mock-llm",
        action="store_true",
        help="Use the local mock DeepSeek scorer (no API key)",
    )
    parser.add_argument(
        "--seed-fixtures",
        action="store_true",
        help="Insert local fixture articles before scoring",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Skip live RSS fetch",
    )
    parser.add_argument(
        "--next-batch",
        action="store_true",
        help='换一批: emit next unpublished cards from the backup pool',
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Print structured JSON (cards + form_blurb) to stdout; logs go to stderr",
    )
    parser.add_argument("--db", dest="db_path", default=None, help="Override SQLite path")
    args = parser.parse_args(argv)
    run(
        mock_llm=args.mock_llm,
        seed_fixtures=args.seed_fixtures,
        skip_fetch=args.skip_fetch,
        db_path=args.db_path,
        next_batch=args.next_batch,
        json_output=args.json_output,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
