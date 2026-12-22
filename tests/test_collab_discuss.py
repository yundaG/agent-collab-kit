"""collab.py 群聊讨论（discuss），3.7.0 自测：只用标准库。

运行：python tests/test_collab_discuss.py
在临时目录里装一套 .collab，用假 Agent（本机 Python）当平台，跑真实的 discuss new / run / say / stop / rule，不碰真实项目。
覆盖：第 1 轮背靠背（第二个人看不到第一个人的第 1 轮发言）；全员同意收尾、写总结和给用户的信；
反对意见两轮不变提前交用户仲裁、rule 写 DECISIONS.md；到轮数上限；发言失败重试一次再缺席、人数不够暂停；
没按格式回复取输出末尾；插话进记录；续接各自的会话、只读新发言；讨论里的 Agent 不能派活或开讨论；
stop 中止正在发言的运行；第 2 轮起被 @ 的人先发言（3.9.0）；拍板卡片（一个问题、选项、推荐项）和 ask answer；主持进程没了巡检报、discuss run 续上；看板有「讨论」一节；额度用完记进账号的额度判断。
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

# 假 Agent：按模式回复；把收到的指令、当时的群聊记录、环境变量存下来给测试检查
AGENT = textwrap.dedent('''
    import os, re, subprocess, sys, time, uuid
    mode, collab, script = sys.argv[1], sys.argv[2], sys.argv[3]
    rest = sys.argv[4:]
    session = ""
    if rest[0] == "--resume":
        session, rest = rest[1], rest[2:]
    prompt = rest[0]
    if rest[1:]:
        print("EXTRA " + " ".join(rest[1:]))
    agent = re.search(r"你是 `([^`]+)`", prompt).group(1)
    m = re.search(r"第 (\\d+)/(\\d+) 轮", prompt)
    rnd = int(m.group(1)) if m else 0
    did = re.search(r"讨论 (\\S+?)「", prompt).group(1)
    chat = open(os.path.join(collab, "discuss", did, "chat.md"), encoding="utf-8").read()
    rec = os.path.join(collab, "rec")
    os.makedirs(rec, exist_ok=True)
    n = len(os.listdir(rec)) + 1
    with open(os.path.join(rec, "%03d-%s-r%d.txt" % (n, agent, rnd)), "w", encoding="utf-8") as f:
        seen = []
        for d in (os.path.join(collab, "runs", "logs"), os.path.join(collab, "results", did)):
            for root, _, names in os.walk(d):
                seen += [os.path.join(root, x) for x in names]
        f.write(prompt + "\\n--chat--\\n" + chat + "\\n--env--\\n" + os.environ.get("COLLAB_DISCUSS", "") +
                "\\n--session--\\n" + session + "\\n--files--\\n" + "\\n".join(seen) + "\\n--state--\\n" +
                open(os.path.join(collab, "discuss", did, "state.json"), encoding="utf-8").read())
    if mode == "agree" and "总结人" not in prompt:
        os.makedirs(os.path.join(collab, "results", did, agent), exist_ok=True)
        open(os.path.join(collab, "results", did, agent, "last.md"), "w", encoding="utf-8").write("SECRET-%s-r%d" % (agent, rnd))
    print("session id: %s" % (session or str(uuid.uuid4())))
    if "总结人" in prompt and mode == "card":
        print("<<<总结\\n## 结论\\n没有一致结论\\n## 需要用户拍板\\n**问题：** 存储用文件还是数据库？\\n"
              "- **A.** 用文件：部署简单，查询慢\\nB. 用数据库：查询快，要多装一个服务\\n推荐：A，理由：数据量小\\n## 建议的下一步\\nA. 这行不算选项\\n总结>>>")
        sys.exit(0)
    if "总结人" in prompt:
        print("<<<总结\\n## 结论\\n按 %s 的方案做\\n## 分歧\\n无\\n总结>>>" % agent)
        sys.exit(0)
    if mode == "fail":
        print("ERROR: boom")
        sys.exit(1)
    if mode == "quota":
        print("ERROR: You've hit your usage limit. Try again later.")
        sys.exit(1)
    if mode == "sleep":
        time.sleep(60)
    if mode == "noformat":
        print("我觉得方案不错，没有别的意见")
        sys.exit(0)
    if mode == "noreply":
        print('jetski: no output produced \u2014 a tool required the "command" permission and was auto-denied')
        sys.exit(0)
    if mode == "nested":
        for a in (["launch", "T-001", "x", "--platform", "agree"], ["discuss", "new", "再开一个", "--members", "a@agree,b@agree"],
                  ["discuss", "show", did]):
            r = subprocess.run([sys.executable, script, "--collab", collab] + a, capture_output=True, text=True, encoding="utf-8")
            open(os.path.join(collab, "nested-%s%s.txt" % (a[0], "-" + a[1] if a[0] == "discuss" else "")), "w",
                 encoding="utf-8").write("%d\\n%s" % (r.returncode, r.stdout + r.stderr))
    if mode in ("ask-c", "card"):   # 第 2 轮点名 c
        print("<<<发言\\n%s 第 %d 轮%s\\n立场：%s\\n发言>>>" % (agent, rnd, "：@c 你压测过吗？" if mode == "ask-c" else "", "反对" if mode == "card" else "补充"))
        sys.exit(0)
    stance = {"agree": "同意" if rnd >= 2 else "补充", "oppose": "反对", "add": "补充", "nested": "同意" if rnd >= 2 else "补充"}[mode]
    text = {"oppose": "我反对用数据库，应该用文件存储，理由是部署简单、没有额外依赖、备份方便。"}.get(
        mode, "%s 第 %d 轮的方案：先做最小版，第 %d 次补充" % (agent, rnd, n))
    print("思考中……")
    print("<<<发言\\n%s\\n立场：%s\\n发言>>>" % (text, stance))
''')

MODES = ("agree", "oppose", "add", "fail", "quota", "sleep", "noformat", "nested", "noreply", "ask-c", "card")


def wait_for(cond, timeout=60, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("等了 %s 秒条件仍不成立" % timeout)


class DiscussTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                       check=True, capture_output=True)
        self.c = root / ".collab"
        self.agent = Path(self.tmp.name) / "agent.py"
        self.agent.write_text(AGENT, encoding="utf-8")
        plats = {m: {"auto": True, "exe": [sys.executable],
                     "args": [str(self.agent), m, "{collab}", str(SCRIPT),
                              {"if": ["session"], "args": ["--resume", "{session}"]}, "{prompt}", {"access": True}],
                     "session_regex": "session id:\\s*([0-9a-fA-F-]{36})",
                     "version_args": [], "timeout_seconds": 120} for m in MODES}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")

    def tearDown(self):
        for attempt in range(50):
            for d in collab.all_discussions(self.c):
                if (d.get("runner") or {}).get("pid"):
                    collab.kill_tree(d["runner"]["pid"])
            for r in collab.ledger_runs(self.c):
                if r.get("status") == "running" and r.get("child_pid"):
                    collab.kill_tree(r["child_pid"])
            time.sleep(0.2)
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                if attempt == 49:
                    raise

    # ---- 工具 ----

    def cli(self, *a, timeout=180, env=None):
        e = dict(os.environ, PYTHONIOENCODING="utf-8")
        for k in ("COLLAB_RUN_ID", "COLLAB_WAKE", "COLLAB_AGENT", "COLLAB_DISCUSS", "COLLAB_STEER_FROM"):
            e.pop(k, None)
        e.update(env or {})
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=e, timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def new(self, members, *extra):
        rc, out = self.cli("discuss", "new", "存储用什么", "--members", members, "--text", "选存储方案", *extra)
        self.assertEqual(rc, 0, out)
        return out

    def run_d(self, did="DSC-001"):
        rc, out = self.cli("discuss", "run", did, "--quiet")
        self.assertEqual(rc, 0, out)
        return out

    def d(self, did="DSC-001"):
        return collab.load_discussion(self.c, did)

    def turns(self, did="DSC-001"):
        return [e for e in self.d(did)["entries"] if e["kind"] == "turn"]

    def recs(self):
        rec = self.c / "rec"
        return sorted(rec.iterdir()) if rec.exists() else []

    def runs(self):
        return [r for r in collab.ledger_runs(self.c) if r.get("kind") == "discuss"]

    def user_letters(self):
        return sorted(p.name for p in (self.c / "inbox" / "user").glob("*-discuss-*.md"))

    # ---- 用例 ----

    def test_consensus_blind_first_round_and_summary(self):
        out = self.new("a@agree,b@agree")
        self.assertIn("DSC-001", out)
        self.assertIn("7 次调用（2 人 × 3 轮 + 1 次总结）", out)
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_AGREED, d)
        self.assertIn("第 2 轮全员同意", d["why"])
        self.assertEqual([(e["agent"], e["round"], e["stance"]) for e in self.turns()],
                         [("a", 1, "补充"), ("b", 1, "补充"), ("a", 2, "同意"), ("b", 2, "同意")])
        recs = self.recs()
        # 背靠背：b 在第 1 轮发言时看不到 a 的第 1 轮方案；第 2 轮能看到
        b1 = [p for p in recs if "-b-r1" in p.name][0].read_text(encoding="utf-8")
        self.assertNotIn("a 第 1 轮的方案", b1.split("--chat--")[1])
        a2 = [p for p in recs if "-a-r2" in p.name][0].read_text(encoding="utf-8")
        self.assertIn("b 第 1 轮的方案", a2.split("--chat--")[1])
        self.assertIn("COLLAB_DISCUSS" and "DSC-001", a2.split("--env--")[1])
        # 总结、给用户的信，发言不写给协调者的信
        summary = (self.c / "discuss" / "DSC-001" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("按 a 的方案做", summary)
        letters = self.user_letters()
        self.assertEqual(len(letters), 1)
        self.assertIn("请确认", (self.c / "inbox" / "user" / letters[0]).read_text(encoding="utf-8"))
        self.assertEqual([p for p in (self.c / "inbox" / "coordinator").glob("*.md") if p.name.lower() != "readme.md"], [])
        runs = self.runs()
        self.assertEqual(len(runs), 5)
        self.assertTrue(all(r.get("readonly") and not r.get("lock") for r in runs))
        chat = (self.c / "discuss" / "DSC-001" / "chat.md").read_text(encoding="utf-8")
        self.assertIn("· 总结 ·", chat)
        # 结束后不能再跑；看板和 list 能看到等用户确认
        rc, out = self.cli("discuss", "run", "DSC-001")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("status")
        self.assertIn("DSC-001", out)
        self.assertIn("等用户确认", out)

    def test_session_resume_reads_only_new(self):
        self.new("a@add,b@add", "--rounds", "3")
        self.run_d()
        recs = self.recs()
        a1_run = [r for r in self.runs() if r["agent"] == "a"][0]
        a2 = [p for p in recs if "-a-r2" in p.name][0].read_text(encoding="utf-8")
        self.assertEqual(a2.split("--session--")[1].split("--files--")[0].strip(), a1_run["session"])   # 续接自己第 1 轮的会话
        b1 = [p for p in recs if "-b-r1" in p.name][0].read_text(encoding="utf-8")
        self.assertEqual(b1.split("--session--")[1].split("--files--")[0].strip(), "")
        a3 = [p for p in recs if "-a-r3" in p.name][0].read_text(encoding="utf-8")
        self.assertIn("会话续上了", a3)
        self.assertIn("#3 以后的新发言", a3)   # #1、#2 是第 1 轮，#3 是 a 自己第 2 轮的发言

    def test_split_repeat_then_rule(self):
        self.new("x@oppose,b@agree", "--rounds", "5")
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_WAIT_USER, d)
        self.assertIn("基本一样", d["why"])
        self.assertEqual(max(e["round"] for e in self.turns()), 2)   # 第 2 轮就停，没有跑满 5 轮
        letter = (self.c / "inbox" / "user" / self.user_letters()[0]).read_text(encoding="utf-8")
        self.assertIn("请拍板", letter)
        rc, out = self.cli("discuss", "rule", "DSC-001", "--text", "用文件存储", "--source", "对话 12-17")
        self.assertEqual(rc, 0, out)
        self.assertIn("D-001", (self.c / "DECISIONS.md").read_text(encoding="utf-8"))
        self.assertEqual(self.d()["state"], collab.DS_RULED)
        rc, out = self.cli("discuss", "rule", "DSC-001", "--text", "再来")
        self.assertNotEqual(rc, 0)

    def test_round_limit_without_opposition(self):
        self.new("a@add,b@add", "--rounds", "2")
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_AGREED)
        self.assertIn("2 轮上限", d["why"])
        self.assertEqual(len(self.turns()), 4)

    def test_failed_member_retried_once_then_absent(self):
        self.new("a@agree,f@fail,b@agree")
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_AGREED, d)   # 缺席的人不挡收尾？有缺席时不算全员同意，到上限才收
        fruns = [r for r in self.runs() if r["agent"] == "f"]
        self.assertEqual(len(fruns), 2 * 3)   # 每轮重试一次，3 轮
        sys_msgs = [e for e in d["entries"] if e["kind"] == "system"]
        self.assertEqual(len(sys_msgs), 3)
        self.assertIn("没发言成", sys_msgs[0]["text"])

    def test_too_few_speakers_pauses_and_resume(self):
        self.new("a@agree,f@fail")
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_PAUSED)
        self.assertIn("只有 1 人", d["reason"])
        rc, out = self.cli("status")
        self.assertIn("暂停", out)
        # 修好 f 的平台再续：只问没发言的 f，不再问 a
        cfg = json.loads((self.c / "launchers.json").read_text(encoding="utf-8"))
        cfg["platforms"]["fail"]["args"][1] = "agree"
        (self.c / "launchers.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.run_d()
        self.assertEqual(self.d()["state"], collab.DS_AGREED)
        self.assertEqual(len([t for t in self.turns() if t["agent"] == "a" and t["round"] == 1]), 1)

    def test_noformat_uses_tail(self):
        self.new("a@agree,n@noformat", "--rounds", "2")
        self.run_d()
        t = [e for e in self.turns() if e["agent"] == "n"][0]
        self.assertIn("没有别的意见", t["text"])
        self.assertEqual(t["stance"], "补充")
        self.assertIn("没按格式", t["note"])
        self.assertEqual(self.d()["state"], collab.DS_AGREED)

    def test_no_reply_counts_as_absent(self):
        # 3.7.0 实测：agy 命令被权限拒，退出码 0 只输出一行提示，曾被记成「补充」发言
        self.new("a@agree,b@agree,z@noreply", "--rounds", "2")
        self.run_d()
        d = self.d()
        self.assertFalse([t for t in self.turns() if t["agent"] == "z"], d)
        self.assertEqual(len([r for r in self.runs() if r["agent"] == "z"]), 2 * 2)   # 每轮重试一次
        msgs = [e["text"] for e in d["entries"] if e["kind"] == "system" and "没发言成" in e["text"]]
        self.assertEqual(len(msgs), 2)
        self.assertIn("没有有效回复", msgs[0])
        self.assertIn("no output produced", msgs[0])

    def test_background_runner_quiet_and_blind_hint(self):
        self.new("a@agree,b@agree", "--rounds", "2", "--run")
        wait_for(lambda: self.d()["state"] == collab.DS_AGREED, timeout=120)
        log = (self.c / "discuss" / "DSC-001" / "runner.log").read_text(encoding="utf-8")
        self.assertNotIn("<<<发言", log)          # 主持进程不回显发言，背靠背那轮别人读不到
        r1 = [p for p in self.recs() if p.name.endswith("-r1.txt")][0].read_text(encoding="utf-8")
        self.assertIn("runner.log", r1)
        self.assertIn(str(self.c / "results" / "DSC-001"), r1)

    def test_first_round_outputs_held_outside_project(self):
        self.new("a@agree,b@agree,e@agree", "--rounds", "2")
        self.run_d()
        r1 = {p.name.split("-")[1]: p.read_text(encoding="utf-8").split("--files--")[1]
              for p in self.recs() if p.name.endswith("-r1.txt")}
        self.assertNotIn("collab-discuss-hold", r1["e"])   # state.json 里也不写暂存位置
        self.assertNotIn("a 第 1 轮的方案", r1["b"])       # state.json 里也没有 a 的第 1 轮正文
        self.assertNotIn("b 第 1 轮的方案", r1["e"])
        a_run = [r for r in self.runs() if r["agent"] == "a"][0]["run_id"]
        self.assertNotIn(a_run, r1["b"])                 # b 第 1 轮看不到 a 的运行日志
        self.assertNotIn(os.path.join("results", "DSC-001", "a"), r1["e"])   # 也看不到 a 的 last.md
        self.assertNotIn(os.path.join("results", "DSC-001", "b"), r1["e"])
        d = self.d()
        self.assertEqual(d["state"], collab.DS_AGREED)
        self.assertNotIn("held", d)
        logs = self.c / "runs" / "logs"
        self.assertTrue((logs / (a_run + ".log")).exists())   # 一轮结束挪回来了
        self.assertTrue((self.c / "results" / "DSC-001" / "a" / "last.md").exists())
        self.assertFalse(collab.discuss_hold_dir(self.c, "DSC-001").parent.exists())
        self.assertNotIn("drafted", d)
        self.assertEqual(len([t for t in self.turns() if t["round"] == 1]), 3)

    def test_say_visible_to_next_speaker(self):
        self.new("a@agree,b@agree", "--rounds", "2")
        rc, out = self.cli("discuss", "say", "DSC-001", "别忘了考虑备份", "--from", "协调者")
        self.assertEqual(rc, 0, out)
        self.run_d()
        a1 = [p for p in self.recs() if "-a-r1" in p.name][0].read_text(encoding="utf-8")
        self.assertIn("别忘了考虑备份", a1.split("--chat--")[1])
        self.assertIn("· 插话 · 协调者", a1)

    def test_mentions_parse(self):
        d = {"members": [{"agent": x} for x in ("codex", "codex-a", "claude", "agy")]}
        f = lambda t, who="": collab.discuss_mentions(d, t, who)
        self.assertEqual(f("@codex-a你看看，再请 @Claude，还有＠agy。"), ["codex-a", "claude", "agy"])   # 后面直接跟中文、大小写、全角都认
        self.assertEqual(f("@codex 和 @codex"), ["codex"])
        self.assertEqual(f("我是 @codex，问 @agy", "codex"), ["agy"])                     # 自己不算
        self.assertEqual(f("邮箱 me@codex.com、包 @claude-code、@codex.js"), [])
        self.assertEqual(f("`@codex`\n```\n@claude\n```\n> @agy 引用别人的话"), [])       # 代码和引用不算

    def test_calls_order(self):
        """最近一条点名先回应；点名后发过言就算回应过；第 1 轮发言里的 @ 不算；每人每轮仍只有一条。"""
        ms = [{"agent": x} for x in "abcd"]
        t = lambda n, r, a, text: {"kind": "turn", "n": n, "round": r, "agent": a, "text": text}
        ents = [t(1, 1, "a", "@d"), t(2, 1, "b", ""), t(3, 1, "c", ""), t(4, 1, "d", "")]
        d = {"members": ms, "round": 2, "entries": ents}
        self.assertEqual(collab.discuss_next(d, ms)["agent"], "a")
        ents.append(t(5, 2, "a", "@d 怎么看，@b 补数据"))
        self.assertEqual(collab.discuss_next(d, ms[1:])["agent"], "d")
        ents.append(t(6, 2, "d", "@c 你来；@a 我不同意"))
        self.assertEqual(collab.discuss_next(d, [ms[1], ms[2]])["agent"], "c")
        ents.append(t(7, 2, "c", ""))
        self.assertEqual(collab.discuss_next(d, [ms[1]])["agent"], "b")
        ents.append(t(8, 2, "b", ""))
        self.assertEqual(collab.discuss_calls(d), {"a": [6]})      # a 这轮已经说过，留到下一轮先说
        d["round"] = 3
        self.assertEqual(collab.discuss_next(d, ms[1:] + ms[:1])["agent"], "a")
        ents.append({"kind": "say", "n": 9, "from": "用户", "text": "@b 先说"})
        self.assertEqual(collab.discuss_next(d, ms)["agent"], "b")
        d["round"] = 1                                             # 第 1 轮照成员顺序
        self.assertEqual(collab.discuss_next(d, ms)["agent"], "a")

    def test_mentioned_member_speaks_next(self):
        self.new("a@ask-c,b@add,c@add", "--rounds", "2")
        out = self.run_d()
        self.assertEqual([(e["agent"], e["round"]) for e in self.turns()],
                         [("a", 1), ("b", 1), ("c", 1), ("a", 2), ("c", 2), ("b", 2)])   # 第 1 轮不变，第 2 轮 c 插到 b 前面
        self.assertIn("c 被点名（@），先发言", out)
        self.assertEqual(len(self.runs()), 7)                                             # 次数没变：3 人 × 2 轮 + 总结
        rec = {k: [p for p in self.recs() if "-%s-r2" % k in p.name][0].read_text(encoding="utf-8").split("--chat--")[0] for k in "bc"}
        self.assertIn("#4 里点名（@）了你", rec["c"])
        self.assertNotIn("点名（@）了你", rec["b"])
        self.assertIn("可以 @ 的：@a、@c", rec["b"])
        a1 = [p for p in self.recs() if "-a-r1" in p.name][0].read_text(encoding="utf-8").split("--chat--")[0]
        self.assertNotIn("可以 @ 的", a1)

    def test_summary_card_and_answer(self):
        self.new("x@card,y@card", "--rounds", "2")
        self.run_d()
        d = self.d()
        self.assertEqual(d["state"], collab.DS_WAIT_USER, d)
        self.assertEqual((d["ask"]["question"], d["ask"]["recommend"], d["ask"]["why"]), ("存储用文件还是数据库？", "A", "数据量小"))
        self.assertEqual(d["ask"]["options"], ["用文件：部署简单，查询慢", "用数据库：查询快，要多装一个服务"])
        letter = (self.c / "inbox" / "user" / self.user_letters()[0]).read_text(encoding="utf-8")
        self.assertTrue(letter.startswith("# 需要你决定 DSC-001：存储用文件还是数据库？"), letter[:200])
        self.assertIn("- A. 用文件：部署简单，查询慢（推荐）\n", letter)
        self.assertIn("回「DSC-001 A」", letter)
        rc, out = self.cli("ask", "list")
        self.assertIn("DSC-001（讨论仲裁", out)
        rc, out = self.cli("ask", "answer", "DSC-001", "C")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("ask", "answer", "dsc-001", "b", "--text", "B，查询要快", "--source", "飞书")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.d()["state"], collab.DS_RULED)
        self.assertIn("选 B（用数据库：查询快，要多装一个服务）；原话：B，查询要快", (self.c / "DECISIONS.md").read_text(encoding="utf-8"))

    def test_card_fallback_from_stances(self):
        ents = [{"kind": "turn", "round": 2, "agent": a, "stance": s, "n": i} for i, (a, s) in enumerate((("a", "同意"), ("b", "补充"), ("c", "反对")))]
        d = {"id": "DSC-009", "title": "T", "members": [{"agent": x} for x in "abc"], "entries": ents, "outcome": "split", "why": "到了上限"}
        k = collab.discuss_ask(d, "## 分歧\n没按格式写")
        self.assertEqual(k["options"], ["按 a、b 支持的方案做", "按 c 的替代方案做"])
        self.assertEqual(k["recommend"], "A")
        ents[0]["stance"] = ents[1]["stance"] = "反对"
        k = collab.discuss_ask(d, "")
        self.assertEqual((len(k["options"]), k["recommend"]), (3, ""))
        self.assertIn("没有推荐项", "\n".join(collab.ask_card(k)))
        self.assertEqual(collab.discuss_ask(dict(d, outcome="agreed"), "")["recommend"], "A")

    def test_nested_commands_refused(self):
        self.new("a@nested,b@agree", "--rounds", "2")
        self.run_d()
        rc, out = (self.c / "nested-launch.txt").read_text(encoding="utf-8").split("\n", 1)
        self.assertNotEqual(rc, "0")
        self.assertIn("COLLAB_DISCUSS", out)
        rc, out = (self.c / "nested-discuss-new.txt").read_text(encoding="utf-8").split("\n", 1)
        self.assertNotEqual(rc, "0")
        rc, out = (self.c / "nested-discuss-show.txt").read_text(encoding="utf-8").split("\n", 1)
        self.assertEqual(rc, "0", out)
        self.assertEqual(len(collab.all_discussions(self.c)), 1)
        self.assertFalse([r for r in collab.ledger_runs(self.c) if r.get("kind") == "launch"])

    def test_stop_aborts_running_turn(self):
        self.new("s@sleep,b@agree", "--run")
        # current_run 先记进讨论、运行稍后才写进账本（Windows 上取 CLI 版本要几秒），所以用 find_run_or_none
        wait_for(lambda: self.d().get("current_run") and collab.find_run_or_none(self.c, self.d()["current_run"]).get("child_pid"))
        rc, out = self.cli("discuss", "stop", "DSC-001", "--reason", "不要了")
        self.assertEqual(rc, 0, out)
        wait_for(lambda: self.d()["state"] == collab.DS_STOPPED, timeout=60)
        r = self.runs()[0]
        wait_for(lambda: collab.find_run(self.c, r["run_id"]).get("outcome") == "aborted")
        wait_for(lambda: not (self.d().get("runner") or {}).get("pid"))

    def test_stop_before_run_in_ledger(self):
        # 主持进程刚记下 current_run、运行还没写进账本时 stop：不报错，照样写中止标记
        self.new("a@agree,b@agree")
        def fake(d):
            d.update(state=collab.DS_RUNNING, current_run="DSC-001-a-pending",
                     runner={"pid": os.getpid(), "pid_started": collab.proc_info(os.getpid())[1], "start": collab.iso(collab.now())})
        collab.discuss_update(self.c, "DSC-001", fake)
        rc, out = self.cli("discuss", "stop", "DSC-001", "--reason", "不要了")
        self.assertEqual(rc, 0, out)
        self.assertIn("DSC-001-a-pending", out)
        self.assertTrue(collab.abort_marker(self.c, "DSC-001-a-pending").exists())
        self.assertEqual(self.d()["stop"], "不要了")
        collab.discuss_update(self.c, "DSC-001", lambda d: d.update(runner={}))   # 别让 tearDown 去杀测试进程自己

    def test_dead_runner_scan_and_resume(self):
        self.new("a@agree,b@agree")
        # 假装有个主持进程跑到一半死了
        def fake(d):
            d.update(state=collab.DS_RUNNING, runner={"pid": 999999, "pid_started": 1, "start": collab.iso(collab.now())})
        collab.discuss_update(self.c, "DSC-001", fake)
        rc, out = self.cli("watch", "--no-notify", "--no-wake")
        rc, out = self.cli("watch", "alerts")
        self.assertIn("讨论停在半路", out)
        self.assertIn("DSC-001", out)
        rc, out = self.cli("status")
        self.assertIn("主持进程已不在", out)
        self.run_d()
        self.assertEqual(self.d()["state"], collab.DS_AGREED)

    def test_quota_absent_and_counts_for_account(self):
        self.new("a@agree,q@quota,b@agree", "--rounds", "2")
        self.run_d()
        qruns = [r for r in self.runs() if r["agent"] == "q"]
        self.assertEqual(len(qruns), 2)   # 额度用完不重试，每轮一次
        self.assertTrue(all(r["outcome"] == "quota" for r in qruns))
        self.assertTrue(collab.quota_block(collab.ledger_runs(self.c), "quota"))

    def test_extract_skips_prompt_but_keeps_real_reply(self):
        # 日志里先有指令原文（Agent 读了指令文件），后有真发言；真发言里出现「三选一」这类词不能被当成指令筛掉
        d = {"id": "DSC-001", "title": "t", "members": [{"agent": "a", "platform": "agree"}], "rounds": 2, "round": 2}
        prompt = collab.discuss_prompt(self.c, d, d["members"][0], "")
        reply = "对需要三选一的议题，这会把分歧报成结论，所以我反对。\n立场：反对"
        body = collab.discuss_extract(prompt + "\n<<<发言\n%s\n发言>>>\n" % reply, "发言")
        self.assertEqual(body, reply)
        self.assertEqual(collab.discuss_stance(body)[0], "反对")
        self.assertIsNone(collab.discuss_extract(prompt, "发言"))
        d["round"] = 1
        self.assertIsNone(collab.discuss_extract(collab.discuss_prompt(self.c, d, d["members"][0], ""), "发言"))
        self.assertIsNone(collab.discuss_extract(collab.DISCUSS_SUMMARY_PROMPT, "总结"))

    def test_member_model_and_effort(self):
        out = self.new("a@agree,b@agree", "--rounds", "2", "--model", "a=m-big", "--effort", "a=high", "--effort", "b=low")
        self.assertIn("a（agree，m-big、强度 high）", out)
        self.run_d()
        for r in self.runs():
            if r["agent"] == "a":
                self.assertEqual((r.get("model"), r.get("effort")), ("m-big", "high"))
            else:
                self.assertEqual((r.get("model") or "", r.get("effort")), ("", "low"))
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@agree", "--model", "zz=m")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@agree", "--effort", "a")
        self.assertNotEqual(rc, 0)

    def test_member_access(self):
        # 3.8.0：讨论默认只读；--access 给某个成员换权限档位（平台原生模式名或 readonly/write/full）
        cfg = json.loads((self.c / "launchers.json").read_text(encoding="utf-8"))
        cfg["platforms"]["agree"]["access"] = {"aliases": {"full": "yolo"}, "modes": {
            "safe": {"args": ["--safe"], "writes": False}, "yolo": {"args": ["--yolo"], "danger": True}}}
        (self.c / "launchers.json").write_text(json.dumps(cfg), encoding="utf-8")
        out = self.new("a@agree,b@agree", "--rounds", "1", "--access", "a=full")
        self.assertIn("a（agree，权限 yolo）", out)
        self.assertIn("发言时能改文件", out)
        self.assertEqual(self.d()["members"][0]["access"], "yolo")
        self.run_d()
        for r in self.runs():
            self.assertEqual((r.get("access") or "", r.get("readonly")), ("yolo", False) if r["agent"] == "a" else ("", True))
        log = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (self.c / "runs").rglob("*.log")
                      if "-a-" in p.name or p.name.startswith("a-"))
        self.assertIn("EXTRA --yolo", log)
        self.assertEqual(log.count("EXTRA --yolo"), log.count("session id:"))   # a 的发言和总结都带
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@agree", "--access", "a=nope")
        self.assertNotEqual(rc, 0)
        self.assertIn("没有权限档位", out)
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@agree", "--access", "zz=full")
        self.assertNotEqual(rc, 0)

    def test_validation(self):
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,a@add")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@nope")
        self.assertNotEqual(rc, 0)
        self.assertIn("没有平台", out)
        rc, out = self.cli("discuss", "new", "x", "--members", "a@agree,b@add", "--summarizer", "zz")
        self.assertNotEqual(rc, 0)
        rc, out = self.cli("discuss", "list")
        self.assertIn("没有", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
