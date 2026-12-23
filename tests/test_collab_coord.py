"""collab.py 3.12.0 自测：协调者是一个位置（coord）、在任才能改总表（task、launch --as）。只用标准库。

运行：python tests/test_collab_coord.py
在临时目录里装一套 .collab，用假平台跑真实命令，不碰真实项目。
"""
import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"
spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)
SAID = "这段时间你当协调者"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "proj"
        self.root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(self.root)], check=True, capture_output=True)
        self.c = self.root / ".collab"
        (self.c / "launchers.json").write_text(json.dumps({"platforms": {"p": {
            "exe": [sys.executable], "args": ["-c", "import sys; print(len(sys.stdin.read()))"], "prompt_stdin": True, "version_args": [], "timeout_seconds": 60}}}), encoding="utf-8")
        p = self.c / "COORDINATOR.md"
        p.write_text(p.read_text(encoding="utf-8").replace("`<协调者ID>`", "`boss`").replace("<例如：claude.ai 项目里的云端 Claude / 本地 Codex / 用户本人>", "云端某处"), encoding="utf-8")

    def tearDown(self):
        for i in range(40):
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

    def ok(self, *a, **k):
        code, out = self.cli(*a, **k)
        self.assertEqual(code, 0, out)
        return out

    def no(self, *a, **k):
        code, out = self.cli(*a, **k)
        self.assertNotEqual(code, 0, out)
        return out

    def take(self, who="manual-claude", *a):
        return self.ok("coord", "take", "--id", who, "--prompt", SAID, *a)

    def text(self, *p):
        return self.c.joinpath(*p).read_text(encoding="utf-8")

    def seat(self):
        return collab.coordinator_id(self.c)


class SeatTest(Base):
    def test_take_and_back(self):
        self.assertIn("boss", self.ok("coord"))
        (self.c / "inbox" / "coordinator" / "x.md").write_text("# 有事\n", encoding="utf-8")
        self.ok("task", "new", "做导出", "--as", "boss", "--owner", "codex")
        self.ok("dispute", "open", "T-001", "--agent", "codex", "--text", "不对")
        body = self.text("COORDINATOR.md").split("## 职责")[1]
        out = self.take()
        for x in ("接手清单", "T-001 做导出", "OBJ-T-001-1", "x.md", "只有用户能定的"):
            self.assertIn(x, out)
        self.assertEqual(self.seat(), "manual-claude")
        top, rest = self.text("COORDINATOR.md").split("## 职责")
        self.assertIn(SAID, top)
        self.assertIn("Claude", top)
        self.assertEqual(rest, body)                                   # 只改顶部表格
        self.assertIn(SAID, self.text("COORDINATOR-LOG.md"))
        self.assertEqual(collab.load_dispute(self.c, "OBJ-T-001-1")["coordinator"], "manual-claude")
        self.assertTrue(list((self.c / "inbox" / "boss").glob("*coord*")))
        self.assertTrue([f for f in (self.c / "inbox" / "user").glob("*.md") if SAID in f.read_text(encoding="utf-8")])
        self.assertTrue(list((self.c / "runs" / "coord").glob("*-boss/TASKS.md")))
        self.assertIn("已经是协调者", self.take())
        self.ok("coord", "back", "--id", "manual-claude", "--note", "都办完了")
        self.assertEqual(self.seat(), "boss")
        self.assertIn("云端某处", self.text("COORDINATOR.md"))          # 换回来恢复原来的写法
        self.assertEqual([x["id"] for x in collab.coord_terms(self.c)], ["boss", "manual-claude", "boss"])

    def test_only_user_appoints(self):
        self.assertIn("只由用户委托", self.no("coord", "take", "--id", "manual-codex"))
        self.assertIn("拉起来干活的", self.no("coord", "take", "--id", "manual-codex", "--prompt", SAID, env={"COLLAB_RUN_ID": "r"}))
        self.no("coord", "take", "--id", "manual-codex", "--prompt", SAID, env={"COLLAB_DISCUSS": "DSC-001"})
        self.assertIn("要么是现任", self.no("coord", "back", "--id", "manual-codex"))
        self.assertIn("没有前一任", self.no("coord", "back", "--id", "boss"))
        self.assertEqual(self.seat(), "boss")

    def test_hours_expire(self):
        self.take("manual-codex", "--hours", "2")
        self.assertIn("自动交回", self.text("COORDINATOR.md"))
        self.take("manual-codex", "--hours", "3")                       # 续时间，不算换人
        self.assertEqual(len(collab.coord_terms(self.c)), 2)
        terms = collab.coord_terms(self.c)
        terms[-1]["until"] = collab.iso(collab.now() - dt.timedelta(minutes=1))
        collab.coord_save_terms(self.c, terms)
        self.assertIn("已交回 boss", self.no("coord", "check", "--id", "manual-codex"))
        self.assertEqual(self.seat(), "boss")

    def test_expire_by_scan_and_no_limit_by_default(self):
        self.take("manual-codex")
        self.assertEqual(collab.coord_terms(self.c)[-1]["until"], "")
        self.take("manual-agy", "--hours", "1")
        terms = collab.coord_terms(self.c)
        terms[-1]["until"] = collab.iso(collab.now() - dt.timedelta(minutes=1))
        collab.coord_save_terms(self.c, terms)
        self.assertIn("任期到了", self.ok("watch"))
        self.assertEqual(self.seat(), "manual-codex")


class PowerTest(Base):
    def test_tasks_need_seat(self):
        self.ok("task", "new", "a|b", "--as", "boss", "--owner", "codex", "--goal", "目标", "--after", "T-009")
        self.take()
        before = self.text("TASKS.md")
        self.assertIn("现在的协调者是 manual-claude", self.no("task", "set", "T-001", "--as", "boss", "--state", "进行中"))
        self.assertIn("不能用 manual-claude 的名义", self.no("task", "set", "T-001", "--as", "manual-claude", "--state", "进行中", env={"COLLAB_AGENT": "codex"}))
        self.assertEqual(self.text("TASKS.md"), before)
        self.ok("task", "set", "T-001", "--as", "manual-claude", "--owner", "agy-1", "--state", "进行中", "--note", "换人")
        row = collab.parent_row(self.c, "T-001")
        self.assertEqual((row["负责人"], row["状态"], row["前置"], row["标题"], row["备注"]), ("agy-1", "进行中", "T-009", "a｜b", "换人"))
        self.assertTrue(list((self.c / "inbox" / "codex").glob("*owner*")))
        self.assertIn("没有 T-009", self.no("task", "set", "T-009", "--as", "manual-claude", "--state", "暂停"))

    def test_cannot_judge_self(self):
        self.take()
        self.ok("task", "new", "自己做的", "--as", "manual-claude", "--owner", "manual-claude")
        self.assertIn("不能自己判通过", self.no("task", "set", "T-001", "--as", "manual-claude", "--state", "已交付"))
        self.ok("task", "set", "T-001", "--as", "manual-claude", "--state", "已交付", "--user-approved", "可以了")
        self.assertIn("可以了", self.text("TASKS.md"))
        self.assertIn("待用户仲裁", self.ok("dispute", "open", "T-001", "--agent", "manual-claude", "--text", "我觉得不对"))
        self.ok("dispute", "open", "T-001", "--agent", "codex", "--text", "不对")
        self.ok("coord", "take", "--id", "codex", "--prompt", SAID)     # 提了异议的人当上协调者，也不能裁自己的
        self.assertIn("你自己提的", self.no("dispute", "reply", "OBJ-T-001-2", "--action", "adopt", "--text", "x"))

    def test_launch_checks_seat(self):
        self.ok("task", "new", "x", "--as", "boss", "--owner", "codex")
        self.ok("launch", "T-001", "codex", "--platform", "p")           # 没换过人：和以前一样
        self.assertIn("现在的协调者是 boss", self.no("launch", "T-001", "codex", "--platform", "p", "--as", "manual-codex"))
        self.take()
        self.assertIn("要报自己的 ID", self.no("launch", "T-001", "codex", "--platform", "p"))
        self.assertIn("现在的协调者是 manual-claude", self.no("launch", "T-001", "codex", "--platform", "p", "--as", "boss"))
        self.ok("launch", "T-001", "codex", "--platform", "p", "--as", "manual-claude")

    def test_launch_request_checked_again_outside(self):
        """沙箱里的协调者派正式任务：巡检在沙箱外重新核对，合格才拉起；没打开、不在任、改过字段的都拒绝。"""
        self.ok("task", "new", "x", "--as", "boss", "--owner", "codex")
        cfg = json.loads((self.c / "launchers.json").read_text(encoding="utf-8"))
        cfg["platforms"]["p"]["access"] = {"aliases": {"work": "w"}, "modes": {"w": {"args": []}}}
        cfg["platforms"]["p"]["args"].append({"access": True})
        (self.c / "launchers.json").write_text(json.dumps(cfg), encoding="utf-8")
        good = {"kind": "launch", "task": "T-001", "agent": "codex", "platform": "p", "by": "boss", "access": "work"}

        def ask(**k):
            collab.write_json(self.c / "runs" / "requests" / "launch-T-001-codex.json", dict(good, **k))
            return self.ok("watch")
        runs = lambda: [r for r in collab.ledger_runs(self.c) if r.get("task") == "T-001"]
        self.assertIn("没打开", ask())
        (self.c / "watchdog.json").write_text(json.dumps({"delegate_requests": {"enabled": True}}), encoding="utf-8")
        for bad in ({"by": "other"}, {"access": "full"}, {"task": "T-009"}, {"model": "--x"}, {"agent": "a b"}, {"platform": "q"}):
            self.assertIn("代为拉起没成", ask(**bad), bad)
        self.assertEqual(runs(), [])
        ask()
        for i in range(100):
            if runs() and runs()[0].get("status") == "done":
                break
            time.sleep(0.1)
        self.assertEqual(runs()[0]["outcome"], "ok")

    def test_codex_in_sandbox_refused(self):
        self.assertIn("没有派出去", collab.sandbox_refusal({"exe": ["codex"]}, "codex", "~/.codex"))
        self.assertEqual(collab.sandbox_refusal({"exe": ["claude"]}, "claude", "~/.claude"), "")

    def test_misaligned_row_not_touched(self):
        with open(self.c / "TASKS.md", "a", encoding="utf-8") as f:
            f.write("| T-001 | 少几格 | x |\n")
        before = self.text("TASKS.md")
        self.assertIn("不敢改", self.no("task", "set", "T-001", "--as", "boss", "--state", "暂停"))
        self.assertEqual(self.text("TASKS.md"), before)

    def test_init_is_clean(self):
        self.take()
        t = Path(self.tmp.name) / "other"
        t.mkdir()
        self.ok("init", t)
        self.assertFalse((t / ".collab" / "COORDINATOR-LOG.md").exists())
        self.assertFalse((t / ".collab" / "runs" / "coord").exists())


if __name__ == "__main__":
    unittest.main()
