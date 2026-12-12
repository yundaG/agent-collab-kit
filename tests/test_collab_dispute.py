"""collab.py 3.2.0 自测：异议与用户仲裁、相关任务参考（只用标准库）。

运行：python tests/test_collab_dispute.py
在临时目录里装一套 .collab，用假平台（本机 Python）跑真实的 launch / retry / dispute，不碰真实项目。
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"

spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

# 假平台：mode=ok 直接结束；mode=object 像真工作者一样在运行中调用 collab.py dispute open
FAKE = textwrap.dedent('''
    import os, subprocess, sys
    mode, script, collab_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    prompt = sys.stdin.read() if not sys.stdin.isatty() else ""
    open(os.path.join(collab_dir, "last_prompt.txt"), "w", encoding="utf-8").write(prompt)
    print("session id: 0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee", flush=True)
    if mode == "object":
        r = subprocess.run([sys.executable, script, "--collab", collab_dir, "dispute", "open", os.environ["COLLAB_TASK"],
                            "--agent", os.environ["COLLAB_AGENT"], "--kind", "conflict",
                            "--text", "指令要删 data/ 目录，和共同约束第 2 条冲突", "--proposal", "改为归档"])
        sys.exit(r.returncode)
    sys.exit(0)
''')

TASKS = textwrap.dedent('''
    # 任务总表

    | 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |
    | --- | --- | --- | --- | --- | --- | --- | --- | --- |
    | T-001 | 修复登录页超时重试 | fake | 进行中 | 登录接口超时后自动重试三次 | src/login | 无 | 2026-12-03 10:00 +08:00 | 无 |
    | T-002 | 登录接口超时排查 | old | 已交付 | 查清登录接口超时的原因 | src/login | 无 | 2026-12-02 10:00 +08:00 | 无 |
    | T-003 | 写周报模板 | doc | 进行中 | 周报 markdown 模板 | docs | 无 | 2026-12-02 10:00 +08:00 | 无 |
''')

OLD_PROGRESS = textwrap.dedent('''
    # old 的进度

    ## T-002 登录接口超时排查

    - 状态：已交付
    - 更新时间：2026-12-02 18:00 +08:00
    - 已完成：定位到网关 keepalive 只有 5 秒，超时都发生在空闲连接复用时
    - 验证与待验证：把 keepalive 调到 60 秒后压测 1 小时无超时
    - 踩过的坑：一开始以为是数据库慢，加索引没用，白花半天
    - 阻塞或依赖：无
    - 建议入 MEMORY：<可复用的稳定事实，或「无」>

    ## 日志

    - 2026-12-02 18:00 +08:00 T-002 交付
''')


class DisputeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                       check=True, capture_output=True)
        self.c = root / ".collab"
        (self.c / "TASKS.md").write_text(TASKS, encoding="utf-8")
        (self.c / "progress" / "old.md").write_text(OLD_PROGRESS, encoding="utf-8")
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        plats = {m: {"auto": True, "exe": [sys.executable], "prompt_stdin": True,
                     "args": [str(fake), m, str(SCRIPT), str(self.c), {"if": ["session"], "args": ["--resume", "{session}"]}],
                     "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [], "timeout_seconds": 60}
                 for m in ("ok", "object")}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")
        (self.c / "checks").mkdir(exist_ok=True)
        (self.c / "checks" / "T-001.json").write_text(json.dumps({"checks": [
            {"type": "file", "path": ".collab/TASKS.md"}]}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *a):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=env)
        return r.returncode, r.stdout + r.stderr

    def ok(self, *a):
        rc, out = self.cli(*a)
        self.assertEqual(rc, 0, out)
        return out

    def state(self, did):
        return json.loads((self.c / "disputes" / did / "state.json").read_text(encoding="utf-8"))

    def mails(self, box):
        d = self.c / "inbox" / box
        return sorted(p.read_text(encoding="utf-8") for p in d.glob("*.md")) if d.exists() else []

    def launch(self, platform, *extra):
        return self.cli("launch", "T-001", "fake", "--platform", platform, "--readonly", *extra)

    def test_full_flow_escalates_to_user_and_records_ruling(self):
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--kind", "wrong", "--text", "重试三次会放大网关压力",
                "--proposal", "先按 T-002 的结论调 keepalive")
        did = "OBJ-T-001-1"
        self.assertEqual(self.state(did)["state"], collab.D_WAIT_COORD)
        self.assertTrue(any("必须回应" in m for m in self.mails("coordinator")))
        # 等协调者回应时不派、不续跑原指令
        rc, out = self.launch("ok")
        self.assertNotEqual(rc, 0)
        self.assertIn(did, out)
        # 工作者不能抢着说话，别人也不能替它反对
        rc, out = self.cli("dispute", "reply", did, "--action", "object", "--text", "x")
        self.assertNotEqual(rc, 0)
        self.ok("dispute", "reply", did, "--action", "rebut", "--text", "产品要求必须重试")
        self.assertEqual(self.state(did)["state"], collab.D_WAIT_AGENT)
        self.assertTrue(any("坚持原方案" in m for m in self.mails("fake")))
        rc, out = self.cli("dispute", "reply", did, "--action", "object", "--as", "other", "--text", "x")
        self.assertNotEqual(rc, 0)
        # 待工作者回应时可以派：开工指令里带着协调者的回应
        rc, out = self.launch("ok")
        self.assertEqual(rc, 0, out)
        prompt = (self.c / "last_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("产品要求必须重试", prompt)
        self.assertIn("--action accept", prompt)
        # 第 2 轮
        self.ok("dispute", "reply", did, "--action", "object", "--text", "网关日志显示重试会雪崩")
        st = self.state(did)
        self.assertEqual((st["state"], st["round"]), (collab.D_WAIT_COORD, 2))
        self.ok("dispute", "reply", did, "--action", "rebut", "--text", "还是要重试")
        # 第 3 次反对超过上限 2 轮，自动交用户
        self.ok("dispute", "reply", did, "--action", "object", "--text", "我仍然认为不行")
        st = self.state(did)
        self.assertEqual(st["state"], collab.D_WAIT_USER)
        letters = self.mails("user")
        self.assertEqual(len(letters), 1)
        self.assertIn("我仍然认为不行", letters[0])
        self.assertIn("还是要重试", letters[0])
        self.assertIn("dispute rule", letters[0])
        # 仲裁前 launch、retry 都被挡
        rc, out = self.launch("ok")
        self.assertNotEqual(rc, 0)
        run = collab.ledger_runs(self.c)[-1]
        rc, out = self.cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("未结的异议", out)
        board = self.ok("status")
        self.assertIn("## 异议", board)
        self.assertIn("等用户仲裁", board)
        # 用户裁决
        self.ok("dispute", "rule", did, "--side", "other", "--text", "重试一次，同时把 keepalive 调到 60 秒",
                "--source", "对话 2026-12-12 12:00")
        st = self.state(did)
        self.assertEqual(st["state"], collab.D_RULED)
        self.assertEqual(st["decision"], "D-001")
        dec = (self.c / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn("| D-001 |", dec)
        self.assertIn("另定方案：重试一次，同时把 keepalive 调到 60 秒", dec)
        self.assertEqual([r["决策 ID"] for r in collab.md_table(dec)], ["D-001"])
        self.assertTrue(any("用户已裁决" in m for m in self.mails("fake")))
        # 裁决后能派，开工指令带着裁决
        rc, out = self.launch("ok")
        self.assertEqual(rc, 0, out)
        self.assertIn("keepalive 调到 60 秒", (self.c / "last_prompt.txt").read_text(encoding="utf-8"))
        rc, out = self.cli("dispute", "reply", did, "--action", "object", "--text", "x")
        self.assertNotEqual(rc, 0)
        # 第二次裁决编号递增
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "又一个问题", "--escalate")
        self.ok("dispute", "rule", "OBJ-T-001-2", "--side", "worker", "--text", "听工作者的")
        dec = (self.c / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertEqual([r["决策 ID"] for r in collab.md_table(dec)], ["D-001", "D-002"])

    def test_adopt_accept_withdraw(self):
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "a")
        rc, out = self.cli("dispute", "open", "T-001", "--agent", "fake", "--text", "b")
        self.assertNotEqual(rc, 0, "同一任务同一人已有未结异议时不再开新的")
        self.ok("dispute", "reply", "OBJ-T-001-1", "--action", "adopt", "--text", "你说得对，改为归档")
        st = self.state("OBJ-T-001-1")
        self.assertEqual((st["state"], st["resolution"]), (collab.D_RESOLVED, "协调者采纳异议"))
        self.assertIn("改为归档", collab.dispute_note(self.c, "T-001", "fake"))
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "c")
        self.ok("dispute", "reply", "OBJ-T-001-2", "--action", "revise", "--text", "范围缩小到 src/login")
        self.ok("dispute", "reply", "OBJ-T-001-2", "--action", "accept")
        self.assertEqual(self.state("OBJ-T-001-2")["state"], collab.D_RESOLVED)
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "d")
        self.ok("dispute", "reply", "OBJ-T-001-3", "--action", "withdraw")
        self.assertEqual(self.state("OBJ-T-001-3")["state"], collab.D_WITHDRAWN)
        out = self.ok("dispute", "list", "--all")
        self.assertEqual(out.count("OBJ-T-001-"), 3)
        self.assertIn("没有未结的异议", self.ok("dispute", "list"))
        self.assertIn("你说得对", self.ok("dispute", "show", "OBJ-T-001-1"))
        self.assertTrue(self.ok("launch", "T-001", "fake", "--platform", "ok", "--readonly"))

    def test_escalate_directly(self):
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--kind", "risk", "--text", "要删生产库", "--escalate")
        self.assertEqual(self.state("OBJ-T-001-1")["state"], collab.D_WAIT_USER)
        self.assertEqual(len(self.mails("user")), 1)
        rc, out = self.cli("dispute", "reply", "OBJ-T-001-1", "--action", "rebut", "--text", "x")
        self.assertNotEqual(rc, 0)

    def test_run_that_objects_is_marked_disputed(self):
        rc, out = self.cli("launch", "T-001", "fake", "--platform", "object", "--readonly", "--verify")
        self.assertEqual(rc, collab.DISPUTE_EXIT, out)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["outcome"], "disputed")
        self.assertEqual(run["disputes"], ["OBJ-T-001-1"])
        self.assertNotIn("verdict", run, "提了异议就不跑验收")
        self.assertEqual(self.state("OBJ-T-001-1")["run_id"], run["run_id"])
        self.assertIn("提出异议", self.ok("runs"))
        # 有未结异议时 retry 被挡，--force 可以过
        rc, out = self.cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("未结的异议", out)

    def test_progress_state_without_dispute_warns(self):
        (self.c / "progress" / "fake.md").write_text(textwrap.dedent('''
            # fake

            ## T-001 修复登录页超时重试

            - 状态：有异议
            - 更新时间：2026-12-03 10:00 +08:00
        '''), encoding="utf-8")
        board = self.ok("status")
        self.assertIn("没有它的异议单", board)
        self.assertIn("小时未更新", board)        # 没有异议单时照常按停滞提醒
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "a")
        board = self.ok("status")
        self.assertIn("[异议 OBJ-T-001-1：待协调者回应]", board)
        self.assertNotIn("没有它的异议单", board)
        self.assertNotIn("小时未更新", board)     # 在等回应或仲裁，不算停滞

    def test_related_tasks_and_lessons_in_prompt(self):
        rel = collab.related_tasks(self.c, "T-001")
        self.assertEqual([r["任务 ID"] for _, r, _ in rel], ["T-002"])
        out = self.ok("prompt", "T-001", "fake")
        self.assertIn("T-002 登录接口超时排查", out)
        self.assertIn("keepalive 只有 5 秒", out)
        self.assertIn("加索引没用", out)
        self.assertNotIn("可复用的稳定事实", out, "模板占位不该摘进来")
        self.assertNotIn("周报", out.split("可能相关的任务")[1])
        self.assertIn("dispute open T-001 --agent fake", out)
        self.assertIn("T-002", self.ok("related", "T-001"))
        self.assertIn("T-003", self.ok("related", "--text", "周报模板"))
        self.assertIn("没有找到", self.ok("related", "T-003"))

    def test_old_template_still_gets_notes(self):
        (self.c / "templates" / "DISPATCH.md").write_text("你是 {agent}，做 {task_id}。\n", encoding="utf-8")
        out = self.ok("prompt", "T-001", "fake")
        self.assertIn("可能相关的任务", out)
        self.assertIn("dispute open", out)
        self.assertNotIn("{", out.split("（已写入")[0].replace("{task_id}", ""))

    def test_init_skips_project_disputes(self):
        self.ok("dispute", "open", "T-001", "--agent", "fake", "--text", "a")
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.ok("init", str(other))
        self.assertTrue((other / ".collab" / "disputes").is_dir())
        self.assertEqual([p.name for p in (other / ".collab" / "disputes").iterdir()], ["README.md"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
