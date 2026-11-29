"""What the user has to do or decide (PLAN decision 19). The dream writes new ones, and the ones it found resolved, to
todos.json; the program numbers them (T1, T2, ...) and keeps the open ones in state.json across runs, so they are
listed in every review mail until the user closes them: by replying to the mail ("T3 已处理", "T5 不管") or with
`mindslice-dream todos --close`. Those the user lets go are passed to the dream, which raises them no more."""

import json
from datetime import date
from pathlib import Path

from . import gate, session

FILE = "todos.json"
OUTCOMES = {"done": "已处理", "dismissed": "不管", "resolved": "dream 确认已解决"}
KEEP_CLOSED = 50


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse(path: Path, todos: dict) -> tuple[list[dict], list[dict], list[str]]:
    """The session's todos.json: (new items, resolved items, refused entries with why)."""
    if not path.exists():
        return [], [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return [], [], [f"{FILE} 不是合法的 JSON（{e}），一条都没收录"]
    if not isinstance(data, dict):
        return [], [], [f"{FILE} 不是对象，一条都没收录"]
    open_ids = {t["id"] for t in todos.get("open", [])}
    new, resolved, refused = [], [], []
    for it in data.get("new", []) if isinstance(data.get("new"), list) else []:
        it = it if isinstance(it, dict) else {}
        if not _text(it.get("text")):
            refused.append("一条新待办没写 text")
        else:
            new.append({"text": it["text"].strip(),
                        "evidence": it["evidence"].strip() if _text(it.get("evidence")) else ""})
    for it in data.get("resolved", []) if isinstance(data.get("resolved"), list) else []:
        it = it if isinstance(it, dict) else {}
        tid = str(it.get("id", "")).strip().upper()
        why = ("没写 id" if not tid else f"{tid} 不是待处理的事" if tid not in open_ids
               else f"{tid} 没写 evidence" if not _text(it.get("evidence")) else None)
        if why:
            refused.append(why)
        else:
            resolved.append({"id": tid, "evidence": it["evidence"].strip()})
    return new, resolved, refused


def close(todos: dict, tid: str, outcome: str, why: str) -> dict | None:
    """Move an open item to closed; returns the closed record, or None if it is not open."""
    item = next((t for t in todos.get("open", []) if t["id"] == tid), None)
    if item is None:
        return None
    record = item | {"outcome": outcome, "why": why, "closed": date.today().isoformat()}
    todos["open"] = [t for t in todos["open"] if t["id"] != tid]
    todos["closed"] = (todos.get("closed", []) + [record])[-KEEP_CLOSED:]
    return record


def merge(todos: dict, new: list[dict], resolved: list[dict], run_id: str) -> tuple[dict, list[dict], list[dict]]:
    """The items after a run: (todos, the items added, the items closed as resolved)."""
    todos = {"next": todos.get("next", 1), "open": list(todos.get("open", [])), "closed": list(todos.get("closed", []))}
    added = []
    for it in new:
        added.append(it | {"id": f"T{todos['next']}", "run": run_id})
        todos["next"] += 1
    todos["open"] += added
    closed = [c for r in resolved if (c := close(todos, r["id"], "resolved", r["evidence"]))]
    return todos, added, closed


def section(todos: dict, added: list[dict] = (), closed: list[dict] = (), refused: list[str] = ()) -> str:
    """The report's list of open items, mailed with it. T-numbered: a reply to the mail can close them."""
    if not todos.get("open") and not closed and not refused:
        return ""
    new = {t["id"] for t in added}
    lines = ["", "## 需要你处理的事（程序整理）", "",
             "dream 提出、还没关掉的事，包括以前的运行提的。处理好或决定不管时，回复审阅邮件写「T3 已处理」「T5 不管」，"
             "或在 Claude 会话里用 `mindslice-dream todos --close T3 --why <说明>`（不管的加 `--dismiss`，dream 以后不再提）。"]
    if not todos.get("open"):
        lines += ["", "现在没有待处理的事。"]
    for t in todos.get("open", []):
        lines += ["", f"- **{t['id']}**（{t['run']} 提出{'，本次新增' if t['id'] in new else ''}）：{t['text']}"]
        if t.get("evidence"):
            lines.append(f"  - 依据：{t['evidence']}")
    if closed:
        lines += ["", "dream 这次确认已经解决、已关掉的：", ""]
        lines += [f"- {t['id']}：{t['text']}（{t['why']}）" for t in closed]
    if refused:
        lines += ["", "todos.json 里这些没有收录：", ""] + [f"- {r}" for r in refused]
    return "\n".join(lines) + "\n"


def after_run(run_dir: Path, todos: dict) -> tuple[dict, str, list[dict], list[str]]:
    """state.json's todos after a run, the report's section, the items added and the refused entries. A failed run's
    items are kept too: what the user has to do does not depend on the run finishing."""
    new, resolved, refused = parse(run_dir / FILE, todos)
    todos, added, closed = merge(todos, new, resolved, run_dir.name)
    return todos, section(todos, added, closed, refused), added, refused


def show(cfg: dict, tid: str | None = None, why: str = "", dismiss: bool = False) -> str:
    """`todos [--close ID --why TEXT [--dismiss]]`: the open items, after closing one."""
    with session.locked(cfg, wait=False) as free:
        if not free:
            return "dream 正在运行，稍后再试"
        state = gate.load_state(cfg["paths"]["state"])
        todos = state.get("todos", {})
        if tid:
            tid = tid.strip().upper()
            if close(todos, tid, "dismissed" if dismiss else "done", why) is None:
                return f"{tid} 不是待处理的事"
            gate.save_state(cfg["paths"]["state"], state | {"todos": todos})
        return section(todos).strip() or "没有待处理的事。"
