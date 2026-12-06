"""Deleted text found nowhere else (PLAN decision 21). The review mail lists the dream's reasons, not its diffs, so what
a split or a trim drops cannot be seen there; a drop proposal's "move first" lists only what the dream picked.

A line counts as kept when at least half of its 4-character pieces appear in one card a reader will see once everything
staged is approved. Links and punctuation are left out of the comparison, and lines too short to judge are not listed.
A line rewritten so that less than half of it is left counts as gone too, on purpose: that is where a compressed split
drops a caveat or a number."""

import json
import re
from pathlib import Path

from . import gate

LINK = re.compile(r"\[\[[^\]]*\]\]")
NOISE = re.compile(r"[\s`*_>#|\-—–~（）()\[\]{}，。；：、！？,.;:!?\"'“”‘’「」《》]")
SIZE, KEPT, SHORT = 4, 0.5, 10


def norm(text: str) -> str:
    return NOISE.sub("", LINK.sub("", text)).lower()


def pieces(text: str) -> set[str]:
    n = norm(text)
    return {n[i:i + SIZE] for i in range(len(n) - SIZE + 1)}


def body(text: str) -> list[str]:
    """A card file's summary and body lines."""
    m = gate.FRONTMATTER.match(text)
    return text[m.end() if m else 0:].strip().splitlines()


def world(engine, ws: Path, pending: list[dict]) -> dict[str, tuple[list[str], set[str]]]:
    """The cards a reader sees once everything staged is approved, by path: their lines and pieces. At each path the
    card of the highest precedence, or its staged version; not the ones a staged delete removes or a card here
    supersedes."""
    roots = {m["alias"]: Path(m["root"]) for m in engine.index.mount_rows()}
    win = {}
    for row in engine.index.all_cards():
        if row["path"] not in win or row["precedence"] > win[row["path"]]["precedence"]:
            win[row["path"]] = row
    cards = {path: (f"{r['mount']}/{path}", roots[r["mount"]] / f"{path}.md", json.loads(r["supersedes"] or "[]"))
             for path, r in win.items() if r["mount"] in roots}
    for it in pending:
        if it["change"] == "delete":
            cards.pop(it["id"], None)
        else:
            cards[it["id"]] = (it["address"], ws / "staging" / f"{it['id']}.md",
                               (it.get("references") or {}).get("supersedes") or [])
    gone = {a for _, _, replaced in cards.values() for a in replaced}
    out = {}
    for path, (address, file, _) in cards.items():
        if address in gone:
            continue
        try:
            lines = body(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):  # a slice mounted from an archive, a file gone meanwhile
            continue
        out[path] = (lines, pieces("\n".join(lines)))
    return out


def unique(lines: list[str], cards: dict, skip: str = "", also: list[str] = ()) -> list[str]:
    """The lines found in no card but the one at `skip`, nor in the texts of `also`: what goes with them."""
    others = [p for path, (_, p) in cards.items() if path != skip] + [pieces(t) for t in also]
    out = []
    for line in lines:
        mine = pieces(line)
        if len(norm(line)) >= SHORT and not any(len(mine & p) >= KEPT * len(mine) for p in others):
            out.append(line.strip().removeprefix("- "))
    return out


def listed(lines: list[str], shown: int = 5, width: int = 160) -> tuple[list[str], int]:
    """What a mail shows of them: the first few, cut to a width, and how many more there are."""
    return [x if len(x) <= width else x[:width - 1] + "…" for x in lines[:shown]], max(0, len(lines) - shown)
