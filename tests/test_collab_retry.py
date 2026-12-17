"""collab.py 自测（只用标准库）：错误分类、额度用完停止、账本防重复续跑、会话续接、无输出判卡死、
人工中止、codex JSON 事件、指令走 stdin、多账号与托管模式换账号、版本核对。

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
    import json, os, sys, time
    mode = sys.argv[1]
    print("ARGV " + " ".join(sys.argv[2:]))
    if os.environ.get("COLLAB_TEST_HOME"):
        print("HOME_VAR " + os.environ["COLLAB_TEST_HOME"])
    if mode == "stdin":
        print("STDIN " + sys.stdin.read()[:40].replace("\\n", " "))
        sys.exit(0)
    if mode in ("json", "json_quota"):
        ev = lambda **e: print(json.dumps(e), flush=True)
        ev(type="thread.started", thread_id="0199ffff-0000-1111-2222-333333333333")
        ev(type="turn.started")
        ev(type="item.started", item={"id": "1", "type": "command_execution", "command": "ls -la", "status": "in_progress"})
        ev(type="item.completed", item={"id": "1", "type": "command_execution", "command": "ls -la",
                                        "aggregated_output": "a.txt\\nb.txt", "exit_code": 0, "status": "completed"})
        if mode == "json_quota":
            ev(type="turn.failed", error={"message": "You've hit your usage limit. Try again in 3 hours."})
            sys.exit(1)
        ev(type="item.completed", item={"id": "2", "type": "agent_message", "text": "done"})
        ev(type="turn.completed", usage={"input_tokens": 1000, "cached_input_tokens": 750, "output_tokens": 50,
                                         "reasoning_output_tokens": 10})
        sys.exit(0)
    print("session id: 0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee", flush=True)
    if mode == "hang":
        time.sleep(30)
    if mode == "loop":
        for _ in range(5):
            print("exec\\npytest tests/x in /w\\n succeeded in 1ms:", flush=True)
        time.sleep(30)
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

    def test_codex_resume_args(self):
        cfg = json.loads((REPO / ".collab" / "launchers.example.json").read_text(encoding="utf-8"))
        items = cfg["platforms"]["codex"]["args"]
        base = {"prompt": "PROMPT", "workdir": "W", "collab": "C", "task": "T", "agent": "a", "windows": "1"}
        new = collab.expand_args(items, base)
        self.assertEqual(new[:2], ["exec", "--skip-git-repo-check"])
        self.assertIn("-C", new)
        self.assertEqual(new[new.index("--sandbox") + 1], "workspace-write")
        self.assertEqual(new[-1], "-")                 # 指令走 stdin
        self.assertNotIn("PROMPT", new)
        self.assertIn("--json", new)
        self.assertTrue(cfg["platforms"]["codex"]["prompt_stdin"])
        fast = collab.expand_args(items, dict(base, speed="fast"))
        self.assertEqual(fast[fast.index("service_tier=fast") - 1], "-c")
        self.assertNotIn("service_tier=fast", collab.expand_args(items, dict(base, speed="fast", session="SID")))
        res = collab.expand_args(items, dict(base, session="SID", model="m", effort="high"))
        self.assertEqual(res[:2], ["exec", "resume"])
        self.assertNotIn("-C", res)          # resume 不接受 -C / --sandbox
        self.assertNotIn("--sandbox", res)
        self.assertIn("sandbox_mode=workspace-write", res)
        self.assertIn("windows.sandbox=unelevated", res)
        self.assertEqual(res[-2:], ["SID", "-"])
        self.assertIn("--json", res)
        ro = collab.expand_args(items, dict(base, session="SID", readonly="1", ephemeral="1"))
        self.assertIn("sandbox_mode=read-only", ro)
        self.assertNotIn("sandbox_mode=workspace-write", ro)
        self.assertNotIn("--ephemeral", ro)
        b = collab.platform_cfg(cfg, "codex-b")
        self.assertEqual(b["args"], items)
        self.assertIn("CODEX_HOME", b["env"])
        self.assertEqual(collab.account_group(cfg, "codex-b"), ("codex", ["codex", "codex-b"]))
        self.assertEqual(collab.loop_hint("exec\nls in /w\n ok\n" * 4, cfg["platforms"]["codex"]["loop_regex"]),
                         "ls in /w")
        self.assertEqual(collab.loop_hint("exec\nls in /w\nexec\npwd in /w\n" * 2,
                                          cfg["platforms"]["codex"]["loop_regex"]), "")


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
        for mode in ("quota", "quota_noreset", "net", "auth", "ok", "ok_talks_about_limits", "hang", "loop",
                     "stdin", "json", "json_quota"):
            plats[mode] = {"auto": True, "exe": [sys.executable],
                           "args": [str(fake), mode, {"if": ["session"], "args": ["--resume", "{session}"]},
                                    {"if": ["speed"], "args": ["--speed-flag", "{speed}"]}],
                           "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [],
                           "loop_regex": r"(?m)^exec\r?\n(.+)$", "timeout_seconds": 60}
        plats["ok2"] = dict(plats["ok"])
        plats["stdin"]["prompt_stdin"] = True
        plats["json"]["events"] = plats["json_quota"]["events"] = "codex-json"
        plats["envb"] = {"extends": "ok", "env": {"COLLAB_TEST_HOME": "xyz"}}
        plats["acc"] = dict(plats["net"], family="claude", args=[str(fake), "net",
            {"unless": ["readonly"], "args": ["--permission-mode", "acceptEdits"]},
            {"if": ["readonly"], "args": ["--permission-mode", "plan"]},
            {"if": ["session"], "args": ["--resume", "{session}"]}])
        accounts = {"grp": ["quota", "ok"], "dry": ["quota", "quota_noreset"]}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats, "accounts": accounts}), encoding="utf-8")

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

    def write_progress(self, task="T-001"):
        t = (collab.now() + dt.timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M %z")
        (self.c / "progress").mkdir(exist_ok=True)
        (self.c / "progress" / "fake.md").write_text(
            "# fake 的进度\n\n## %s 测试\n\n- 状态：进行中\n- 更新时间：%s\n" % (task, t), encoding="utf-8")

    def test_session_auto_resumes_same_platform(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok", "--readonly", "--session", "auto")
        self.assertEqual(rc, 0, out)
        self.assertIn("新开会话", out)
        self.assertNotIn("--resume", out)
        first = collab.ledger_runs(self.c)[-1]
        self.assertEqual(first["session"], "0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok", "--readonly", "--session", "auto")
        self.assertEqual(rc, 0, out)
        self.assertIn("续接 %s 的会话" % first["run_id"], out)
        self.assertIn("ARGV --resume 0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee", out)
        # 别的平台（比如同一 CLI 的另一个账号）不续接这个会话
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok2", "--readonly", "--session", "auto")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("--resume", out)

    def test_session_auto_refuses_while_running(self):
        collab.ledger_append(self.c, {"run_id": "T-001-fake-x", "kind": "launch", "task": "T-001", "agent": "fake",
                                      "platform": "ok", "status": "running", "start": collab.iso(collab.now()),
                                      "timeout": 600})
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok", "--readonly", "--session", "auto")
        self.assertNotEqual(rc, 0)
        self.assertIn("正在运行", out)

    def test_retry_other_platform_drops_session(self):
        _, _, run = self.launch("net")
        self.assertTrue(run["session"])
        self.write_progress()
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok", "--readonly")
        self.assertEqual(rc, 0, out)
        self.assertIn("发「继续」", out)
        self.assertIn("换平台续跑", out)
        self.assertNotIn("--resume", out)

    def test_retry_same_platform_keeps_session(self):
        _, _, run = self.launch("net")
        self.write_progress()
        rc, out = self.run_cli("retry", run["run_id"], "--force", "--readonly")
        self.assertIn("ARGV --resume %s" % run["session"], out)

    def test_access_modes(self):
        # 3.8.0：--access 用平台原生模式名或通用写法，换掉原来按 readonly / write 切换的权限参数
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "acc", "--access", "full")
        self.assertIn("ARGV --permission-mode bypassPermissions", out)
        self.assertIn("权限：bypassPermissions", out)
        argv_line = next(l for l in out.splitlines() if l.startswith("ARGV"))
        self.assertEqual(argv_line.count("--permission-mode"), 1)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual((run["access"], run["readonly"], run["writing"]), ("bypassPermissions", False, True))
        self.write_progress()
        rc, out = self.run_cli("retry", run["run_id"], "--force")      # 续跑沿用档位
        self.assertIn("ARGV --permission-mode bypassPermissions --resume", out)
        self.assertEqual(collab.ledger_runs(self.c)[-1]["access"], "bypassPermissions")
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "acc", "--access", "plan", "--dry-run")
        self.assertIn("--permission-mode plan", out)
        self.assertIn("写入：否", out)
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "acc", "--readonly", "--dry-run")
        self.assertIn("--permission-mode plan", out)                       # 不给 --access 照旧
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "acc", "--access", "nope", "--dry-run")
        self.assertNotEqual(rc, 0)
        self.assertIn("bypassPermissions", out)
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "acc", "--access", "full", "--write", "--dry-run")
        self.assertNotEqual(rc, 0)
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok", "--access", "full", "--dry-run")
        self.assertNotEqual(rc, 0)
        self.assertIn("认不出", out)
        rc, out = self.run_cli("access", "acc")
        self.assertEqual(rc, 0, out)
        self.assertIn("内置（claude）", out)

    def test_builtin_access_fits_example_launchers(self):
        cfg = json.loads((REPO / ".collab" / "launchers.example.json").read_text(encoding="utf-8"))
        base = {"prompt": "P", "workdir": "W", "collab": "C", "task": "T", "agent": "a", "windows": "1"}
        want = {"codex": ["--sandbox", "danger-full-access"], "claude": ["--permission-mode", "bypassPermissions"],
                "antigravity": ["--mode", "accept-edits", "--dangerously-skip-permissions"], "opencode": ["--auto"]}
        for name, flags in want.items():
            spec = collab.platform_cfg(cfg, name)
            mode, args = collab.resolve_access(spec, name, "full")
            out = collab.expand_args(spec["args"], dict(base, _access={"args": args, "placed": False}))
            joined = " ".join(out)
            self.assertIn(" ".join(flags), joined, name)
            for old in ("acceptEdits", "workspace-write", "--mode plan", "--agent plan"):
                self.assertNotIn(old, joined, name)
        spec = collab.platform_cfg(cfg, "codex")
        _, args = collab.resolve_access(spec, "codex", "read-only")
        out = collab.expand_args(spec["args"], dict(base, session="S", _access={"args": args, "placed": False}))
        self.assertIn("sandbox_mode=read-only", out)
        self.assertNotIn("--sandbox", out)
        self.assertEqual(collab.cli_family(collab.platform_cfg(cfg, "codex-b")), "codex")

    def test_idle_timeout_stops_as_stalled(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "hang", "--readonly", "--idle-timeout", "2")
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["outcome"], "stalled", out)
        self.assertEqual(run["error_class"], "stalled")
        self.assertLess(run["duration_s"], 20)
        self.assertEqual(run["idle_timeout"], 2)
        self.assertIn("疑似卡死", out)
        self.assertNotEqual(rc, 0)
        rc, out = self.run_cli("status")
        self.assertIn("长时间无输出被停", out)
        rc, out = self.run_cli("retry", run["run_id"], "--platform", "ok", "--readonly")
        self.assertEqual(rc, 0, out)

    def test_loop_detected(self):
        self.run_cli("launch", "T-001", "fake", "--platform", "loop", "--readonly", "--idle-timeout", "2", "--notify")
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["outcome"], "stalled")
        self.assertEqual(run["loop_cmd"], "pytest tests/x in /w")
        self.assertIn("疑似循环", self.inbox("coordinator")[0].read_text(encoding="utf-8"))

    def test_status_shows_idle_for_running(self):
        logs = self.c / "runs" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        fresh, old, looping = logs / "a.log", logs / "b.log", logs / "c.log"
        fresh.write_text("working\n", encoding="utf-8")
        old.write_text("working\n", encoding="utf-8")
        looping.write_text("exec\nnpm test in /w\n" * 4, encoding="utf-8")
        t = __import__("time").time() - 900
        os.utime(old, (t, t))
        for rid, log in (("run-fresh", fresh), ("run-old", old), ("run-loop", looping)):
            collab.ledger_append(self.c, {"run_id": rid, "kind": "launch", "task": "T-002", "agent": "fake",
                                          "platform": "loop", "status": "running", "start": collab.iso(collab.now()),
                                          "timeout": 3600, "idle_timeout": 1800, "log": str(log)})
        rc, out = self.run_cli("status")
        self.assertEqual(rc, 0, out)
        line = lambda rid: next(l for l in out.splitlines() if rid in l and "运行中" in l)
        self.assertIn("在推进", line("run-fresh"))
        self.assertIn("空闲预警", line("run-old"))
        self.assertIn("30 分钟", line("run-old"))
        self.assertIn("疑似循环", line("run-loop"))
        self.assertIn("npm test in /w", out)

    def wait_for(self, pred, secs=15):
        end = __import__("time").time() + secs
        while __import__("time").time() < end:
            runs = collab.ledger_runs(self.c)
            if runs and pred(runs[-1]):
                return runs[-1]
            __import__("time").sleep(0.3)
        self.fail("等不到：%s" % collab.ledger_runs(self.c)[-1:])

    def test_prompt_via_stdin(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "stdin", "--readonly")
        self.assertEqual(rc, 0, out)
        self.assertIn("经 stdin 传入", out)
        self.assertIn("STDIN 你的 Agent ID 是 `fake`", out)

    def test_codex_json_events(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "json", "--readonly")
        self.assertEqual(rc, 0, out)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["session"], "0199ffff-0000-1111-2222-333333333333")
        self.assertEqual(run["usage"]["cached_input_tokens"], 750)
        self.assertEqual(run["cache_hit"], "75.0%")
        log = Path(run["log"]).read_text(encoding="utf-8")
        self.assertIn("exec\nls -la", log)
        self.assertIn(" succeeded:", log)
        self.assertNotIn('"thread.started"', log)          # 原始事件不进人读的日志
        self.assertIn("thread.started", Path(run["events_log"]).read_text(encoding="utf-8"))
        rc, out = self.run_cli("runs")
        self.assertIn("缓存 75.0%", out)

    def test_resumed_usage_is_per_turn(self):
        self.run_cli("launch", "T-001", "fake", "--platform", "json", "--readonly")
        first = collab.ledger_runs(self.c)[-1]
        # 假平台每次都报同样的累计值 1000/750；第二次手动造一个更大的累计值来模拟 resume
        collab.ledger_append(self.c, {"run_id": first["run_id"], "usage": {"input_tokens": 400, "cached_input_tokens": 300,
                                                                         "output_tokens": 20, "reasoning_output_tokens": 0}})
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "json", "--readonly", "--session", "auto")
        self.assertEqual(rc, 0, out)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["usage"]["input_tokens"], 600)
        self.assertEqual(run["usage"]["cached_input_tokens"], 450)
        self.assertEqual(run["session_usage"]["input_tokens"], 1000)
        self.assertEqual(run["cache_hit"], "75.0%")

    def test_speed_ignored_on_resume_when_fixed(self):
        cfg = json.loads((self.c / "launchers.json").read_text(encoding="utf-8"))
        cfg["platforms"]["ok"]["speed_fixed_per_session"] = True
        (self.c / "launchers.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "ok", "--readonly", "--speed", "fast",
                               "--session", "0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        self.assertEqual(rc, 0, out)
        self.assertIn("续接会话时 --speed fast 不生效", out)
        self.assertNotIn("--speed-flag", out)

    def test_codex_json_quota(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "json_quota", "--readonly")
        self.assertEqual(rc, collab.QUOTA_EXIT, out)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["outcome"], "quota")
        self.assertTrue(run["reset_at"])
        self.assertIn("usage limit", run["error_line"])

    def test_abort_background_run(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "hang", "--write", "--background")
        self.assertEqual(rc, 0, out)
        run = self.wait_for(lambda r: r.get("child_pid"))
        self.assertTrue(any(p.name != "README.md" for p in (self.c / "locks").glob("*.md")), "可写运行该拿着工作区锁")
        rc, out = self.run_cli("abort", run["run_id"], "--reason", "方向不对")
        self.assertEqual(rc, 0, out)
        run = collab.ledger_runs(self.c)[-1]
        self.assertEqual(run["outcome"], "aborted")
        self.assertEqual(run["abort_reason"], "方向不对")
        self.assertLess(run["duration_s"], 20)
        self.assertFalse(any(p.name != "README.md" for p in (self.c / "locks").glob("*.md")), "中止后锁要释放")
        notes = [p.read_text(encoding="utf-8") for p in self.inbox("coordinator")]
        self.assertTrue(any("方向不对" in n and "人工中止优先" in n for n in notes), notes)
        rc, out = self.run_cli("retry", run["run_id"])
        self.assertNotEqual(rc, 0)
        self.assertIn("人工中止", out)

    def test_abort_when_supervisor_gone(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        try:
            collab.ledger_append(self.c, {"run_id": "T-001-fake-dead", "kind": "launch", "task": "T-001",
                                          "agent": "fake", "platform": "ok", "status": "running",
                                          "start": collab.iso(collab.now()), "timeout": 600, "child_pid": child.pid})
            rc, out = self.run_cli("abort", "T-001-fake-dead", "--wait", "1")
            self.assertEqual(rc, 0, out)
            self.assertIsNotNone(child.wait(timeout=10))
            self.assertEqual(collab.find_run(self.c, "T-001-fake-dead")["outcome"], "aborted")
        finally:
            if child.poll() is None:
                child.kill()

    def test_failover_switches_account(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "grp", "--readonly", "--failover")
        self.assertEqual(rc, 0, out)
        runs = collab.ledger_runs(self.c)
        self.assertEqual([r["platform"] for r in runs], ["quota", "ok"])
        self.assertEqual(runs[0]["outcome"], "quota")
        self.assertEqual(runs[0]["failover_to"], "ok")
        self.assertEqual(runs[1]["retry_of"], runs[0]["run_id"])
        self.assertNotIn("--resume", out.split("托管模式：在")[1])   # 换账号不续接旧会话
        self.assertEqual(self.inbox("user"), [], "托管模式换了账号就不打扰用户")
        # 再用账号组：额度没恢复的 quota 被跳过
        rc, out = self.run_cli("launch", "T-002", "fake", "--platform", "grp", "--readonly")
        self.assertEqual(rc, 0, out)
        self.assertIn("选 ok", out)
        self.assertEqual(collab.ledger_runs(self.c)[-1]["platform"], "ok")
        rc, out = self.run_cli("status")
        self.assertIn("## 账号额度", out)
        self.assertIn("quota 额度用完", out)

    def test_failover_stops_when_all_used(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "dry", "--readonly", "--failover")
        self.assertEqual(rc, collab.QUOTA_EXIT, out)
        runs = collab.ledger_runs(self.c)
        self.assertEqual([r["platform"] for r in runs], ["quota", "quota_noreset"])
        self.assertNotIn("failover_to", runs[-1])
        self.assertEqual(len(self.inbox("user")), 1)
        rc, out = self.run_cli("launch", "T-002", "fake", "--platform", "dry", "--readonly")
        self.assertNotEqual(rc, 0)
        self.assertIn("没有可用账号", out)

    def test_quota_without_failover_still_stops(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "grp", "--readonly")
        self.assertEqual(rc, collab.QUOTA_EXIT, out)
        self.assertEqual(len(collab.ledger_runs(self.c)), 1)

    def test_extends_env_and_speed(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "envb", "--readonly", "--speed", "fast")
        self.assertEqual(rc, 0, out)
        self.assertIn("环境变量：COLLAB_TEST_HOME=xyz", out)
        self.assertIn("HOME_VAR xyz", out)
        self.assertIn("ARGV --speed-flag fast", out)
        self.assertEqual(collab.ledger_runs(self.c)[-1]["speed"], "fast")

    def test_version_check(self):
        d = Path(self.tmp.name) / "copies"
        (d / "a").mkdir(parents=True)
        (d / "b").mkdir()
        (d / "a" / "collab.py").write_bytes(SCRIPT.read_bytes())
        (d / "b" / "collab.py").write_text("# old\n", encoding="utf-8")
        rc, out = self.run_cli("version", "--check", str(d))
        self.assertNotEqual(rc, 0)
        self.assertIn(collab.KIT_VERSION, out)
        self.assertIn("一致 %s" % collab.KIT_VERSION, out)
        self.assertIn("不一致 （无版本号", out)
        rc, out = self.run_cli("version", "--check", str(d / "a"))
        self.assertEqual(rc, 0, out)

    def test_status_and_runs_show_quota(self):
        self.launch("quota")
        rc, out = self.run_cli("status")
        self.assertEqual(rc, 0, out)
        self.assertIn("额度/限流用完", out)
        rc, out = self.run_cli("runs")
        self.assertIn("重置", out)

    def _set_kill_note(self, note):
        p = self.c / "launchers.json"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        for k in ("hang", "ok"):
            cfg["platforms"][k]["kill_note"] = note
        p.write_text(json.dumps(cfg), encoding="utf-8")

    def test_kill_note_on_abort(self):
        note = "KILLNOTE-后台会话不会停"
        self._set_kill_note(note)
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "hang", "--write", "--background")
        self.assertEqual(rc, 0, out)
        run = self.wait_for(lambda r: r.get("child_pid"))
        rc, out = self.run_cli("abort", run["run_id"], "--reason", "x")
        self.assertEqual(rc, 0, out)
        self.assertIn(note, out)
        notes = [p.read_text(encoding="utf-8") for p in self.inbox("coordinator")]
        self.assertTrue(any(note in n for n in notes), notes)
        self.assertEqual(collab.kill_note(self.c, "nope"), "")

    def test_kill_note_when_supervisor_gone(self):
        note = "KILLNOTE-2"
        self._set_kill_note(note)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        try:
            collab.ledger_append(self.c, {"run_id": "T-001-fake-dead", "kind": "launch", "task": "T-001",
                                          "agent": "fake", "platform": "ok", "status": "running",
                                          "start": collab.iso(collab.now()), "timeout": 600, "child_pid": child.pid})
            rc, out = self.run_cli("abort", "T-001-fake-dead", "--wait", "1")
            self.assertEqual(rc, 0, out)
            self.assertIn(note, out)
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    unittest.main(verbosity=2)
