"""Review by email (PLAN section 10): mail the dream's staged changes, read the user's reply, carry it out.

One harness session reads the reply and only answers with decisions; the program checks them, executes them through
the engine's workspace lock and revision-checked review and confirms in the same mail thread."""

import difflib
import html
import json
import re
import tomllib
from collections import Counter
from datetime import datetime, timezone
from email import message_from_string, policy
from pathlib import Path

from markdown_it import MarkdownIt
from mindslice import MindSliceError, Workspace
from mindslice.model.card import qualify_refs

from . import coverage, gate, mail, session, todos

PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "review.md"
REVIEW_PREFIX = "[dream-review]"
FIELDS = ("title", "aliases", "tags", "extends", "supersedes", "load")
OUTCOMES = {"applied": "已生效", "modified": "修改后生效", "discarded": "已放弃", "pending": "保持待审", "skipped": "没执行"}
HANDLED = ("applied", "modified", "discarded")

HOWTO_EXAMPLES = '全部批准\n批准 1-5，放弃 6\n3：把"旧的说法"改成"新的说法"再批准'
TODO_EXAMPLE = "T3 已处理，T5 不管"
HOWTO_TAIL = "没提到的保持待审。修改后直接生效，确认邮件里会给出最终文本。"
TODO_TAIL = "T 开头的是要你处理的事（见运行报告里的「需要你处理的事」）：写「已处理」或「不管」就关掉，不管的 dream 以后不再提。"
SUPERSEDED = "这封审阅邮件已经被更新的一封取代：{subject}。这次回复里的决定没有执行，请回复最新那封。"

MD = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
CSS = """
body { margin: 0; padding: 16px; background: #f6f7f9; }
.page { max-width: 780px; margin: 0 auto; padding: 20px 24px; background: #fff; border-radius: 8px;
        font: 15px/1.7 -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; color: #1f2328; }
h1 { font-size: 21px; margin: 20px 0 12px; border-bottom: 2px solid #e5e7eb; padding-bottom: 6px; }
h2 { font-size: 17px; margin: 24px 0 10px; border-left: 4px solid #2563eb; padding-left: 10px; }
h3 { font-size: 15px; margin: 18px 0 8px; }
p { margin: 8px 0; }
ul, ol { margin: 8px 0; padding-left: 22px; }
li { margin: 4px 0; }
a { color: #2563eb; text-decoration: none; }
blockquote { margin: 12px 0; padding: 8px 14px; background: #f3f4f6; border-left: 4px solid #9ca3af; color: #374151; }
table { border-collapse: collapse; margin: 12px 0; font-size: 13px; width: 100%; }
th, td { border: 1px solid #e5e7eb; padding: 6px 8px; text-align: left; }
th { background: #f9fafb; }
code { background: #f3f4f6; padding: 1px 5px; border-radius: 4px; font: 13px/1.4 ui-monospace, Menlo, Consolas, monospace; }
pre { background: #f3f4f6; padding: 10px 12px; border-radius: 6px; overflow-x: auto; }
pre code { background: none; padding: 0; }
hr { border: none; border-top: 1px solid #e5e7eb; margin: 20px 0; }
.howto { background: #f8fafc; border: 1px solid #e5e7eb; border-radius: 6px; padding: 10px 14px; margin: 12px 0; font-size: 14px; color: #374151; }
.howto pre { margin: 6px 0; padding: 6px 10px; background: #fff; border: 1px solid #e5e7eb; font: 13px/1.5 ui-monospace, Menlo, Consolas, monospace; }
.warn { background: #fffbeb; border-left: 4px solid #d97706; padding: 8px 12px; margin: 10px 0; border-radius: 0 4px 4px 0; font-size: 14px; }
.item { padding: 10px 0; border-bottom: 1px solid #f0f2f5; }
.item:last-child { border-bottom: none; }
.num { font-weight: 700; color: #2563eb; margin-right: 4px; }
.src { color: #6b7280; font-size: 13px; }
.reason { margin: 4px 0 0 22px; color: #374151; }
.lost { margin: 4px 0 0 22px; color: #9a3412; font-size: 14px; }
.lost ul { margin: 2px 0; }
"""


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- what is staged


def parse_card(text: str) -> tuple[dict, list[str]]:
    """A card file: its TOML front matter, and its summary and body lines."""
    _, front, body = text.split("+++", 2)
    return tomllib.loads(front), body.strip().splitlines()


def mount_dirs(ws: Path) -> dict[str, Path]:
    mounts = tomllib.loads((ws / "mounts.toml").read_text(encoding="utf-8")).get("mounts", [])
    return {m["alias"]: (ws / m["path"]).resolve() for m in mounts}


def card_diff(ws: Path, item: dict, catalogs) -> tuple[str, list[str], int, list[str]]:
    """How a staged card differs from the live one: (where it comes from, changed lines, lines whose only change is
    a link the engine qualified with a slice prefix when it copied the card into @overlay, the live lines it removes
    or rewrites)."""
    rel = item["id"]
    try:
        meta, new = parse_card((ws / "staging" / f"{rel}.md").read_text(encoding="utf-8"))
        live = ws / "overlay" / f"{rel}.md"
        # not yet in @overlay: a copy of a read-only slice's card, pointing at it through supersedes
        origin = None if live.exists() else next((a for a in meta.get("supersedes", []) if gate.card_path(a) == rel), None)
        if live.exists():
            source, (base, old) = "改 @overlay 现行版本", parse_card(live.read_text(encoding="utf-8"))
        elif origin:
            alias = origin.split("/", 1)[0]
            source = f"从 {alias} 复制并修改"
            raw = (mount_dirs(ws)[alias] / f"{rel}.md").read_text(encoding="utf-8")
            base, old = parse_card(raw)
            _, qualified = parse_card(qualify_refs(raw, alias, catalogs))
        else:
            source, base, old = "新卡", {}, []
    except (OSError, KeyError, ValueError):  # a staged delete, a slice mounted from an archive, ...
        return item["change"], item["diff"].splitlines(), 0, []
    lines, removed = [], []
    for k in FIELDS:
        was, now = base.get(k), meta.get(k)
        if k == "supersedes" and origin:
            now = [a for a in now if a != origin]  # the copy's own pointer to the card it replaces
        if (was or None) != (now or None):
            lines += [f"- {k}: {json.dumps(was, ensure_ascii=False)}"] if was else []
            lines += [f"+ {k}: {json.dumps(now, ensure_ascii=False)}"] if now else []
    folded = 0
    matcher = difflib.SequenceMatcher(a=qualified if origin else old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            folded += sum(a != b for a, b in zip(old[i1:i2], new[j1:j2]))
        else:
            lines += [f"-{x}" for x in old[i1:i2]] + [f"+{x}" for x in new[j1:j2]]
            removed += old[i1:i2]
    return source, lines, folded, removed


def staged_items(cfg: dict) -> tuple[list[dict], int]:
    """The dream's pending changes in staging, one per card, and the number of other pending changes."""
    ws = cfg["memory"]["workspace"]
    with Workspace(ws) as engine, engine._reading():
        pending = engine.diff()["items"]
        return _staged_items(ws, pending, engine.index.catalogs(), coverage.world(engine, ws, pending))


def _staged_items(ws, pending, catalogs, cards):
    items = []
    for it in pending:
        reasons = [c.get("reason") or "" for c in it.get("changes", [])]
        if not reasons or not all(r.startswith(gate.DREAM_PREFIXES) for r in reasons):
            continue  # staged by another flow (news-agent's invest/*, a session's change to an always-loaded card)
        source, diff, folded, removed = card_diff(ws, it, catalogs)
        refs = it.get("references", {})
        items.append({"id": it["id"], "address": it["address"], "sha256": it["staged_sha256"],
                      "change_ids": it.get("change_ids", []), "text": staged_text(ws, it["id"]),
                      "create": it["change"] == "create", "source": source, "reasons": list(dict.fromkeys(reasons)),
                      "diff": diff, "folded": folded, "refs": refs.get("extends", []) + refs.get("supersedes", []),
                      "conflict": it.get("conflict"), "lost": coverage.unique(removed, cards)})
    return items, len(pending) - len(items)


def staged_text(ws: Path, card: str) -> str:
    """The staged version's summary and body: what a modification patches ("" for a staged delete)."""
    try:
        return "\n".join(parse_card((ws / "staging" / f"{card}.md").read_text(encoding="utf-8"))[1])
    except (OSError, ValueError):
        return ""


def grouped(items: list[dict], recorded: list[list[str]]) -> list[list[int]]:
    """The items one staged write call changed together (decision 20), as lists of numbers: a split, a merge, links
    fixed with them. Items sharing a call are joined, so a card that two calls changed joins both groups."""
    root = list(range(len(items) + 1))

    def find(n: int) -> int:
        while root[n] != n:
            n = root[n]
        return n

    for ids in recorded:
        ns = [n for n, it in enumerate(items, 1) if set(it["change_ids"]) & set(ids)]
        for n in ns[1:]:
            root[find(n)] = find(ns[0])
    groups = {}
    for n in range(1, len(items) + 1):
        groups.setdefault(find(n), []).append(n)
    return [g for g in groups.values() if len(g) > 1]


def numbered(ns: list[int]) -> str:
    return "、".join(f"#{n}" for n in ns)


def dependencies(items: list[dict]) -> dict[int, list[int]]:
    """#n -> the items whose new card #n refers to: applied without them, its extends / supersedes would dangle."""
    new = {it["address"]: n for n, it in enumerate(items, 1) if it["create"]}
    deps = {n: [new[a] for a in it["refs"] if a in new and new[a] != n] for n, it in enumerate(items, 1)}
    return {n: d for n, d in deps.items() if d}


# ---------------------------------------------------------------- the review mail


def html_page(title: str, body: str) -> str:
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f'<style>{CSS}</style></head><body><div class="page">{body}</div></body></html>')


def reasons(it: dict) -> list[str]:
    """The dream's reasons for one staged item, without the [dream] / [dream-review] prefix."""
    return [text for r in it["reasons"] if (text := r.split("]", 1)[1].strip())]


LOST = "删掉或大改、别的卡里找不到原文的内容"


def listed(n: int, it: dict) -> str:
    """One change in the mail: number, card, where it comes from, what the dream says it changed and the old lines
    it deletes or rewrites whose text no card keeps (decision 21)."""
    lines = [f"#{n} {it['id']}（{it['source']}）", *(f"   {r}" for r in reasons(it))]
    if it.get("lost"):
        shown, more = coverage.listed(it["lost"])
        lines += [f"   {LOST}：", *(f"   · {x}" for x in shown), *([f"   （另有 {more} 行）"] if more else [])]
    return "\n".join(lines)


def listed_html(n: int, it: dict) -> str:
    head = (f'<div><span class="num">#{n}</span><code>{html.escape(it["id"])}</code> '
            f'<span class="src">（{html.escape(it["source"])}）</span></div>')
    body = "".join(f'<p class="reason">{MD.renderInline(r)}</p>' for r in reasons(it))
    if it.get("lost"):
        shown, more = coverage.listed(it["lost"])
        rows = "".join(f"<li>{MD.renderInline(x)}</li>" for x in shown) + (f"<li>另有 {more} 行</li>" if more else "")
        body += f'<div class="lost">{LOST}：<ul>{rows}</ul></div>'
    return f'<div class="item">{head}{body}</div>'


def diff_text(n: int, it: dict) -> str:
    """One change in the diff attachment."""
    lines = [f"━━ #{n} {it['id']}（{it['source']}）", *(f"reason：{r}" for r in it["reasons"]),
             *(it["diff"] or ["（内容没有变化）"])]
    if it["folded"]:
        lines.append(f"另有 {it['folded']} 行只是链接补上了 slice 前缀，文字没变。")
    return "\n".join(lines)


def howto(items: bool, todos_open: bool) -> tuple[str, str]:
    """How to reply: the examples and the notes under them, for what this mail lists."""
    examples = [*(HOWTO_EXAMPLES.splitlines() if items else []), *([TODO_EXAMPLE] if todos_open else [])]
    tail = "".join([*([HOWTO_TAIL] if items else []), *([TODO_TAIL] if todos_open else [])])
    return "\n".join(examples), tail


def review_mail(run_id: str, status: str, items: list[dict], others: int, report: str, diffs: bool = False,
                todos_open: int = 0, groups: list[list[int]] = ()) -> tuple[str, str, str, tuple[str, str] | None]:
    """Subject, plain text, rendered HTML and, with diffs, the attachment (file name, text) of the mail that lists
    the pending changes by number and says how to close the open todos (the report lists them), or reports a failed
    run. The per-card diffs go only into the attachment."""
    waits = [*([f"{len(items)} 处改动待审"] if items else []), *([f"{todos_open} 件事待处理"] if todos_open else [])]
    subject = f"[{mail.SUBJECT_TAG} {run_id}] " + ("，".join(waits) if waits else status)
    if waits and status != "ok":
        subject += f" · {status}"
    status_line = f"MindSlice dream {run_id}：" + ("运行正常。" if status == "ok"
                                                  else f"运行没有成功（{status}），checkpoint 没有推进，下次重来。")
    head = [status_line]
    html_parts = [f'<p>{html.escape(status_line)}</p>' if status == "ok"
                  else f'<div class="warn">{html.escape(status_line)}</div>']
    attachment = None
    if items or todos_open:
        intro = " ".join([
            *([f"staging 里有 {len(items)} 处 dream 的改动等你审阅（包括以前没处理完的），回复时用下面清单里的编号。"]
              if items else []),
            *([f"有 {todos_open} 件事要你处理（T 开头的编号，见运行报告里的「需要你处理的事」）。"] if todos_open else []),
            "这封邮件取代之前的审阅邮件。"])
        examples, tail = howto(bool(items), bool(todos_open))
        head += [intro, "直接回复这封邮件，写明编号和怎么处理，例如：\n"
                 + "\n".join(f"  {line}" for line in examples.splitlines()) + f"\n{tail}"]
        html_parts += [
            f"<p>{html.escape(intro)}</p>",
            '<div class="howto"><div>直接回复这封邮件，写明编号和怎么处理，例如：</div>'
            f'<pre>{html.escape(examples)}</pre><div>{html.escape(tail)}</div></div>',
        ]
        if diffs:
            attachment = (f"dream-{run_id}-diff.txt", "\n\n".join(diff_text(n, it) for n, it in enumerate(items, 1)) + "\n")
            head.append(f"每处改动的 diff 在附件 {attachment[0]} 里。")
            html_parts.append(f"<p>每处改动的 diff 在附件 <code>{html.escape(attachment[0])}</code> 里。</p>")
        group_of = {n: g for g in groups for n in g}
        warns = [f"#{n} 暂存之后这张卡又被改过（{it['conflict']}），这处改动是照旧版本写的，批准不了，"
                 f"只能放弃（回复「{numbered(group_of.get(n, [n]))} 放弃」）。"
                 for n, it in enumerate(items, 1) if it.get("conflict")]
        warns += [f"{numbered(g)} 是 dream 的同一次写入（拆分、合并，或连同要改的链接），要一起批准或一起放弃；"
                  "只处理其中几处的话，这几处都保持待审。" for g in groups]
        warns += [f"#{n} 依赖 {numbered(deps)}：要一起批准，只批准 #{n} 的话它会保持待审。"
                  for n, deps in dependencies(items).items()]
        for line in warns:
            head.append(line)
            html_parts.append(f'<div class="warn">{html.escape(line)}</div>')
    if others:
        line = f"另有 {others} 处暂存改动不是 dream 的，不在这封邮件里，用 /mindslice:review 审阅。"
        head.append(line)
        html_parts.append(f'<p class="src">{html.escape(line)}</p>')
    parts = ["\n\n".join(head)]
    if items:
        parts.append("━━ 待审改动\n\n" + "\n\n".join(listed(n, it) for n, it in enumerate(items, 1)))
        html_parts.append("<h2>待审改动</h2>" + "".join(listed_html(n, it) for n, it in enumerate(items, 1)))
    if body_md := report.strip():
        parts.append("━━ 运行报告\n\n" + body_md)
        html_parts.append("<hr>" + ("" if body_md.startswith("#") else "<h2>运行报告</h2>") + MD.render(body_md))
    return subject, "\n\n".join(parts) + "\n", html_page(subject, "\n".join(html_parts)), attachment


def notify(cfg: dict, run_id: str, status: str, report: Path | None, force: bool = False,
           new_todos: bool = False) -> str:
    """After a run, with the lock held: mail the dream's pending changes and open todos, or the failed run. Returns
    what happened.

    Not sent when the run is ok and nothing is pending or open, or (unless forced, or the run added a todo) when the
    last review mail listed exactly the same staged versions."""
    if not cfg["mail"]["to"]:
        return "off"
    try:  # whatever goes wrong here must not cost the run its record
        items, others = staged_items(cfg)
        state = gate.load_state(cfg["paths"]["state"])
        open_todos = [t["id"] for t in state.get("todos", {}).get("open", [])]
        box = state.setdefault("mail", {})
        current = box.get("review")
        mailed = [(i["id"], i["sha256"], i.get("change_ids")) for i in (current or {}).get("items", []) if i["state"] == "pending"]
        same = [(i["id"], i["sha256"], i["change_ids"]) for i in items] == mailed
        if status == "ok" and (not (items or open_todos) or (not force and not new_todos and same)):
            return "not needed"
        text = report.read_text(encoding="utf-8") if report and report.exists() else ""
        groups = grouped(items, state.get("groups", []))
        subject, body, page, attachment = review_mail(
            run_id, status, items, others, text, cfg["mail"].get("attach_diff", False), len(open_todos), groups)
        msg = mail.compose(cfg, subject, body, page, attachment=attachment)
        mail.send(cfg, msg)
    except Exception as e:
        return f"failed: {type(e).__name__}: {e}"
    if items or open_todos:  # a mail with neither (a failed run) leaves the current review as it is
        if current:
            box["superseded"] = (box.get("superseded", []) + [current["message_id"]])[-30:]
        box["review"] = {"message_id": str(msg["Message-ID"]), "subject": subject, "run_id": run_id,
                         "sent": session.now_iso(),
                         "items": [{"n": n, "id": it["id"], "sha256": it["sha256"], "change_ids": it["change_ids"],
                                    "state": "pending"}
                                   for n, it in enumerate(items, 1)],
                         "groups": groups, "todos": open_todos}
        gate.save_state(cfg["paths"]["state"], state)
    return f"sent: {subject}"


def send_now(cfg: dict) -> str:
    """`mail --send`: mail the pending dream changes now, even if the last review mail listed the same ones."""
    with session.locked(cfg, wait=False) as free:
        if not free:
            return "dream 正在运行，稍后再试"
        latest = cfg["paths"]["runs"] / "latest.md"
        run_id = latest.resolve().parent.name if latest.exists() else datetime.now().strftime("%Y%m%d-%H%M%S")
        return notify(cfg, run_id, "ok", latest, force=True)


# ---------------------------------------------------------------- the reply


def waiting(cfg: dict) -> bool:
    """Whether the current review mail still lists a change that is staged as it was mailed, or a todo still open."""
    state = gate.load_state(cfg["paths"]["state"])
    review = state.get("mail", {}).get("review")
    if not review:
        return False
    if set(review.get("todos", [])) & {t["id"] for t in state.get("todos", {}).get("open", [])}:
        return True
    staged = {it["id"]: it["staged_sha256"] for it in gate.mindslice_json(cfg, "diff")["items"]}
    return any(i["state"] == "pending" and staged.get(i["id"]) == i["sha256"] for i in review["items"])


def poll(cfg: dict) -> list[str]:
    """The mail timer: carry out the user's replies to the current review mail; returns log lines. With nothing left
    to review it returns at once, without connecting to the mail server."""
    if not cfg["mail"]["to"]:
        return []
    if "outbox" not in gate.load_state(cfg["paths"]["state"]).get("mail", {}) and not waiting(cfg):
        return []
    with session.locked(cfg, wait=False) as free:
        if not free:
            return ["dream 正在运行，这一轮跳过"]
        state = gate.load_state(cfg["paths"]["state"])
        box = state.get("mail", {})
        if receipt := box.get("outbox"):
            mail.send(cfg, message_from_string(receipt, policy=policy.default))
            del box["outbox"]
            gate.save_state(cfg["paths"]["state"], state)
        if not waiting(cfg):
            return []
        review = box["review"]
        days = (datetime.now(timezone.utc) - datetime.fromisoformat(review["sent"])).days + 2
        lines = []
        for msg in mail.fetch(cfg, days, skip=set(box.get("handled", []))):
            refs = set(mail.ids(msg["References"], msg["In-Reply-To"]))
            if review["message_id"] in refs:
                answer, line = handle(cfg, review, msg, state.setdefault("todos", {}))
            elif refs & set(box.get("superseded", [])):
                subject = str(msg["Subject"])
                answer = mail.compose(cfg, subject if subject.lower().startswith("re:") else f"Re: {subject}",
                                      SUPERSEDED.format(subject=review["subject"]), reply_to=msg)
                line = "回复的是被取代的审阅邮件，已请用户回复最新那封"
            else:
                continue  # another thread that matched the search
            box["handled"] = (box.get("handled", []) + [str(msg["Message-ID"]).strip()])[-200:]
            box["outbox"] = answer.as_string()
            gate.save_state(cfg["paths"]["state"], state)  # before the answer goes out: no reply is executed twice
            mail.send(cfg, answer)
            del box["outbox"]
            gate.save_state(cfg["paths"]["state"], state)
            lines.append(line)
        return lines


def decisions(text: str | None) -> dict | None:
    """The {"decisions": [...]} object in the session's final answer, bare or inside a code fence."""
    decoder = json.JSONDecoder()
    for start in (i for i, ch in enumerate(text or "") if ch == "{"):
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("decisions"), list):
            return value
    return None


def handle(cfg: dict, review: dict, msg, open_todos: dict) -> tuple:
    """One reply to the current review mail: a session reads it, the program executes, the confirmation is composed.
    The items' states in review, and the todos the reply closes (in state's todos), follow; the record is kept in
    runs/<time>-review/."""
    ws = cfg["memory"]["workspace"]
    run_dir = session.new_run_dir(cfg["paths"]["runs"], "-review")
    staged = {it["id"]: it for it in staged_items(cfg)[0]}
    items = []
    for i in review["items"]:
        it = staged.get(i["id"])
        actual = i["state"] != "pending" or (it is not None and it["sha256"] == i["sha256"])
        items.append({"n": i["n"], "card": i["id"], "state": i["state"] if actual else "changed",
                      "diff": "\n".join(it["diff"]) if it else "",
                      "staged": it["text"] if actual and i["state"] == "pending" else ""})
    still_open = {t["id"]: t for t in open_todos.get("open", [])}
    mailed = [{"id": tid, "text": still_open[tid]["text"] if tid in still_open else "",
               "state": "open" if tid in still_open else "closed"} for tid in review.get("todos", [])]
    write_json(run_dir / "input.json", {"reply": mail.reply_text(msg), "items": items, "todos": mailed})
    prompt = session.render(PROMPT.read_text(encoding="utf-8"), input=run_dir / "input.json")
    (run_dir / "prompt.md").write_text(prompt, encoding="utf-8")

    start = gate.position(gate.history(ws))
    res = session.launch(cfg, run_dir, prompt, cfg["mail"]["timeout_minutes"])
    events = gate.after(gate.history(ws), start)
    answer = decisions(session.final_text(res["output"])) if res["status"] == "ok" else None
    closed = {}
    if answer is None:
        why = res["status"] if res["status"] != "ok" else "解读结果里没有决定"
        results, note = {}, f"没能读懂这封回复（{why}），这次什么都没执行，请再回复一次。"
    elif events:  # the session was only to read; anything it may have written makes its decisions suspect
        results, note = {}, f"解读回复期间记忆库里出现了 {len(events)} 条写入，为安全起见这次什么都没执行，请再回复一次。"
    else:
        sha = {card: it["sha256"] for card, it in staged.items()}
        results, note = execute(cfg, review, answer["decisions"], sha), str(answer.get("message") or "")
        closed = close_todos(review, answer["decisions"], open_todos)
    subject = f"Re: {review['subject']}"
    text, page = confirmation(cfg, review, results, note, subject, closed, open_todos)
    (run_dir / "report.md").write_text(text, encoding="utf-8")
    write_json(run_dir / "meta.json", {"reply": str(msg["Message-ID"]).strip(), "status": res["status"],
                                       "session_id": res["session_id"], "events": len(events), "decisions": answer,
                                       "results": results, "todos": closed})
    counts = Counter(outcome for outcome, _ in results.values())
    done = [*(f"{OUTCOMES[o]} {counts[o]}" for o in OUTCOMES if counts[o]),
            *([f"关掉待办 {sum(1 for ok, _ in closed.values() if ok)}"] if any(ok for ok, _ in closed.values()) else [])]
    line = "处理了一封回复：" + ("，".join(done) or note)
    return mail.compose(cfg, subject, text, page, reply_to=msg), line


def close_todos(review: dict, decided: list, open_todos: dict) -> dict[str, tuple[bool, str]]:
    """The reply's decisions on the todos this mail listed: {id: (closed, what happened)}."""
    actions = {"done": "done", "dismiss": "dismissed"}
    out = {}
    for d in decided:
        if not isinstance(d, dict) or not isinstance(d.get("todo"), str):
            continue
        tid, action = d["todo"].strip().upper(), d.get("action")
        if tid not in review.get("todos", []):
            out[tid] = (False, "不是这封邮件里列的事")
        elif action not in actions:
            out[tid] = (False, str(d.get("note") or "没看出是已处理还是不管，保持待处理"))
        elif todos.close(open_todos, tid, actions[action], " ".join(str(d.get("quote") or "").split())[:200]):
            out[tid] = (True, todos.OUTCOMES[actions[action]])
        else:
            out[tid] = (False, "已经关掉了")
    return out


def modify(engine: Workspace, item: dict, edits, quote) -> str | None:
    """The user's change, as a patch on the staged version; the item follows the new version. Returns why it failed."""
    if not isinstance(edits, list) or not edits or not all(isinstance(e, dict) and isinstance(e.get("old"), str) and isinstance(e.get("new"), str)
                            for e in edits):
        return "解读结果里没有可执行的替换"
    reason = f"{REVIEW_PREFIX} 用户回复审阅邮件：{' '.join(str(quote or '').split())[:200]}"
    try:
        result = engine.write(item["id"], op="patch", edits=edits, stage=True, reason=reason, if_match=item["sha256"])
    except MindSliceError as exc:
        return str(exc)
    item["sha256"] = result["sha256"]
    return None


def conflict_text(conflict: dict, numbers: dict[str, int], group_of: dict[int, list[int]]) -> str:
    if conflict.get("reason") == "dependency":
        target = conflict.get("target", "")
        n = numbers.get(gate.card_path(target))
        return f"它引用的 {target}" + (f"（#{n}）" if n else " ") + "还没生效，要一起批准"
    if conflict.get("reason") == "precondition":  # the live card changed after the dream staged this change
        n = numbers.get(gate.card_path(conflict.get("address") or ""))
        return (f"暂存之后这张卡又被改过（{conflict.get('detail')}），这处改动是照旧版本写的，批准不了，"
                f"只能放弃（回复「{numbered(group_of.get(n, [n]))} 放弃」）")
    return conflict.get("detail") or conflict.get("reason") or "冲突"


def execute(cfg: dict, review: dict, decided: list, staged: dict[str, str]) -> dict[int, tuple[str, str]]:
    """Carry out the decisions on the items of this mail whose staged version is still the one mailed (or the one an
    earlier reply's modification left). Returns {n: (outcome, detail)} for every item the decisions name."""
    with Workspace(cfg["memory"]["workspace"]) as engine, engine.lock.exclusive():
        snapshot = engine.diff()
        current = {it["id"]: it for it in snapshot["items"]}
        matched = {}
        for item in review["items"]:
            card = item["id"]
            if card in staged and card in current and current[card]["staged_sha256"] == staged[card]:
                if "change_ids" not in item or current[card].get("change_ids", []) == item["change_ids"]:
                    matched[card] = staged[card]
        return _execute_locked(engine, review, decided, matched)


def _execute_locked(engine, review, decided, staged):
    by_n = {i["n"]: i for i in review["items"]}
    groups = review.get("groups", [])
    group_of = {n: g for g in groups for n in g}
    results, wanted, edits, modified = {}, {}, {}, set()
    counts = Counter(d["n"] for d in decided if isinstance(d, dict) and type(d.get("n")) is int)
    for d in decided:
        item = by_n.get(d["n"]) if isinstance(d, dict) and type(d.get("n")) is int else None
        if item is None:
            continue
        n, action = item["n"], d.get("action")
        if item["state"] != "pending":
            results[n] = ("skipped", f"之前的回复已经处理过（{OUTCOMES[item['state']]}）")
        elif counts[n] > 1:
            results[n] = ("skipped", "同一编号出现多个决定，请重新回复")
        elif item["id"] not in staged or staged[item["id"]] != item["sha256"]:
            results[n] = ("skipped", "发信后暂存版本变过，或者已在别处处理，请以最新的审阅邮件为准")
        elif action in ("approve", "discard", "modify"):
            wanted[n] = "discard" if action == "discard" else "approve"
            if action == "modify":
                edits[n] = d
        else:
            results[n] = ("pending", str(d.get("note") or ""))

    def hold(n: int, why: str) -> None:
        """#n stays pending, and the rest of its group with it: one write call's changes go in or out together."""
        wanted.pop(n, None)
        results[n] = ("pending", why)
        for m in group_of.get(n, []):
            if wanted.pop(m, None):
                results[m] = ("pending", f"没生效：和 #{n} 是同一次写入，要一起生效")

    for g in groups:  # decided alike, or not at all
        if len({wanted.get(n) for n in g if by_n[n]["state"] == "pending"}) > 1:
            for n in g:
                if wanted.pop(n, None):
                    results[n] = ("pending", f"{numbered(g)} 是同一次写入，要一起批准或一起放弃，这次都没执行")
    for n, d in edits.items():
        if n not in wanted:
            continue
        if error := modify(engine, by_n[n], d.get("edits"), d.get("quote")):
            hold(n, f"没改成：{error}")
        else:
            modified.add(n)

    numbers = {i["id"]: i["n"] for i in review["items"]}
    snapshot = engine.diff()
    revision = snapshot["revision"]
    for it in snapshot["items"]:
        n = numbers.get(it["id"])
        if n in modified:
            by_n[n]["change_ids"] = it.get("change_ids", [])
    while wanted:
        approve = {by_n[n]["id"]: n for n, a in wanted.items() if a == "approve"}
        discard = [by_n[n]["id"] for n, a in wanted.items() if a == "discard"]
        try:
            engine.review(list(approve), discard, revision=revision)
        except MindSliceError as exc:
            held = {}
            for conflict in exc.details.get("conflicts", []):
                path = gate.card_path(conflict.get("address") or "")
                if path in approve:
                    held.setdefault(approve[path], []).append(conflict_text(conflict, numbers, group_of))
            if not held:
                results.update((n, ("pending", str(exc))) for n in wanted)
                break
            for n in held:
                wanted.pop(n)
            for n, details in held.items():
                hold(n, "没生效：" + "；".join(details))
        else:
            results.update((n, ("modified" if n in modified else "applied" if a == "approve" else "discarded", ""))
                           for n, a in wanted.items())
            break
    for n in modified:
        if results[n][0] == "pending":
            results[n] = ("pending", f"{results[n][1]}（按回复改好的版本留在暂存里）")
    for n, (outcome, _) in results.items():
        if outcome in HANDLED:
            by_n[n]["state"] = outcome
    return results


def confirmation(cfg: dict, review: dict, results: dict, note: str, subject: str = "",
                 closed: dict | None = None, open_todos: dict | None = None) -> tuple[str, str]:
    """The answer in the review thread (plain text and rendered HTML): what took effect (modified cards with their
    final text), what was dropped, what stays pending and why, the todos closed, and what is still waiting."""
    by_n = {i["n"]: i for i in review["items"]}

    def name(n: int) -> str:
        return f"#{n} {by_n[n]['id']}"

    def name_html(n: int) -> str:
        return f'<span class="num">#{n}</span><code>{html.escape(by_n[n]["id"])}</code>'

    done = sorted(results.items())
    out, html_parts = [], []
    if applied := [n for n, (x, _) in done if x == "applied"]:
        out.append(f"{OUTCOMES['applied']}：{'、'.join(name(n) for n in applied)}")
        html_parts.append(f"<p><strong>{OUTCOMES['applied']}</strong>：{'、'.join(name_html(n) for n in applied)}</p>")
    if modified := [n for n, (x, _) in done if x == "modified"]:
        read = gate.mindslice_json(cfg, "read", *[by_n[n]["id"] for n in modified])
        cards = read.get("cards", [read])  # one address reads as the card itself
        for n, card in zip(modified, cards):
            final = f"{card.get('summary', '')}\n\n{(card.get('body') or '').rstrip()}"
            out.append(f"{OUTCOMES['modified']}：{name(n)}，最终文本：\n\n{final}")
            html_parts.append(
                f"<p><strong>{OUTCOMES['modified']}</strong>：{name_html(n)}，最终文本：</p>"
                f"<blockquote>{MD.render(final)}</blockquote>")
    if discarded := [n for n, (x, _) in done if x == "discarded"]:
        out.append(f"{OUTCOMES['discarded']}：{'、'.join(name(n) for n in discarded)}")
        html_parts.append(f"<p><strong>{OUTCOMES['discarded']}</strong>：{'、'.join(name_html(n) for n in discarded)}</p>")
    for o in ("pending", "skipped"):
        if items := [(n, d) for n, (x, d) in done if x == o]:
            out.append(f"{OUTCOMES[o]}：\n" + "\n".join(f"- {name(n)}" + (f"：{d}" if d else "") for n, d in items))
            rows = "".join(f"<li>{name_html(n)}" + (f"：{MD.renderInline(d)}" if d else "") + "</li>" for n, d in items)
            html_parts.append(f"<p><strong>{OUTCOMES[o]}</strong>：</p><ul>{rows}</ul>")
    for ok, label in ((True, "关掉的待办"), (False, "没关掉的待办")):
        if rows := [f"{tid}（{what}）" for tid, (done_, what) in (closed or {}).items() if done_ is ok]:
            out.append(f"{label}：{'、'.join(rows)}")
            html_parts.append(f"<p><strong>{label}</strong>：{html.escape('、'.join(rows))}</p>")
    if note:
        out.append(note)
        html_parts.append(MD.render(note))
    left = [f"#{i['n']}" for i in review["items"] if i["state"] == "pending"]
    still = [t["id"] for t in (open_todos or {}).get("open", []) if t["id"] in review.get("todos", [])]
    tail = "".join([*([f"还有 {len(left)} 处待审：{'、'.join(left)}。" if left else "这封审阅邮件里的改动都处理完了。"]
                       if review["items"] else []),
                     *([f"还有 {len(still)} 件事待处理：{'、'.join(still)}。"] if still else []),
                     *(["直接回复这封邮件继续。"] if left or still else [])])
    out.append(tail)
    html_parts.append(f"<p>{html.escape(tail)}</p>")
    return "\n\n".join(out) + "\n", html_page(subject, "\n".join(html_parts))
