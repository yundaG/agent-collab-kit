"""collab.py 3.9.0 自测：任务依赖（deps）、完工后追加（followup）、统一的拍板卡片（ask）。只用标准库。

运行：python tests/test_collab_v39.py
在临时目录里装一套 .collab，用假平台（本机 Python）跑真实命令，不碰真实项目。讨论里的 @ 点名在 test_collab_discuss.py。
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"

spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

# 假平台：存下指令和续接的会话；done 把进度写成「待验收」，fail 不写进度、非零退出
FAKE = textwrap.dedent('''
    import datetime, os, sys
    mode, cdir = sys.argv[1], sys.argv[2]
    session = sys.argv[sys.argv.index("--resume") + 1] if "--resume" in sys.argv else ""
    prompt = sys.stdin.read()
    n = len([f for f in os.listdir(cdir) if f.startswith("got-")]) + 1
    open(os.path.join(cdir, "got-%02d.txt" % n), "w", encoding="utf-8").write("session=%s\\n%s" % (session, prompt))
    print("session id: 0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee", flush=True)
    if mode == "fail" or os.path.exists(os.path.join(cdir, "fail-now")):
        sys.exit(1)
    t = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
    open(os.path.join(cdir, "progress", os.environ["COLLAB_AGENT"] + ".md"), "w", encoding="utf-8").write(
        "# 进度\\n\\n## %s 标题\\n\\n- 状态：待验收\\n- 更新时间：%s\\n- 已完成：第 %d 次\\n" % (os.environ["COLLAB_TASK"], t, n))
''')

HEAD = "| 任务 ID | 标题 | 负责人 | 状态 | 前置 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |\n" + "| --- " * 10 + "|\n"
OLD_HEAD = "| 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |\n" + "| --- " * 9 + "|\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                       check=True, capture_output=True)
        self.c = root / ".collab"
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        plats = {m: {"auto": True, "exe": [sys.executable], "prompt_stdin": True,
                     "args": [str(fake), m, str(self.c)] + ([] if m == "nosess" else [{"if": ["session"], "args": ["--resume", "{session}"]}]),
                     "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [], "timeout_seconds": 60}
                 for m in ("done", "fail", "nosess")}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")

    def tearDown(self):
        for i in range(50):
            try:
                return self.tmp.cleanup()
            except PermissionError:
                time.sleep(0.2)

    def cli(self, *a, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        e.update({"PYTHONIOENCODING": "utf-8"}, **(env or {}))
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=e)
        return r.returncode, r.stdout + r.stderr

    def ok(self, *a, **k):
        rc, out = self.cli(*a, **k)
        self.assertEqual(rc, 0, out)
        return out

    def no(self, *a, **k):
        rc, out = self.cli(*a, **k)
        self.assertNotEqual(rc, 0, out)
        return out

    def tasks(self, *rows, head=HEAD):
        """rows：(编号, 状态, 前置[, 备注[, 最近更新]])"""
        out = []
        for r in rows:
            tid, st, dep = r[:3]
            note, upd = (list(r[3:]) + ["无", "2026-12-20 10:00 +08:00"][len(r) - 3:])[:2]
            cells = [tid, "标题" + tid, "fake", st] + ([dep] if head is HEAD else []) + ["目标", "范围", "无", upd, note]
            out.append("| " + " | ".join(cells) + " |\n")
        (self.c / "TASKS.md").write_text("# 任务总表\n\n" + head + "".join(out), encoding="utf-8")

    def scan(self, *extra):
        return self.ok("watch", *extra)

    def got(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.c.glob("got-*.txt"))]

    def runs(self):
        return [r for r in collab.ledger_runs(self.c) if r.get("kind") == "launch"]

    def letters(self, box="user"):
        return [p.read_text(encoding="utf-8") for p in sorted((self.c / "inbox" / box).glob("*.md")) if p.name.lower() != "readme.md"]


class DepsTest(Base):
    def test_ready_reported_once_when_all_delivered(self):
        self.tasks(("T-001", "已交付", "无"), ("T-002", "待验收", ""), ("T-003", "待派", "T-001、T-002"), ("T-004", "待派", "T-003"))
        self.assertNotIn("前置", self.scan())
        self.assertIn("前置 T-001（已交付）、T-002（待验收）", self.ok("status"))
        self.assertIn("没有现在可以派的任务", self.ok("deps", "--ready"))
        out = self.no("launch", "T-003", "fake", "--platform", "done")
        self.assertIn("前置 T-002 还没通过（待验收）", out)
        self.assertEqual(self.runs(), [])
        self.tasks(("T-001", "已交付", "无"), ("T-002", "已交付", ""), ("T-003", "待派", "T-001、T-002"), ("T-004", "待派", "T-003"))
        out = self.scan()
        self.assertIn("T-003「标题T-003」的前置都通过了（T-001、T-002），可以派给 fake", out)
        self.assertNotIn("T-004", out)
        self.assertEqual(self.scan(), "")          # 只提醒一次
        self.assertEqual(self.runs(), [])          # 只提醒，不自动派
        self.assertIn("T-003", self.ok("deps", "--ready"))
        (self.c / "results" / "T-001").mkdir(parents=True)
        self.ok("launch", "T-003", "fake", "--platform", "done")
        self.assertIn("前置任务（先读它们的产物", self.got()[0])
        self.assertIn("产物 `.collab/results/T-001/`", self.got()[0])
        self.assertNotIn("T-003", self.ok("deps", "--ready"))
        self.scan()
        self.assertNotIn("前置都通过", self.ok("watch", "alerts"))   # 派出去以后消息自动关

    def test_verified_alone_is_not_accepted_and_later_refuted_reopens(self):
        self.tasks(("T-001", "待验收", ""), ("T-002", "待派", "T-001"))
        v = self.c / "results" / "T-001" / "verify" / "latest.json"
        collab.write_json(v, {"verdict": "verified", "time": collab.iso(collab.now())})
        self.assertNotIn("可以派给", self.scan())
        self.assertIn("等协调者确认", self.ok("deps", "T-002"))
        self.tasks(("T-001", "已交付", ""), ("T-002", "待派", "T-001"))
        collab.write_json(v, {"verdict": "refuted", "time": collab.iso(collab.now())})      # 比总表更新得晚
        self.assertIn("等前置", self.ok("deps", "T-002"))
        self.tasks(("T-001", "已交付", ""), ("T-002", "待派", "T-001"))
        collab.write_json(v, {"verdict": "refuted", "time": "2026-12-19T10:00:00+08:00"})    # 用户之后仍拍板交付
        self.assertIn("可以派", self.ok("deps", "T-002"))

    def test_old_table_notes_and_started(self):
        self.tasks(("T-001", "已交付", ""), ("T-002", "进行中", "", "前置：T-001；用 A 方案"), ("T-003", "进行中", "", "和 T-001 有关"), head=OLD_HEAD)
        out = self.scan()
        self.assertIn("T-002", out)                # 老表没有「前置」栏，写在备注里也认；没派过的「进行中」算没开工
        self.assertNotIn("T-003", out)
        (self.c / "progress" / "x.md").write_text("## T-002 标题\n\n- 状态：进行中\n", encoding="utf-8")
        self.assertIn("已开工", self.ok("deps", "T-002"))
        self.tasks(("T-001", "进行中", ""), ("T-002", "进行中", "", "前置：T-001"), head=OLD_HEAD)
        self.assertIn("已经开工，照派", self.ok("launch", "T-002", "fake", "--platform", "done"))   # 已开工的不拦

    def test_bad_deps_reported(self):
        self.tasks(("T-001", "待派", "T-002"), ("T-002", "待派", "T-001"), ("T-003", "待派", "T-099"), ("T-004", "待派", "等通知"),
                   ("T-005", "已交付", "T-098"), ("T-006", "暂停", "T-005"))
        out = self.scan()
        for x in ("成环：T-001 → T-002 → T-001", "T-099 不在 TASKS.md", "认不出任务编号"):
            self.assertIn(x, out)
        self.assertNotIn("T-098", out)
        self.assertNotIn("T-006", out)
        self.no("launch", "T-003", "fake", "--platform", "done")
        self.ok("launch", "T-003", "fake", "--platform", "done", "--force")

    def test_adhoc_as_dep_and_dispatch_template_clean(self):
        self.ok("adhoc", "先查一下", "--id", "manual-codex")
        mid = collab.adhoc_rows(self.c)[0]["任务 ID"]
        disp = next((self.c / "dispatch").glob(mid + "*")).read_text(encoding="utf-8")
        self.assertNotIn("{deps_note}", disp)
        self.tasks(("T-001", "待派", mid))
        self.assertIn("等前置", self.ok("deps", "T-001"))
        self.ok("adhoc", "done", mid, "--summary", "好了")
        self.assertIn("可以派", self.ok("deps", "T-001"))


class FollowupTest(Base):
    def first(self, platform="done", *extra):
        self.tasks(("T-001", "进行中", ""))
        (self.no if platform == "fail" else self.ok)("launch", "T-001", "fake", "--platform", platform, *extra)
        return self.runs()[0]

    def test_followup_resumes_session_with_only_new_request(self):
        r = self.first()
        self.tasks(("T-001", "已交付", ""))
        out = self.ok("followup", "T-001", "再加一个", "导出按钮", "--from", "用户")
        self.assertIn("改回「进行中」", out)
        got = self.got()[1]
        self.assertTrue(got.startswith("session=" + r["session"]), got[:80])
        for x in ("再加一个 导出按钮", "完工后的追加要求", "会话已经续上", "改回「待验收」", "dispatch"):
            self.assertIn(x, got)
        self.assertNotIn("目标与交付物：", got)     # 不重发原任务
        n = self.runs()[-1]
        self.assertEqual((n["followup_of"], n["outcome"], n["platform"]), (r["run_id"], "ok", "done"))
        self.assertIn("追加自 " + r["run_id"], self.ok("runs"))
        # 可以接着再追加；旧运行ID 会指到最近一次；原任务指令一直指最初那份
        out = self.ok("followup", r["run_id"], "第二次追加")
        self.assertIn("之后还有更新的运行", out)
        self.assertEqual(self.runs()[-1]["followup"]["prompt_file"], r["prompt_file"])
        self.assertEqual(len(list((self.c / "dispatch").glob("T-001-fake-followup-*.md"))), len({x["prompt_file"] for x in self.runs()[1:]}))

    def test_refused_cases(self):
        self.no("followup", "T-009", "x")
        self.first("fail")
        out = self.no("followup", "T-001", "x")
        self.assertIn("先 `retry", out)
        self.no("followup", "T-001")
        rid = collab.new_run_id("T-001", "fake")
        collab.ledger_append(self.c, {"run_id": rid, "kind": "launch", "task": "T-001", "agent": "fake", "platform": "done",
                                      "status": "running", "start": collab.iso(collab.now() + collab.dt.timedelta(seconds=2))})
        self.assertIn("steer " + rid, self.no("followup", "T-001", "x"))

    def test_two_agents_need_agent(self):
        self.first()
        self.ok("launch", "T-001", "other", "--platform", "done")
        self.assertIn("--agent", self.no("followup", "T-001", "x"))
        self.ok("followup", "T-001", "x", "--agent", "fake")
        self.assertEqual(self.runs()[-1]["agent"], "fake")

    def test_no_session_platform_reads_progress(self):
        self.first("nosess")
        self.ok("followup", "T-001", "再来")
        self.assertIn("这是新开的会话", self.got()[1])
        self.assertIn(".collab/progress/fake.md", self.got()[1])

    def test_failed_followup_not_mistaken_as_done_and_retry_keeps_request(self):
        self.first()
        (self.c / "fail-now").write_text("", encoding="utf-8")
        self.no("followup", "T-001", "补一个空状态页")
        f = self.runs()[-1]
        self.assertEqual(f["outcome"], "failed")
        # 进度还是上一轮的「待验收」，不能当成追加也做完了
        self.assertEqual(collab.watch_decide(self.c, {"task": "T-001", "agent": "fake"}, f)[0], "resume")
        (self.c / "fail-now").unlink()
        p = self.c / "progress" / "fake.md"     # 进度时间改旧：续跑时算「没有新进度」，走整段重发
        p.write_text(p.read_text(encoding="utf-8").replace("更新时间：20", "更新时间：19"), encoding="utf-8")
        out = self.ok("retry", f["run_id"])
        self.assertIn("重发追加要求", out)
        self.assertIn("补一个空状态页", self.got()[-1])
        self.assertNotIn("目标与交付物：", self.got()[-1])
        last = self.runs()[-1]
        self.assertEqual(last["followup"]["text"], "补一个空状态页")
        self.assertEqual(collab.watch_decide(self.c, {"task": "T-001", "agent": "fake"}, last)[0], "done")

    def test_unread_steer_carried_and_dry_run(self):
        r = self.first()
        self.assertIn("followup", self.ok("steer", r["run_id"], "忘了说：要中文"))
        out = self.ok("followup", "T-001", "x", "--dry-run")
        self.assertIn("未运行", out)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual(list((self.c / "dispatch").glob("*followup*")), [])
        self.ok("followup", "T-001", "x")
        self.assertIn("忘了说：要中文", self.got()[-1])


class AskTest(Base):
    ARGS = ("--background", "PR 过了测试，但没跑全量", "--option", "A. 现在合并：今天能上线", "--option", "先跑全量：晚两小时", "--recommend", "b", "--why", "改动碰了账本")

    def test_ask_card_dedupe_answer(self):
        self.ok("ask", "要不要现在合并？", *self.ARGS, "--task", "T-001", "--from", "coord")
        t = self.letters()[0]
        self.assertTrue(t.startswith("# 需要你决定 Q-001：要不要现在合并？"), t)
        for x in ("- 背景：PR 过了测试", "- A. 现在合并：今天能上线\n", "- B. 先跑全量：晚两小时（推荐）", "推荐 B：改动碰了账本", "回「Q-001 B」"):
            self.assertIn(x, t)
        self.assertIn("已经问过", self.no("ask", "要不要现在合并？", *self.ARGS))
        self.assertIn("Q-001（追问", self.ok("ask", "list"))
        board = self.ok("status")
        self.assertIn("## 等用户拍板", board)
        self.assertIn("ask answer Q-001", board)
        # 被唤醒的一次性会话看得到问过什么、选项是什么意思
        p = self.ok("wake", "prompt")
        self.assertIn("在等用户答复的", p)
        self.assertIn("B 先跑全量", p)
        self.no("ask", "answer", "Q-001")
        self.no("ask", "answer", "Q-001", "C")
        self.ok("ask", "answer", "Q-001", "b", "--text", "B", "--source", "飞书 12-22")
        dec = (self.c / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn("要不要现在合并？：选 B（先跑全量：晚两小时）；原话：B", dec)
        self.assertIn("已答复", self.no("ask", "answer", "Q-001", "A"))
        self.assertNotIn("在等用户答复的", self.ok("wake", "prompt"))
        self.assertIn("没有在等", self.ok("ask", "list"))
        self.ok("ask", "要不要现在合并？", *self.ARGS)          # 答复过以后可以再问，编号递增
        self.ok("ask", "answer", "Q-002", "--text", "先别动，等我回来")
        self.ok("ask", "第三个？", *self.ARGS)
        self.ok("ask", "cancel", "Q-003", "--reason", "不用了")
        self.assertIn("已取消", self.ok("ask", "list", "--all"))

    def test_missing_parts_refused(self):
        self.assertIn("--background", self.no("ask", "x？", "--option", "a", "--option", "b", "--recommend", "A", "--why", "w"))
        self.assertIn("--why", self.no("ask", "x？", "--background", "b", "--option", "a", "--option", "b", "--recommend", "A"))
        self.assertIn("2 到 4 个选项", self.no("ask", "x？", "--background", "b", "--option", "a", "--recommend", "A", "--why", "w"))
        self.no("ask", "x？", "--background", "b", "--option", "a", "--option", "b", "--recommend", "D", "--why", "w")
        self.assertEqual(self.letters(), [])

    def channel(self):
        rec = Path(self.tmp.name) / "push.py"
        rec.write_text("import sys, json\nopen(sys.argv[1], 'a', encoding='utf-8').write(json.dumps(sys.argv[2:], ensure_ascii=False) + '\\n')\n"
                       "import os\nsys.exit(1 if os.path.exists(sys.argv[1] + '.fail') else 0)\n", encoding="utf-8")
        out = Path(self.tmp.name) / "pushed.txt"
        (self.c / "watchdog.json").write_text(json.dumps({"notify": {"command": [sys.executable, str(rec), str(out), "{title}", "{body}"]}}), encoding="utf-8")
        return out, lambda: [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []

    def test_ask_pushed_once(self):
        _, pushed = self.channel()
        self.ok("ask", "要不要现在合并？", *self.ARGS)
        self.assertEqual(len(pushed()), 1)
        self.assertIn("- B. 先跑全量：晚两小时（推荐）", pushed()[0][1])
        self.scan()
        self.assertEqual(len(pushed()), 1)        # 推送过的，巡检不再报

    def dispute(self, tid, *extra):
        self.ok("dispute", "open", tid, "--agent", "fake", "--kind", "risk", "--text", "会删数据，" + tid, "--proposal", "改成归档", "--escalate", *extra)

    def test_scan_pushes_each_decision_separately(self):
        out, pushed = self.channel()
        self.tasks(("T-001", "进行中", ""), ("T-002", "进行中", ""), ("T-003", "待派", "T-099"))
        self.dispute("T-001")
        self.dispute("T-002")
        self.scan()
        p = pushed()
        self.assertEqual(len(p), 3, p)            # 其他消息一条汇总，两件要拍板的各一条
        cards = [x for x in p if x[0].startswith("需要你决定")]
        self.assertEqual(len(cards), 2)
        self.assertIn("- A. 按工作者 fake 的意见做：改成归档（推荐）", cards[0][1])
        self.assertNotIn("T-002", cards[0][1])
        self.assertNotIn("需要你决定", [x for x in p if x not in cards][0][1])
        self.assertIn("工作者 fake 推荐 A", cards[0][1])

    def test_failed_card_push_resent_in_full(self):
        out, pushed = self.channel()
        self.tasks(("T-001", "进行中", ""))
        self.dispute("T-001")
        flag = Path(str(out) + ".fail")
        flag.write_text("", encoding="utf-8")
        self.scan()
        flag.unlink()
        self.assertFalse(collab.load_watchdog_state(self.c)["last_notify"]["ok"])
        self.scan()
        self.assertIn("改成归档（推荐）", pushed()[-1][1])
        self.assertIn("回「OBJ-T-001-1 A」", pushed()[-1][1])

    def test_dispute_card_uses_coordinator_view_then_answer(self):
        self.tasks(("T-001", "进行中", ""))
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--kind", "wrong", "--text", "重试会雪崩")
        did = "OBJ-T-001-1"
        self.ok("dispute", "reply", did, "--action", "rebut", "--text", "产品要求必须重试")
        self.ok("dispute", "escalate", did, "--text", "谈不拢")
        a = json.loads((self.c / "disputes" / did / "state.json").read_text(encoding="utf-8"))["ask"]
        self.assertEqual((a["recommend"], a["why"]), ("B", "产品要求必须重试"))
        self.assertIn("协调者", a["recommender"])
        self.assertIn("重试会雪崩", a["background"])
        self.ok("ask", "answer", did, "A", "--text", "A")
        d = json.loads((self.c / "disputes" / did / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((d["state"], d["ruling"]["side"]), (collab.D_RULED, "worker"))
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--kind", "better", "--text", "换个法子")
        self.ok("dispute", "escalate", "OBJ-T-001-2", "--recommend", "worker", "--why", "更省")
        self.ok("ask", "answer", "OBJ-T-001-2", "--text", "都不要，先停")
        d = json.loads((self.c / "disputes" / "OBJ-T-001-2" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((d["ask"]["recommend"], d["ruling"]["side"], d["ruling"]["text"]), ("A", "other", "都不要，先停"))

    def test_old_state_without_card_still_listed(self):
        self.tasks(("T-001", "进行中", ""))
        self.dispute("T-001")
        f = self.c / "disputes" / "OBJ-T-001-1" / "state.json"      # 3.8 留下的待仲裁异议没有 ask / proposal
        d = json.loads(f.read_text(encoding="utf-8"))
        d.pop("ask"), d.pop("proposal")
        collab.write_json(f, d)
        self.assertIn("OBJ-T-001-1（异议仲裁", self.ok("ask", "list"))

    def test_blocked_inside_discussion(self):
        for a in (["ask", "x？"] + list(self.ARGS), ["followup", "T-001", "x"]):
            self.assertIn("在讨论", self.no(*a, env={"COLLAB_DISCUSS": "DSC-001"}))


if __name__ == "__main__":
    unittest.main()
