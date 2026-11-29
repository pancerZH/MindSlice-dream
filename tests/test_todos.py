import json
import subprocess
from pathlib import Path

from conftest import commit, ms
from mindslice_dream import cli, gate, review, runner, session, todos
from test_review import box, reply, reviewer, seen, text  # noqa: F401  (box is a fixture)

WHY = "User asked to record it."
FIREWALL = {"text": "两张卡对防火墙的说法不一，要 sudo 才查得到，请确认。", "evidence": "配置文件里是关闭的"}
TIMER = {"text": "demo.timer 停着，等任务结束后恢复。"}


def again(ws: Path) -> None:
    """Another session's new card, so the next night has something to do (the fake dream patches it)."""
    ms(ws, "write", "projects/demo/second", "--title", "Second", "--summary", "Another card.",
       "--content", "- State: uncommitted.", "--reason", WHY)


def test_new_items_are_numbered_kept_and_listed(cfg, monkeypatch):
    monkeypatch.setenv("FAKE_TODOS", json.dumps({"new": [FIREWALL, TIMER, {"text": " "}]}))
    meta = runner.run(cfg)
    assert meta["status"] == "ok" and meta["todos_added"] == ["T1", "T2"]
    assert meta["todos_refused"] == ["一条新待办没写 text"]
    state = gate.load_state(cfg["paths"]["state"])["todos"]
    assert [(t["id"], t["text"], t["run"]) for t in state["open"]] == [
        ("T1", FIREWALL["text"], meta["run_id"]), ("T2", TIMER["text"], meta["run_id"])]
    report = Path(meta["report"]).read_text()
    section = report[report.index("## 需要你处理的事（程序整理）"):report.index("## 脚本检查")]
    assert f"- **T1**（{meta['run_id']} 提出，本次新增）：{FIREWALL['text']}\n  - 依据：配置文件里是关闭的" in section
    assert "一条新待办没写 text" in section

    # the next night the dream gets them to re-check; one it found resolved is closed, an unknown id is refused
    assert gate.evaluate(cfg, gate.load_state(cfg["paths"]["state"]), gate.snapshot(cfg))["todos"]["open"] == [
        {"id": "T1", "text": FIREWALL["text"]}, {"id": "T2", "text": TIMER["text"]}]
    monkeypatch.setenv("FAKE_TODOS", json.dumps({"resolved": [{"id": "t2", "evidence": "is-active: active"},
                                                              {"id": "T9", "evidence": "x"}]}))
    again(cfg["memory"]["workspace"])
    meta = runner.run(cfg)
    assert meta["status"] == "ok"
    state = gate.load_state(cfg["paths"]["state"])["todos"]
    assert [t["id"] for t in state["open"]] == ["T1"] and state["next"] == 3
    assert [(t["id"], t["outcome"], t["why"]) for t in state["closed"]] == [("T2", "resolved", "is-active: active")]
    report = Path(meta["report"]).read_text()
    assert "- **T1**（" in report and "本次新增" not in report
    assert f"- T2：{TIMER['text']}（is-active: active）" in report and "T9 不是待处理的事" in report


def test_a_closed_item_the_user_lets_go_is_passed_on_as_dismissed(cfg, monkeypatch):
    monkeypatch.setenv("FAKE_TODOS", json.dumps({"new": [FIREWALL, TIMER]}))
    runner.run(cfg)
    assert todos.show(cfg, "T7", "x") == "T7 不是待处理的事"
    assert "**T2**" in todos.show(cfg, "t1", "防火墙就是关着的", dismiss=True)
    assert todos.show(cfg, "T2", "已经恢复") == "没有待处理的事。"
    task = gate.evaluate(cfg, gate.load_state(cfg["paths"]["state"]), gate.snapshot(cfg))
    assert task["todos"] == {"open": [], "dismissed": [{"text": FIREWALL["text"], "why": "防火墙就是关着的"}]}


def test_items_are_mailed_and_a_reply_closes_them(cfg, box, monkeypatch):
    cfg["dream"]["mode"] = "direct"  # nothing staged: the mail is only for the new items
    monkeypatch.setenv("FAKE_TODOS", json.dumps({"new": [FIREWALL, TIMER]}))
    meta = runner.run(cfg)
    [mailed] = box.received()
    assert mailed["Subject"] == f"[MindSlice dream {meta['run_id']}] 2 件事待处理"
    body = text(mailed)
    assert "有 2 件事要你处理" in body and "T3 已处理，T5 不管" in body and "全部批准" not in body
    assert f"- **T1**（{meta['run_id']} 提出，本次新增）" in body
    assert gate.load_state(cfg["paths"]["state"])["mail"]["review"]["todos"] == ["T1", "T2"]

    # no new item and nothing staged: an ok night after it mails nothing
    with session.locked(cfg):
        assert review.notify(cfg, "20261130-030000", "ok", None) == "not needed"

    reply(box, mailed, "T2 已处理，T1 不管了")
    reviewer(cfg, monkeypatch, {"todo": "T2", "action": "done", "quote": "T2 已处理"},
             {"todo": "T1", "action": "dismiss", "quote": "T1 不管了"}, {"todo": "T8", "action": "done"})
    assert review.poll(cfg) == ["处理了一封回复：关掉待办 2"]
    assert [t["id"] for t in seen(cfg)["todos"]] == ["T1", "T2"]
    state = gate.load_state(cfg["paths"]["state"])["todos"]
    assert state["open"] == []
    assert [(t["id"], t["outcome"], t["why"]) for t in state["closed"]] == [("T2", "done", "T2 已处理"),
                                                                           ("T1", "dismissed", "T1 不管了")]
    confirm = text(box.received()[-1])
    assert "关掉的待办：T2（已处理）、T1（不管）" in confirm and "没关掉的待办：T8（不是这封邮件里列的事）" in confirm
    logins = box.logins
    assert review.poll(cfg) == [] and box.logins == logins  # nothing open any more: no IMAP connection


def test_open_items_keep_the_mail_poll_going(cfg, box, monkeypatch):
    monkeypatch.setenv("FAKE_TODOS", json.dumps({"new": [TIMER]}))
    runner.run(cfg)
    assert box.received()[0]["Subject"].endswith("2 处改动待审，1 件事待处理")
    ms(cfg["memory"]["workspace"], "apply")  # the changes handled elsewhere; the item is still open
    assert review.waiting(cfg)


def test_scanned_repos_are_watched(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / "work" / name / ".git").mkdir(parents=True)
    (tmp_path / "work" / "notes").mkdir()
    (tmp_path / "elsewhere").mkdir()
    watch = {"scan": ["work"], "repos": ["elsewhere"], "exclude": ["work/b"]}
    assert cli.watched(watch, lambda p: (tmp_path / p).resolve()) == [
        (tmp_path / p).resolve() for p in ("elsewhere", "work/a", "work/c")]


def test_a_new_repo_is_watched_without_triggering(cfg, tmp_path):
    runner.run(cfg)
    newer = tmp_path / "newer"
    subprocess.run(["git", "init", "-q", str(newer)], check=True)
    commit(newer, "first")
    cfg["repos"] = [*cfg["repos"], newer]
    task = gate.evaluate(cfg, gate.load_state(cfg["paths"]["state"]), gate.snapshot(cfg))
    assert task["triggers"] == []
    assert [(r["path"], r["changed"]) for r in task["repos"]][-1] == (str(newer), False)
