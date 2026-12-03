"""collab.py 错误分类、额度用完停止、账本防重复续跑的自测（只用标准库）。

运行：python tests/test_collab_retry.py
用假平台（本机 Python 打印预设的错误）跑真实的 launch / retry，在临时目录里进行，不碰真实项目。
"""
import datetime as dt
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

FAKE = textwrap.dedent('''
    import sys
    mode = sys.argv[1]
    print("session id: 0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    if mode == "quota":
        print("ERROR: You've hit your usage limit. Upgrade to Pro or try again in 2 hours 30 minutes.")
        sys.exit(1)
    if mode == "quota_noreset":
        print("stream error: exceeded retry limit, last status: 429 Too Many Requests, request id: x")
        sys.exit(1)
    if mode == "net":
        print("ERROR: stream disconnected before completion: error sending request for url")
        sys.exit(1)
    if mode == "auth":
        print("ERROR: unexpected status 401 Unauthorized: token has expired, please log in again")
        sys.exit(1)
    if mode == "ok_talks_about_limits":
        print("我修好了 rate limit 的处理，429 Too Many Requests 现在会被识别。")
        sys.exit(0)
    sys.exit(0)
''')

TASKS = textwrap.dedent('''
    # 任务总表

    | 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |
    | --- | --- | --- | --- | --- | --- | --- | --- | --- |
    | T-001 | 测试 | fake | 进行中 | 无 | 无 | 无 | 2026-12-03 10:00 +08:00 | 无 |
    | T-002 | 测试2 | fake | 进行中 | 无 | 无 | 无 | 2026-12-03 10:00 +08:00 | 无 |
''')


class ClassifyTest(unittest.TestCase):
    def cls(self, text, outcome="failed"):
        return collab.classify_error(outcome, text)

    def test_quota_messages(self):
        for t in ["ERROR: You've hit your usage limit. Upgrade to Plus to continue using Codex.",
                  "exceeded retry limit, last status: 429 Too Many Requests, request id: abc",
                  '{"error": {"code": "insufficient_quota"}}',
                  "Quota exceeded. Check your plan and billing details.",
                  "Error: rate_limit_exceeded"]:
            self.assertEqual(self.cls(t).get("error_class"), "quota", t)

    def test_other_classes(self):
        self.assertEqual(self.cls("stream disconnected before completion").get("error_class"), "network")
        self.assertEqual(self.cls("exceeded retry limit, last status: 500 Internal Server Error")["error_class"], "network")
        self.assertEqual(self.cls("401 Unauthorized: please log in again")["error_class"], "auth")
        self.assertEqual(self.cls("something odd")["error_class"], "unknown")
        self.assertEqual(self.cls("", "timeout")["error_class"], "timeout")
        self.assertEqual(self.cls("rate limit 429 too many requests", "ok"), {})
        # 改了 500 个文件 不算服务器错误
        self.assertEqual(self.cls("改了 500 个文件")["error_class"], "unknown")

    def test_only_tail_is_scanned(self):
        text = "rate limit discussed early\n" + "\n".join("line %d" % i for i in range(100)) + "\nexit"
        self.assertEqual(self.cls(text)["error_class"], "unknown")

    def test_reset_parsing(self):
        at, hint = collab.parse_reset("try again in 2 hours 30 minutes.")
        delta = collab.from_iso(at) - collab.now()
        self.assertTrue(dt.timedelta(hours=2, minutes=29) < delta <= dt.timedelta(hours=2, minutes=30), delta)
        at, _ = collab.parse_reset('{"resets_in_seconds": 600}')
        self.assertTrue(collab.from_iso(at) > collab.now())
        at, _ = collab.parse_reset("Please try again at 3:45 PM.")
        t = collab.from_iso(at)
        self.assertEqual((t.hour, t.minute), (15, 45))
        self.assertTrue(t > collab.now())
        at, _ = collab.parse_reset("Try again at Dec 3rd, 2099 3:45 PM.")
        self.assertEqual(collab.from_iso(at).year, 2099)
        self.assertEqual(collab.parse_reset("no hint here"), ("", ""))

    def test_windows_sandbox_arg(self):
        cfg = json.loads((REPO / ".collab" / "launchers.example.json").read_text(encoding="utf-8"))
        items = cfg["platforms"]["codex"]["args"]
        base = {"prompt": "p", "workdir": "w", "collab": "c", "task": "T", "agent": "a"}
        on = collab.expand_args(items, dict(base, windows="1"))
        off = collab.expand_args(items, dict(base, windows=""))
        self.assertIn("windows.sandbox=unelevated", on)
        self.assertEqual(on[on.index("windows.sandbox=unelevated") - 1], "-c")
        self.assertNotIn("windows.sandbox=unelevated", off)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                       check=True, capture_output=True)
        self.c = root / ".collab"
        (self.c / "TASKS.md").write_text(TASKS, encoding="utf-8")
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        plats = {}
        for mode in ("quota", "quota_noreset", "net", "auth", "ok", "ok_talks_about_limits"):
            plats[mode] = {"auto": True, "exe": [sys.executable], "args": [str(fake), mode],
                           "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [],
                           "timeout_seconds": 60}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *a):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=env)
        return r.returncode, r.stdout + r.stderr

    def launch(self, platform, task="T-001"):
        rc, out = self.run_cli("launch", task, "fake", "--platform", platform, "--readonly")
        return rc, out, collab.ledger_runs(self.c)[-1]

    def inbox(self, box):
        return [p for p in (self.c / "inbox" / box).glob("*.md")]

    def test_quota_stops_and_reports(self):
        rc, out, run = self.launch("quota")
        self.assertEqual(rc, collab.QUOTA_EXIT, out)
        self.assertEqual(run["outcome"], "quota")
        self.assertEqual(run["error_class"], "quota")
        self.assertTrue(run["reset_at"])
        self.assertEqual(len(self.inbox("coordinator")), 1)
        self.assertEqual(len(self.inbox("user")), 1)
        self.assertIn("额度重置时间", self.inbox("user")[0].read_text(encoding="utf-8"))
        # 重置前同平台 retry 被拒
        rc, out = self.run_cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("才重置", out)
        self.assertEqual(len(collab.ledger_runs(self.c)), 1, "被拒的 retry 不该拉起新运行")
        # 换平台可以续
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok", "--readonly")
        self.assertEqual(rc, 0, out)
        self.assertEqual(collab.ledger_runs(self.c)[-1]["retry_of"], run["run_id"])
        # 同一次运行不再续第二次
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok", "--readonly")
        self.assertNotEqual(rc, 0)
        self.assertIn("已经续跑过", out)

    def test_quota_without_reset_needs_force(self):
        rc, out, run = self.launch("quota_noreset")
        self.assertEqual(run["outcome"], "quota")
        self.assertEqual(run.get("reset_at"), "")
        rc, out = self.run_cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("没给重置时间", out)
        rc, out = self.run_cli("retry", run["run_id"], "--force")
        self.assertEqual(rc, collab.QUOTA_EXIT, out)  # 假平台仍报额度用完

    def test_network_keeps_retry_and_blocks_duplicates(self):
        rc, out, run = self.launch("net")
        self.assertEqual(rc, 1)
        self.assertEqual(run["outcome"], "failed")
        self.assertEqual(run["error_class"], "network")
        self.assertEqual(self.inbox("user"), [])
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok")
        self.assertNotEqual(rc, 0)
        self.assertIn("已经续跑过", out)

    def test_auth_blocked(self):
        rc, out, run = self.launch("auth")
        self.assertEqual(run["error_class"], "auth")
        rc, out = self.run_cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("登录失效", out)

    def test_superseded_run_blocked(self):
        _, _, old = self.launch("net")
        self.launch("ok")  # 同任务同 Agent 之后又跑了一次
        rc, out = self.run_cli("retry", old["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("已过时", out)

    def test_concurrent_claim_blocked(self):
        _, _, run = self.launch("net")
        claims = self.c / "runs" / "claims"
        claims.mkdir(parents=True, exist_ok=True)
        (claims / (run["run_id"] + ".retry")).write_text('{"run_id": "other"}', encoding="utf-8")
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok")
        self.assertNotEqual(rc, 0)
        self.assertIn("认领", out)

    def test_ok_run_not_classified(self):
        rc, out, run = self.launch("ok_talks_about_limits")
        self.assertEqual(rc, 0)
        self.assertEqual(run["outcome"], "ok")
        self.assertNotIn("error_class", run)

    def test_status_and_runs_show_quota(self):
        self.launch("quota")
        rc, out = self.run_cli("status")
        self.assertEqual(rc, 0, out)
        self.assertIn("额度/限流用完", out)
        rc, out = self.run_cli("runs")
        self.assertIn("重置", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
