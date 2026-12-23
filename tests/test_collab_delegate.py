"""collab.py 3.11.0 自测：任务负责人派子任务（delegate）。只用标准库。

运行：python tests/test_collab_delegate.py
在临时目录里装一套 .collab，用假平台（本机 Python）跑真实命令，不碰真实项目，不调真实 CLI。
"""
import datetime as dt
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

# 假平台：存下指令、会话、环境变量；work 改文件；slow 等到 go 文件出现；lead 自己再派一个子任务
FAKE = textwrap.dedent('''
    import json, os, subprocess, sys, time
    mode, cdir, script = sys.argv[1:4]
    opt = lambda k: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else ""
    prompt = sys.stdin.read()
    here = os.path.join(cdir, "got")
    os.makedirs(here, exist_ok=True)
    n = len(os.listdir(here)) + 1
    json.dump({"prompt": prompt, "new": opt("--sid"), "resume": opt("--resume"), "argv": sys.argv, "cwd": os.getcwd(),
               "env": {k: v for k, v in os.environ.items() if k.startswith("COLLAB_")}},
              open(os.path.join(here, "%02d.json" % n), "w", encoding="utf-8"))
    print("started", flush=True)
    if mode == "work":
        open("made.txt", "w").write("x%d" % n)
        os.makedirs("src", exist_ok=True)
        open(os.path.join("src", "a.txt"), "w").write("y%d" % n)
        print("FINAL REPLY")
    if mode == "fail":
        sys.exit(1)
    if mode == "slow":
        for i in range(600):
            if os.path.exists(os.path.join(cdir, "go")):
                break
            time.sleep(0.1)
    if mode == "lead":
        own = os.path.join(cdir, "lead-%s.json" % os.environ["COLLAB_TASK"])
        a = json.load(open(own if os.path.exists(own) else os.path.join(cdir, "lead.json"), encoding="utf-8"))
        r = subprocess.run([sys.executable, script, "--collab", cdir] + a, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        print("LEAD rc=%d\\n%s%s" % (r.returncode, r.stdout, r.stderr))
        print("LOCKS", sorted(f for f in os.listdir(os.path.join(cdir, "locks")) if f.startswith("workspace-")))
''')
HEAD = "| 任务 ID | 标题 | 负责人 | 状态 | 前置 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |\n" + "| --- " * 10 + "|\n"
BRIEF = "# 说明\n\n## 用户原话\n\n开发交给 Claude\n\n## 只做哪一块\n\n写 src/a.txt\n\n## 怎样算做完\n\n文件在，测试过\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "proj"
        self.root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(self.root)], check=True, capture_output=True)
        self.c = self.root / ".collab"
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        acc = {"aliases": {"readonly": "ro", "write": "rw", "work": "rw", "full": "all"},
               "modes": {"ro": {"args": ["--ro"], "writes": False}, "rw": {"args": ["--rw"], "limits": "假平台的限制"}, "all": {"args": ["--all"], "danger": True}}}
        self.plats = {m: {"exe": [sys.executable], "prompt_stdin": True, "version_args": [], "timeout_seconds": 60, "access": acc,
                          "args": [str(fake), m, str(self.c), str(SCRIPT), {"access": True}, {"if": ["new_session"], "args": ["--sid", "{new_session}"]},
                                   {"if": ["session"], "args": ["--resume", "{session}"]}]} for m in ("work", "slow", "fail", "lead")}
        self.launchers()
        (self.c / "TASKS.md").write_text("# 任务\n\n" + HEAD + "| T-001 | 标题 | codex | 进行中 |  | 整个任务的目标 | 全部 | 无 | 2026-01-01 |  |\n", encoding="utf-8")
        coord = (self.c / "COORDINATOR.md").read_text(encoding="utf-8").replace("`<协调者ID>`", "`boss`")
        (self.c / "COORDINATOR.md").write_text(coord, encoding="utf-8")
        self.brief = Path(self.tmp.name) / "brief.md"
        self.brief.write_text(BRIEF, encoding="utf-8")

    def launchers(self, **top):
        (self.c / "launchers.json").write_text(json.dumps(dict({"platforms": self.plats}, **top)), encoding="utf-8")

    def tearDown(self):
        (self.c / "go").write_text("", encoding="utf-8")
        for i in range(60):
            try:
                return self.tmp.cleanup()
            except OSError:
                time.sleep(0.25)

    def cli(self, *a, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        e.update({"PYTHONIOENCODING": "utf-8"}, **(env or {}))
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + [str(x) for x in a], cwd=str(self.root),
                           capture_output=True, text=True, encoding="utf-8", env=e, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr

    def ok(self, *a, rc=0, **k):
        code, out = self.cli(*a, **k)
        self.assertEqual(code, rc, out)
        return out

    def no(self, *a, **k):
        code, out = self.cli(*a, **k)
        self.assertNotEqual(code, 0, out)
        return out

    def dele(self, *a, parent="T-001", by="codex", to="work", brief=True, **k):
        return ("delegate", parent, "--as", by, "--to", to, "写文件") + (("--brief", self.brief) if brief else ()) + a

    def got(self, n=-1):
        fs = sorted((self.c / "got").glob("*.json"))
        return json.loads(fs[n].read_text(encoding="utf-8"))

    def wait_got(self, n):
        for i in range(150):
            if len(list((self.c / "got").glob("*.json"))) >= n:
                time.sleep(0.2)
                return
            time.sleep(0.1)
        self.fail("没等到第 %d 次拉起" % n)

    def sub(self, sid="T-001-S1"):
        return collab.load_sub(self.c, sid)


class IdTest(unittest.TestCase):
    def test_ids(self):
        m = lambda x: collab.TASK_ID_RE.match(x).group(1)
        self.assertEqual([m("T-003-S1 标题"), m("M-20260101-01-S12 x"), m("T-003 x"), m("T-003（a）"), m("codex-20260101-1200 x")],
                         ["T-003-S1", "M-20260101-01-S12", "T-003", "T-003", "codex-20260101-1200"])
        self.assertEqual(collab.sub_agent_id("claude", "M-20260101-01-S2"), "claude-m2026010101-s2")

    def test_brief(self):
        p = collab.brief_parts("## 只做哪一块\n\n<写清楚>\n\n## 怎样算做完\n测试过")
        self.assertEqual(p, {"done": "测试过"})
        p = collab.brief_parts("- 只做哪一块：接口 a\n- **怎样算做完**：测试过\n- 其他：x")
        self.assertEqual((p["do"], p["done"].splitlines()[0]), ("接口 a", "测试过"))

    def test_overlap(self):
        a = os.path.join(os.sep, "p", "x")
        self.assertTrue(collab.paths_overlap(a, os.path.join(a, "y")) and collab.paths_overlap(os.path.join(a, "y"), a))
        self.assertFalse(collab.paths_overlap(a, a + "yz"))


class FlowTest(Base):
    def test_full_flow(self):
        """派、等结果、改动对比、信箱、追加接原会话、验收收尾；TASKS.md 不变。"""
        (self.root / "src").mkdir()
        (self.root / "src" / "old.txt").write_text("1", encoding="utf-8")
        before = (self.c / "TASKS.md").read_bytes()
        chk = Path(self.tmp.name) / "chk.json"
        chk.write_text(json.dumps({"checks": [{"type": "file", "path": "src/a.txt"}]}), encoding="utf-8")
        out = self.ok(*self.dele("--read", "src/old.txt", "--scope", "src", "--check", chk, "--wait", "50"))
        self.assertIn("FINAL REPLY", out)
        self.assertIn("假平台的限制", out)
        self.assertIn("src/a.txt", out)
        g = self.got()
        abs_c = self.c.as_posix()
        for x in ("T-001-S1", "整个任务的目标", "写 src/a.txt", "开发交给 Claude", (self.root / "src" / "old.txt").as_posix(), abs_c + "/AGENTS.md",
                  abs_c + "/progress/work-t001-s1.md", abs_c + "/results/T-001-S1/work-t001-s1"):
            self.assertIn(x, g["prompt"])
        self.assertNotRegex(g["prompt"], r"(?<![\w/\\.:-])\.collab/")
        self.assertIn("--rw", g["argv"])
        self.assertEqual((g["env"]["COLLAB_SUBTASK"], g["env"]["COLLAB_AGENT"]), ("T-001-S1", "work-t001-s1"))
        s = self.sub()
        self.assertEqual((s["state"], s["verdict"], s["changed"]), ("待验收", "verified", ["src/a.txt"]))
        self.assertEqual(len(list((self.c / "inbox" / "codex").glob("*.md"))), 1)
        self.assertEqual(list((self.c / "inbox" / "coordinator").glob("*.md")), [])
        self.assertIn("T-001-S1", self.ok("status"))
        self.assertIn("work-t001-s1", (self.c / "TASKS-sub.md").read_text(encoding="utf-8"))
        self.ok("followup", "T-001-S1", "再改一下")
        g2 = self.got()
        self.assertEqual(g2["resume"], g["new"])
        self.assertIn("--rw", g2["argv"])
        self.assertIn("来自 codex", g2["prompt"])
        self.assertIn("沿用派出时的权限", self.no("followup", "T-001-S1", "x", "--access", "full"))
        self.ok("verify", "T-001-S1")
        self.ok("delegate", "done", "T-001-S1", "--summary", "好了")
        self.assertEqual(self.sub()["state"], "已完成")
        self.assertEqual((self.c / "TASKS.md").read_bytes(), before)

    def test_adhoc_parent(self):
        out = self.ok("adhoc", "做个功能", "--id", "manual-codex", "--prompt", "原话在此")
        mid = collab.ADHOC_ID_RE.search(out).group()
        before = (self.c / "TASKS.md").read_bytes()
        self.brief.write_text("## 只做哪一块\n写\n## 怎样算做完\n有\n", encoding="utf-8")
        self.ok(*self.dele("--wait", "50", parent=mid, by="manual-codex"))
        self.assertIn("原话在此", self.got()["prompt"])
        self.assertIn("还有没收尾的子任务", self.ok("adhoc", "done", mid, "--summary", "x"))
        self.assertEqual((self.c / "TASKS.md").read_bytes(), before)
        self.assertIn("delegate", self.no("launch", mid, "x", "--platform", "work"))

    def test_background_notifies_user(self):
        """派活人是手动窗口、没在等：信箱有信，用户也收到提醒，只一次。"""
        self.ok(*self.dele())
        for i in range(100):
            if self.sub().get("handoff"):
                break
            time.sleep(0.1)
        for i in range(50):
            user = list((self.c / "inbox" / "user").glob("*.md"))
            if user:
                break
            time.sleep(0.1)
        self.assertEqual(len(user), 1, [f.name for f in user])
        self.assertIn("说「继续」", user[0].read_text(encoding="utf-8"))
        self.assertEqual(len(list((self.c / "inbox" / "codex").glob("*.md"))), 1)

    def test_kill_retry_same_session(self):
        self.ok(*self.dele(to="slow"))
        self.wait_got(1)
        self.assertEqual(self.cli("delegate", "wait", "T-001-S1", "--timeout", "1")[0], collab.SUB_WAIT_EXIT)
        self.ok("abort", "T-001-S1", "--reason", "测试")
        self.assertEqual(self.sub()["state"], "已中止")
        self.assertEqual(self.cli("delegate", "wait", "T-001-S1")[0], 1)
        (self.c / "go").write_text("", encoding="utf-8")
        self.ok("retry", "T-001-S1", "--force", "--background")
        self.ok("delegate", "wait", "T-001-S1", "--timeout", "30")     # 等的是这次续跑，不是上一次的结果
        self.assertEqual(self.got()["resume"], self.got(0)["new"])
        self.assertEqual(self.sub()["state"], "待验收")

    def test_dead_supervisor(self):
        self.ok(*self.dele(to="slow"))
        self.wait_got(1)
        r = collab.find_run(self.c, self.sub()["run_id"])
        collab.kill_tree(r["pid"])
        collab.kill_tree(r["child_pid"])
        time.sleep(0.5)
        self.assertEqual(self.cli("delegate", "wait", "T-001-S1", "--timeout", "20")[0], 1)
        self.assertEqual((self.sub()["state"], self.sub()["outcome"]), ("没做完", "interrupted"))
        self.assertEqual(list((self.c / "locks").glob("workspace-*.md")), [])


class GitTest(Base):
    def test_worktree_and_outside_changes(self):
        """git 仓库：worktree 里干活，指令写 worktree 的路径，列出范围外的改动；主目录不变。"""
        g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t"] + list(a), cwd=str(self.root), check=True, capture_output=True)
        (self.root / "src").mkdir()
        (self.root / "src" / "a.txt").write_text("0", encoding="utf-8")
        g("init", "-q")
        g("add", "src")
        g("commit", "-qm", "x")
        self.ok(*self.dele("--worktree", "--scope", "src", "--wait", "50"))
        s = self.sub()
        wt = Path(s["workdir"])
        self.assertNotEqual(wt, self.root)
        self.assertIn((wt / "src").as_posix(), self.got()["prompt"])
        self.assertEqual((s["changed"], s["outside"]), (["made.txt", "src/a.txt"], ["made.txt"]))
        self.assertEqual((self.root / "src" / "a.txt").read_text(encoding="utf-8"), "0")

    def test_wait_lock_queues(self):
        self.ok("lock", collab.workspace_lock_name(self.root), "--agent", "other", "--task", "T-001", "--note", "launch 自动拿的工作区锁：%s" % self.root)
        self.assertEqual(self.cli(*self.dele())[0], collab.ADHOC_LOCKED_EXIT)
        self.ok(*self.dele("--wait-lock", "1"))
        self.assertEqual(self.cli("delegate", "wait", "T-001-S1", "--timeout", "2")[0], collab.SUB_WAIT_EXIT)
        self.ok("unlock", collab.workspace_lock_name(self.root), "--agent", "other")
        self.ok("delegate", "wait", "T-001-S1", "--timeout", "40")


class RefuseTest(Base):
    def test_refusals(self):
        d = lambda *a, **k: self.no(*self.dele(*a, **k))
        self.assertIn("只有负责人和协调者", d(by="someone"))
        self.assertIn("--user-approved", d("--access", "full"))
        self.assertIn("最高只能给 work", d("--access", "full", "--user-approved", "可以"))
        self.assertIn("没写「只做哪一块」", d(brief=False))
        self.assertIn("不存在", d("--read", "nope.md"))
        self.assertIn("不能用 codex 的名义", self.no(*self.dele(), env={"COLLAB_AGENT": "other"}))
        for a in (("launch", "T-001", "x", "--platform", "work"), ("adhoc", "x", "--id", "manual-codex"), ("abort", "T-001-codex-1"), ("followup", "T-001", "x")):
            self.assertIn("你是被派来做子任务", self.no(*a, env={"COLLAB_SUBTASK": "T-001-S1"}))
        self.assertIn("只能读", self.no(*self.dele(), env={"COLLAB_DISCUSS": "DSC-001"}))
        self.assertIn("没有平台", d(to="none"))
        self.assertIn("git 仓库", d("--worktree"))
        self.assertIn("没打开", d("--request"))
        self.assertEqual(collab.all_subs(self.c), [])
        self.ok(*self.dele("--dry-run", by="boss"))
        self.assertEqual(collab.all_subs(self.c), [])

    def test_depth_and_others_cannot_touch(self):
        """默认能派两层，第三层拒绝；max_depth 写 1 就只能派一层；派活链以外的人动不了。"""
        self.ok(*self.dele("--wait", "50"))
        self.assertIn("只有它自己能往下派", self.no(*self.dele(parent="T-001-S1", by="codex")))
        self.launchers(delegate={"max_depth": 1})
        self.assertIn("最多派 1 层", self.no(*self.dele(parent="T-001-S1", by="work-t001-s1")))
        self.launchers()
        self.ok(*self.dele("--wait", "50", parent="T-001", by="work-t001-s1"))     # 写整个任务的编号也认得出是谁派的
        s = self.sub("T-001-S2")
        self.assertEqual((s["up"], s["depth"], s["delegator"]), ("T-001-S1", 2, "work-t001-s1"))
        self.assertIn("不要再往下派活", self.got()["prompt"])
        self.assertIn("delegate T-001-S1 --as work-t001-s1", self.got(0)["prompt"])
        self.assertIn("开发交给 Claude", self.got()["prompt"])
        self.assertIn("最多派 2 层", self.no(*self.dele(parent="T-001-S2", by="work-t001-s2")))
        self.assertIn("它又派了：T-001-S2", self.ok("delegate", "show", "T-001-S1"))
        self.ok("followup", "T-001-S2", "y", env={"COLLAB_AGENT": "codex"})        # 整个任务的负责人能动第 2 层
        self.assertIn("还没收尾", self.ok("delegate", "done", "T-001-S1", "--summary", "x"))
        self.assertIn("你是 x", self.no("followup", "T-001-S1", "y", env={"COLLAB_AGENT": "x"}))
        self.assertIn("是子任务", self.no("launch", "T-001-S1", "a", "--platform", "work"))

    def test_lock_and_limit(self):
        (self.root / "sub").mkdir()
        self.launchers(delegate={"max_running": 2})
        self.ok(*self.dele(to="slow"))
        self.wait_got(1)
        rc, out = self.cli(*self.dele("--root", "sub"))
        self.assertEqual(rc, collab.ADHOC_LOCKED_EXIT, out)
        self.assertEqual(self.cli(*self.dele())[0], collab.ADHOC_LOCKED_EXIT)
        self.ok(*self.dele("--access", "readonly", to="slow"))
        self.assertIn("上限 2", self.no(*self.dele("--access", "readonly")))
        self.assertIn("--ro", self.got_ro()["argv"])
        (self.c / "go").write_text("", encoding="utf-8")
        for s in ("S1", "S2"):
            self.ok("delegate", "wait", "T-001-" + s, "--timeout", "30")

    def got_ro(self):
        self.wait_got(2)
        return next(g for g in map(self.got, range(len(list((self.c / "got").glob("*.json"))))) if "--ro" in g["argv"])


class NestedTest(Base):
    def lead(self, *a, access="work", **k):
        (self.c / "lead.json").write_text(json.dumps([str(x) for x in self.dele(*a, **k)]), encoding="utf-8")
        self.ok("launch", "T-001", "codex", "--platform", "lead", "--access", access)
        r = [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001"][-1]
        return Path(r["log"]).read_text(encoding="utf-8")

    def test_borrow_lock(self):
        out = self.lead("--wait", "40")
        self.assertIn("LEAD rc=0", out)
        locks = out.split("LOCKS ")[-1]
        self.assertEqual(locks.count("workspace-"), 1, locks)     # 子任务的锁还了，派活人的还在
        self.assertNotIn("-sub", locks)
        self.assertEqual(list((self.c / "locks").glob("workspace-*.md")), [])
        self.assertTrue(collab.find_run(self.c, self.sub()["run_id"])["parent_run"])

    def test_two_levels_share_one_directory(self):
        """负责人 → 子任务 → 再往下一层，三个可写会话在同一个目录里，逐层借锁，结束后各还各的。"""
        (self.c / "lead-T-001-S1.json").write_text(json.dumps([str(x) for x in self.dele("--wait", "30", parent="T-001-S1", by="lead-t001-s1")]), encoding="utf-8")
        out = self.lead("--wait", "50", to="lead")
        self.assertIn("LEAD rc=0", out)
        self.assertEqual((self.sub("T-001-S1")["state"], self.sub("T-001-S2")["state"]), ("待验收", "待验收"))
        r = [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001-S1"][-1]
        inner = Path(r["log"]).read_text(encoding="utf-8")
        self.assertIn("LEAD rc=0", inner)
        self.assertRegex(inner.split("LOCKS ")[-1], r"-sub\.md")
        self.assertNotIn("-sub2", inner.split("LOCKS ")[-1])
        self.assertEqual(list((self.c / "locks").glob("workspace-*.md")), [])
        self.assertEqual(len(list((self.c / "inbox" / "lead-t001-s1").glob("*.md"))), 1)

    def test_cap(self):
        self.assertIn("权限是 readonly", self.lead(access="readonly"))
        self.assertIn("权限是 work", self.lead("--access", "full", "--user-approved", "可以"))
        self.assertIn("--user-approved", self.lead("--access", "full", access="full"))
        self.assertIn("LEAD rc=0", self.lead("--access", "full", "--user-approved", "可以全开", "--wait", "40", access="full"))
        self.assertIn("可以全开", (self.c / "TASKS-sub.md").read_text(encoding="utf-8"))
        self.assertIn("⚠ 子任务", self.ok("status"))

    def test_resume_parent(self):
        self.lead("--resume-parent", to="slow")     # 派活人先结束，子任务还在跑
        (self.c / "go").write_text("", encoding="utf-8")
        for i in range(150):
            if self.sub().get("handoff"):
                break
            time.sleep(0.1)
        self.assertTrue(self.sub().get("resumed"))
        runs = [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001"]
        for i in range(100):
            runs = [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001"]
            if len(runs) == 2 and runs[1].get("status") == "done":
                break
            time.sleep(0.1)
        self.assertEqual(len(runs), 2)
        self.assertEqual(self.got(2)["resume"], self.got(0)["new"])     # 0 派活人、1 子任务、2 接回的派活人
        self.assertIn("T-001-S1", self.got(2)["prompt"])
        self.assertEqual(list((self.c / "inbox" / "user").glob("*.md")), [])

    def test_abort_parent_stops_kids(self):
        self.plats["lead"]["args"][1] = "slow"
        self.launchers()
        self.ok("launch", "T-001", "codex", "--platform", "lead", "--background")
        self.wait_got(1)
        self.ok(*self.dele("--access", "readonly", to="slow"), env={"COLLAB_AGENT": "codex"})
        self.wait_got(2)
        run = [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001"][-1]
        self.ok("abort", run["run_id"])
        self.assertEqual(self.sub()["state"], "已中止")


class HandoverTest(Base):
    def test_handover(self):
        """做到一半换主负责人：原话、进度、子任务、资源锁、信都转过去；旧的不能再派、再收尾。"""
        out = self.ok("adhoc", "做个功能", "--id", "manual-claude", "--prompt", "用户的原话", "--lock", "test-env")
        mid = collab.ADHOC_ID_RE.search(out).group()
        self.ok("adhoc", "note", mid, "做了一半", "--set", "已完成=接口写好了", "--set", "踩过的坑=别用 A 方案")
        self.ok(*self.dele("--wait", "50", parent=mid, by="manual-claude"))
        self.assertIn("本来就是", self.no("adhoc", "handover", mid, "--to", "manual-claude"))
        before = (self.c / "TASKS.md").read_bytes()
        out = self.ok("adhoc", "handover", mid, "--to", "manual-codex", "--note", "接着写测试")
        for x in ("用户的原话", "接口写好了", "别用 A 方案", "接着写测试", mid + "-S1"):
            self.assertIn(x, out)
        row = collab.adhoc_row(self.c, mid)
        self.assertEqual((row["负责人"], row["状态"]), ("manual-codex", "进行中"))
        new = (self.c / "progress" / "manual-codex.md").read_text(encoding="utf-8")
        self.assertIn("接自：manual-claude", new)
        self.assertIn("别用 A 方案", new)
        self.assertIn("已移交 → manual-codex", (self.c / "progress" / "manual-claude.md").read_text(encoding="utf-8"))
        self.assertIn("持有者：manual-codex", (self.c / "locks" / "test-env.md").read_text(encoding="utf-8"))
        self.assertEqual(self.sub(mid + "-S1")["delegator"], "manual-codex")
        self.assertTrue(list((self.c / "inbox" / "manual-codex").glob("*S1*")))
        self.assertIn("负责人是 manual-codex", self.no(*self.dele(parent=mid, by="manual-claude")))
        self.assertIn("已经移交给", self.no("adhoc", "done", mid, env={"COLLAB_ADHOC_ID": "manual-claude"}))
        self.ok(*self.dele("--wait", "50", parent=mid, by="manual-codex"))
        self.assertIn("用户的原话", (self.c / "dispatch" / ("%s-manual-codex.md" % mid)).read_text(encoding="utf-8"))
        self.ok("adhoc", "handover", mid, "--to", "manual-claude")      # 还能换回来
        self.ok("adhoc", "done", mid, "--summary", "好了", env={"COLLAB_ADHOC_ID": "manual-claude"})
        self.assertIn("不用移交", self.no("adhoc", "handover", mid, "--to", "manual-codex"))
        self.assertEqual((self.c / "TASKS.md").read_bytes(), before)
        self.assertFalse((self.c / "locks" / "test-env.md").exists())

    def test_formal_task_goes_to_coordinator(self):
        before = (self.c / "TASKS.md").read_bytes()
        self.assertIn("由协调者改", self.ok("adhoc", "handover", "T-001", "--to", "manual-claude"))
        self.assertEqual(len(list((self.c / "inbox" / "coordinator").glob("*handover*"))), 1)
        self.assertEqual((self.c / "TASKS.md").read_bytes(), before)


class ScanTest(Base):
    def test_request(self):
        """沙箱外代为拉起：默认拒绝；打开后重新检查，合格才拉起。"""
        (self.c / "watchdog.json").write_text(json.dumps({"delegate_requests": {"enabled": True}}), encoding="utf-8")
        chk = Path(self.tmp.name) / "c.json"
        chk.write_text("{}", encoding="utf-8")
        self.assertIn("不接受验收合约", self.no(*self.dele("--request", "--check", chk)))
        self.ok(*self.dele("--request"))
        self.assertEqual(self.sub()["state"], "待拉起")
        self.ok("watch")
        self.ok("delegate", "wait", "T-001-S1", "--timeout", "30")
        self.ok(*self.dele("--request"))
        s = self.sub("T-001-S2")
        s["level"], s["user_approved"] = "full", "假的"      # 请求被改过：重新检查时拦下
        collab.write_json(collab.subs_dir(self.c) / "T-001-S2.json", s)
        self.assertIn("代为拉起被拒", self.ok("watch"))
        self.assertEqual(self.sub("T-001-S2")["state"], "没做完")
        self.assertEqual(len(list((self.c / "got").glob("*.json"))), 1)

    def test_failed_reported_once(self):
        self.ok(*self.dele(to="fail"))
        for i in range(100):
            if self.sub().get("handoff"):
                break
            time.sleep(0.1)
        out = self.ok("watch")
        self.assertNotIn("运行失败", out)
        self.assertEqual(len(list((self.c / "inbox" / "codex").glob("*.md"))), 1)
        self.assertIn("没做完", self.ok("delegate", "show", "T-001-S1"))
        self.assertIn("整段重发原指令", self.no("retry", "T-001-S1"))     # 脚本代记的状态不算执行人的进度

    def test_dispute_goes_to_delegator(self):
        self.ok(*self.dele("--wait", "50"))
        self.ok("dispute", "open", "T-001-S1", "--agent", "work-t001-s1", "--text", "不对")
        self.assertEqual(len([f for f in (self.c / "inbox" / "codex").glob("*OBJ*")]), 1)
        self.assertEqual(list((self.c / "inbox" / "coordinator").glob("*.md")), [])
        self.no("dispute", "reply", "OBJ-T-001-S1-1", "--action", "adopt", "--text", "x", env={"COLLAB_AGENT": "work-t001-s1"})
        self.ok("dispute", "reply", "OBJ-T-001-S1-1", "--action", "adopt", "--text", "改")


class PlatformTest(unittest.TestCase):
    def test_builtin_work(self):
        f = lambda exe, **k: collab.resolve_access(dict({"exe": [exe]}, **k), exe, "work")
        self.assertEqual(f("claude"), ("work", ["--permission-mode", "auto", "--permission-prompts", "none"]))
        self.assertEqual(f("claude", work_mode="acceptEdits", work_allow=["Bash(pytest *)", "Edit"])[1][-2:], ["--allowedTools", "Bash(pytest *),Edit"])
        self.assertEqual((f("codex")[0], f("agy")[0], f("opencode")[0]), ("workspace-write", "auto", "build"))
        self.assertEqual(f("x", access={"modes": {"w": {"args": ["-w"]}}, "aliases": {"write": "w"}}), ("w", ["-w"]))

    def test_example_sessions(self):
        cfg = json.loads((REPO / ".collab" / "launchers.example.json").read_text(encoding="utf-8"))
        self.assertTrue(collab.uses_key(cfg["platforms"]["claude"]["args"], "new_session"))
        self.assertFalse(collab.uses_key(cfg["platforms"]["opencode"]["args"], "new_session"))   # 自己定 ID 会被免费模型当成额度用完
        for p, ev, sid in (("antigravity", "agy-json", "1657f712-a5ea-441a-a912-642d269891e5"), ("opencode", "opencode-json", "ses_d5e6a0c87ffeuG6y")):
            spec = cfg["platforms"][p]
            self.assertEqual(spec["events"], ev)
            self.assertEqual(collab.find_session(spec, "session id: %s\n" % sid), sid)

    def test_deny(self):
        with tempfile.TemporaryDirectory() as t:
            c = Path(t).resolve() / ".collab"
            c.mkdir()
            cfg = {"deny_paths": ["secrets"]}
            (c / "agy-permissions.json").write_text('{"permissions": {"allow": [], "deny": []}}', encoding="utf-8")
            argv, _ = collab.apply_deny(c, cfg, {"exe": ["claude"]}, "claude", ["claude"], "r", None, False)
            self.assertEqual(argv[1], "--disallowedTools")
            self.assertRegex(argv[2], r"^Read\(//.*/secrets\),Read\(//.*/secrets/\*\*\),Edit\(")
            argv, _ = collab.apply_deny(c, cfg, {"exe": ["agy"]}, "agy", ["agy", "--settings", str(c / "agy-permissions.json")], "r", None, True)
            deny = json.loads(Path(argv[2]).read_text(encoding="utf-8"))["permissions"]["deny"]
            import re
            rx = re.compile(deny[-1][len("command(regex:"):-1])
            for line in ("cat secrets/a", r"type D:\p\secrets\k", "Get-Content 'secrets/x'", "ls secrets"):
                self.assertTrue(rx.fullmatch(line), line)
            self.assertFalse(rx.fullmatch("python test_secretsanta.py"))
            _, notes = collab.apply_deny(c, cfg, {"exe": ["codex"]}, "codex", ["codex"], "r", None, False)
            self.assertIn("只靠规则约束", notes[0])

    def test_agy_events(self):
        st, out = {}, []
        for e in ({"event": "init", "conversation_id": "abc"},
                  {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "ACTIVE", "text_delta": "一\n"}},
                  {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "text_delta": "二\n"}},
                  {"event": "result", "result": {"status": "SUCCESS", "response": "一\n二\n"}}):
            out += collab.agy_event_lines(e, st)
        self.assertEqual(out, ["session id: abc", "一", "二"])
        self.assertNotIn("failed", st)
        collab.agy_event_lines({"event": "result", "result": {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "command"}]}}, st)
        self.assertIn("没放行", st["failed"])

    def test_opencode_events(self):
        st, out = {}, []
        for e in ({"type": "step_start", "sessionID": "ses_1", "part": {}},
                  {"type": "text", "sessionID": "ses_1", "part": {"text": "一\n二"}},
                  {"type": "tool_use", "sessionID": "ses_1", "part": {"tool": "shell", "state": {"input": {"command": "x"}, "output": "42\r\n"}}}):
            out += collab.opencode_event_lines(e, st)
        self.assertEqual(out, ["session id: ses_1", "一", "二", "exec", 'shell {"command": "x"}', "42"])
        err = collab.opencode_event_lines({"type": "error", "sessionID": "ses_1", "error": {
            "type": "provider.free-limit", "message": "Free usage limit reached.", "retryAfterMs": 4491000}}, st)
        row = collab.classify_error("failed", "\n".join(err))
        self.assertEqual(row["error_class"], "quota")
        self.assertTrue(row.get("reset_at"), row)


if __name__ == "__main__":
    unittest.main()
