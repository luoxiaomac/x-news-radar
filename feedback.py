#!/usr/bin/env python3
"""Record 用了/好/垃圾/展开 (aliases: 写→用了, 滚→垃圾). Rolling taste.md examples."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from radar import FEEDBACK_MAP, ROOT, load_config
from radar.db import apply_feedback, connect

EXAMPLE_START = "<!-- RADAR_EXAMPLES_START -->"
EXAMPLE_END = "<!-- RADAR_EXAMPLES_END -->"
CMD_RE = re.compile(
    r"#?\s*(?P<id>\d+)\s+(?P<cmd>用了|好|垃圾|展开|写|滚)\s*$",
    re.UNICODE,
)
CMD_ALIASES = {
    "写": "用了",  # #108 写 → mark used; parent drafts X posts
    "滚": "垃圾",  # #108 滚 → garbage
}
LINE_RE = re.compile(r"^\s*-\s+")


def parse_command(text: str) -> tuple[int, str]:
    match = CMD_RE.search((text or "").strip())
    if not match:
        raise ValueError(
            'expected a command like "#104 用了" (用了/好/垃圾/展开/写/滚)'
        )
    cmd = match.group("cmd")
    cmd = CMD_ALIASES.get(cmd, cmd)
    return int(match.group("id")), cmd


def read_examples(taste_text: str) -> list[str]:
    start = taste_text.find(EXAMPLE_START)
    end = taste_text.find(EXAMPLE_END)
    if start < 0 or end < 0 or end <= start:
        return []
    body = taste_text[start + len(EXAMPLE_START) : end]
    return [line.rstrip() for line in body.splitlines() if LINE_RE.match(line)]


def write_examples(taste_text: str, examples: list[str]) -> str:
    start = taste_text.find(EXAMPLE_START)
    end = taste_text.find(EXAMPLE_END)
    if start < 0 or end < 0 or end <= start:
        raise ValueError("taste.md missing RADAR_EXAMPLES markers")
    body = "\n".join(examples)
    if body:
        body = "\n" + body + "\n"
    else:
        body = "\n"
    return taste_text[: start + len(EXAMPLE_START)] + body + taste_text[end:]


def format_example(cmd: str, article) -> str:
    kind = "正" if cmd in {"用了", "好"} else "反"
    title = " ".join((article["title"] or "").split())
    angle = " ".join((article["angle"] or "").split())
    suffix = f" — {angle}" if angle else ""
    return f"- [{kind}][{cmd}] #{article['article_id']} {title}{suffix}"


def apply_taste_roll(taste_path: Path, cmd: str, article, max_examples: int) -> None:
    if cmd == "展开":
        return
    text = taste_path.read_text(encoding="utf-8")
    examples = read_examples(text)
    new_line = format_example(cmd, article)
    examples = [new_line, *[e for e in examples if e != new_line]]
    examples = examples[: max(0, int(max_examples))]
    taste_path.write_text(write_examples(text, examples), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Radar feedback")
    parser.add_argument("command", nargs="+", help='e.g. "#104 用了"')
    parser.add_argument("--db", dest="db_path", default=None)
    parser.add_argument("--taste", dest="taste_path", default=None)
    args = parser.parse_args(argv)
    raw = " ".join(args.command)
    article_id, cmd = parse_command(raw)
    feedback = FEEDBACK_MAP[cmd]
    cfg = load_config()
    conn = connect(args.db_path)
    article = apply_feedback(conn, article_id, feedback)
    taste_path = Path(args.taste_path) if args.taste_path else ROOT / "taste.md"
    apply_taste_roll(
        taste_path,
        cmd,
        article,
        int(cfg["feedback"]["taste_max_examples"]),
    )
    print(f"[feedback] #{article_id} -> {feedback} ({cmd})")
    if cmd == "展开":
        print("[feedback] 展开 recorded; taste.md unchanged; no score change")
    else:
        print(f"[feedback] taste.md rolled with [{cmd}]")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError) as exc:
        print(f"[feedback] error: {exc}", file=sys.stderr)
        raise SystemExit(2)
