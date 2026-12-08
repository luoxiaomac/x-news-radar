#!/usr/bin/env python3
"""Record 用了/好/垃圾/展开/别推 (aliases: 写→用了, 滚→垃圾, 屏蔽/不感兴趣/mute→别推).

Maintains rolling taste.md examples and structured dynamic preference/mute rules.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from radar import FEEDBACK_MAP, ROOT, load_config
from radar.db import apply_feedback, connect

EXAMPLE_START = "<!-- RADAR_EXAMPLES_START -->"
EXAMPLE_END = "<!-- RADAR_EXAMPLES_END -->"
RULE_START = "<!-- RADAR_RULES_START -->"
RULE_END = "<!-- RADAR_RULES_END -->"

CMD_RE = re.compile(
    r"#?\s*(?P<id>\d+)\s+(?P<cmd>用了|好|垃圾|展开|写|滚|别推|屏蔽|不感兴趣|mute)(?:\s+(?P<reason>.+))?\s*$",
    re.UNICODE | re.IGNORECASE,
)
CMD_ALIASES = {
    "写": "用了",  # #108 写 → mark used; parent drafts X posts
    "滚": "垃圾",  # #108 滚 → garbage
    "屏蔽": "别推",
    "不感兴趣": "别推",
    "mute": "别推",
}
LINE_RE = re.compile(r"^\s*-\s+")


def parse_command_with_reason(text: str) -> tuple[int, str, str | None]:
    match = CMD_RE.search((text or "").strip())
    if not match:
        raise ValueError(
            'expected a command like "#104 用了" or "#104 别推 原因" '
            "(用了/好/垃圾/展开/写/滚/别推/屏蔽/不感兴趣/mute)"
        )
    raw_cmd = match.group("cmd")
    cmd = CMD_ALIASES.get(raw_cmd.lower(), CMD_ALIASES.get(raw_cmd, raw_cmd))
    raw_reason = (match.group("reason") or "").strip()
    reason = " ".join(raw_reason.split())[:120] if raw_reason else None
    return int(match.group("id")), cmd, reason


def parse_command(text: str) -> tuple[int, str]:
    """Backward-compatible 2-tuple parser: (article_id, canonical_cmd)."""
    article_id, cmd, _ = parse_command_with_reason(text)
    return article_id, cmd


def _read_marked_lines(text: str, start_marker: str, end_marker: str) -> list[str]:
    start = text.find(start_marker)
    end = text.find(end_marker)
    if start < 0 or end < 0 or end <= start:
        return []
    body = text[start + len(start_marker) : end]
    return [line.rstrip() for line in body.splitlines() if LINE_RE.match(line)]


def _write_marked_lines(
    text: str, start_marker: str, end_marker: str, lines: list[str]
) -> str:
    start = text.find(start_marker)
    end = text.find(end_marker)
    if start < 0 or end < 0 or end <= start:
        raise ValueError(f"taste.md missing {start_marker} / {end_marker} markers")
    body = "\n".join(lines)
    if body:
        body = "\n" + body + "\n"
    else:
        body = "\n"
    return text[: start + len(start_marker)] + body + text[end:]


def read_examples(taste_text: str) -> list[str]:
    return _read_marked_lines(taste_text, EXAMPLE_START, EXAMPLE_END)


def write_examples(taste_text: str, examples: list[str]) -> str:
    return _write_marked_lines(taste_text, EXAMPLE_START, EXAMPLE_END, examples)


def ensure_rules_section(taste_text: str) -> str:
    """Ensure taste.md has the dynamic rules markers without touching existing text."""
    if RULE_START in taste_text and RULE_END in taste_text:
        return taste_text
    section = (
        "## 动态偏好与屏蔽规则（由反馈与复盘自动维护）\n\n"
        f"{RULE_START}\n"
        f"{RULE_END}\n\n"
    )
    anchor = "## 滚动样本"
    idx = taste_text.find(anchor)
    if idx >= 0:
        return taste_text[:idx] + section + taste_text[idx:]
    sep = "" if taste_text.endswith("\n") else "\n"
    return taste_text + sep + "\n" + section


def read_dynamic_rules(taste_text: str) -> list[str]:
    return _read_marked_lines(taste_text, RULE_START, RULE_END)


def write_dynamic_rules(taste_text: str, rules: list[str]) -> str:
    text = ensure_rules_section(taste_text)
    return _write_marked_lines(text, RULE_START, RULE_END, rules)


def upsert_dynamic_rule(
    taste_path: Path,
    *,
    kind: str,
    rule_text: str,
    max_per_kind: int = 8,
) -> str:
    """Insert a structured [偏好] or [屏蔽] rule into taste.md, capped per kind."""
    clean_kind = "偏好" if kind == "偏好" else "屏蔽"
    clean_body = " ".join((rule_text or "").split()).strip()
    if not clean_body:
        raise ValueError("rule_text must be non-empty")
    new_line = f"- [{clean_kind}] {clean_body}"

    text = ensure_rules_section(taste_path.read_text(encoding="utf-8"))
    existing = read_dynamic_rules(text)
    pref_lines = [line for line in existing if line.startswith("- [偏好]")]
    mute_lines = [line for line in existing if line.startswith("- [屏蔽]")]
    other_lines = [
        line
        for line in existing
        if not line.startswith("- [偏好]") and not line.startswith("- [屏蔽]")
    ]

    cap = max(1, int(max_per_kind))
    if clean_kind == "偏好":
        pref_lines = [new_line, *[l for l in pref_lines if l != new_line]][:cap]
    else:
        mute_lines = [new_line, *[l for l in mute_lines if l != new_line]][:cap]

    merged = [*pref_lines, *mute_lines, *other_lines]
    taste_path.write_text(write_dynamic_rules(text, merged), encoding="utf-8")
    return new_line


def format_example(cmd: str, article, reason: str | None = None) -> str:
    kind = "正" if cmd in {"用了", "好"} else "反"
    title = " ".join((article["title"] or "").split())
    angle = " ".join((article["angle"] or "").split())
    detail = reason or angle
    suffix = f" — {detail}" if detail else ""
    return f"- [{kind}][{cmd}] #{article['article_id']} {title}{suffix}"


def format_mute_rule_text(article, reason: str | None = None) -> str:
    aid = int(article["article_id"])
    if reason and reason.strip():
        return f"{reason.strip()}（来自 #{aid}）"
    title = " ".join((article["title"] or "").split())
    angle = " ".join((article["angle"] or "").split())
    snippet = angle[:36] if angle else title[:36]
    return f"减少类似「{snippet}」的题材（来自 #{aid}）"


def apply_taste_roll(
    taste_path: Path,
    cmd: str,
    article,
    max_examples: int,
    *,
    reason: str | None = None,
    max_dynamic_rules: int = 8,
) -> str | None:
    if cmd == "展开":
        return None
    text = taste_path.read_text(encoding="utf-8")
    examples = read_examples(text)
    new_line = format_example(cmd, article, reason=reason)
    examples = [new_line, *[e for e in examples if e != new_line]]
    examples = examples[: max(0, int(max_examples))]
    taste_path.write_text(write_examples(text, examples), encoding="utf-8")

    if cmd == "别推":
        rule_body = format_mute_rule_text(article, reason=reason)
        return upsert_dynamic_rule(
            taste_path,
            kind="屏蔽",
            rule_text=rule_body,
            max_per_kind=max_dynamic_rules,
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Radar feedback")
    parser.add_argument("command", nargs="+", help='e.g. "#104 用了" or "#104 别推 社会猎奇"')
    parser.add_argument("--db", dest="db_path", default=None)
    parser.add_argument("--taste", dest="taste_path", default=None)
    args = parser.parse_args(argv)
    raw = " ".join(args.command)
    article_id, cmd, reason = parse_command_with_reason(raw)
    feedback = FEEDBACK_MAP[cmd]
    cfg = load_config()
    fb_cfg = cfg.get("feedback") or {}
    conn = connect(args.db_path)
    article = apply_feedback(conn, article_id, feedback, reason=reason)
    taste_path = Path(args.taste_path) if args.taste_path else ROOT / "taste.md"
    added_rule = apply_taste_roll(
        taste_path,
        cmd,
        article,
        int(fb_cfg.get("taste_max_examples", 15)),
        reason=reason,
        max_dynamic_rules=int(fb_cfg.get("max_dynamic_rules", 8)),
    )
    reason_note = f" reason={reason!r}" if reason else ""
    print(f"[feedback] #{article_id} -> {feedback} ({cmd}){reason_note}")
    if cmd == "展开":
        print("[feedback] 展开 recorded; taste.md unchanged; no score change")
    else:
        print(f"[feedback] taste.md rolled with [{cmd}]")
    if added_rule:
        print(f"[feedback] taste.md rule added: {added_rule}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError) as exc:
        print(f"[feedback] error: {exc}", file=sys.stderr)
        raise SystemExit(2)
