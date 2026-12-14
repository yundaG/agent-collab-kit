"""collab.py 看门狗（launch --watch，3.3.0）自测：只用标准库。

运行：python tests/test_collab_watch.py
用假平台（本机 Python，按调用次数决定这次断不断、写不写进度）跑真实的 launch --watch，在临时目录里进行，不碰真实项目。
"""
import datetime as dt
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"

spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

FAKE = textwrap.dedent('''
    import datetime, json, os, sys, time
    mode, collab = sys.argv[1], sys.argv[2]
    task, agent, run_id = os.environ["COLLAB_TASK"], os.environ["COLLAB_AGENT"], os.environ["COLLAB_RUN_ID"]
    cnt = os.path.join(collab, "count-" + mode)
    n = int(open(cnt).read()) + 1 if os.path.exists(cnt) else 1
    open(cnt, "w").write(str(n))
    print("ARGV " + " ".join(sys.argv[3:]))
    print("session id: 0199aaaa-bbbb-cccc-dddd-%012d" % n, flush=True)

    def progress(state):
        os.makedirs(os.path.join(collab, "progress"), exist_ok=True)
        t = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
        with open(os.path.join(collab, "progress", agent + ".md"), "w", encoding="utf-8") as fh:
            fh.write("# %s 的进度\\n\\n## %s 测试\\n\\n- 状态：%s\\n- 更新时间：%s\\n- 第 %d 次运行\\n" % (agent, task, state, t, n))

    def net():
        print("ERROR: stream disconnected before completion: error sending request for url")
        sys.exit(1)

    def done():
        progress("待验收")
        sys.exit(0)

    if mode == "flaky":
        if n < 3:
            progress("进行中")
            net()
        done()
    if mode == "noprog":
        net()
    if mode == "quota_soon":
        if n == 1:
            print('{"resets_in_seconds": 1}')
            print("ERROR: You've hit your usage limit.")
            sys.exit(1)
        done()
    if mode == "quota_noreset":
        if n == 1:
            print("stream error: exceeded retry limit, last status: 429 Too Many Requests")
            sys.exit(1)
        done()
    if mode == "silent":
        if n == 1:
            time.sleep(30)
            sys.exit(0)
        done()
    if mode == "chatty":
        for i in range(20):
            print("working %d" % i, flush=True)
            time.sleep(0.2)
        done()
    if mode == "okprog":
        if n == 1:
            progress("进行中")
            sys.exit(0)
        done()
    if mode == "nosection":
        sys.exit(0)
    if mode == "blocked":
        progress("阻塞")
        sys.exit(0)
    if mode == "auth":
        print("ERROR: unexpected status 401 Unauthorized: token has expired, please log in again")
        sys.exit(1)
    if mode == "claim":
        d = os.path.join(collab, "runs", "claims")
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, run_id + ".retry"), "w").write('{"run_id": "coordinator"}')
        net()
    done()
''')

TASKS = textwrap.dedent('''
    # 任务总表

    | 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |
    | --- | --- | --- | --- | --- | --- | --- | --- | --- |
    | T-001 | 测试 | fake | 进行中 | 无 | 无 | 无 | 2026-12-03 10:00 +08:00 | 无 |
''')

MODES = ("flaky", "noprog", "quota_soon", "quota_noreset", "silent", "chatty", "okprog", "nosection", "blocked",
         "auth", "claim", "finish")
FAST = ["--watch-interval", "0.01", "--stale-minutes", "0"]


class WatchTest(unittest.TestCase):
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
        for mode in MODES:
            plats[mode] = {"auto": True, "exe": [sys.executable],
                           "args": [str(fake), mode, "{collab}", {"if": ["session"], "args": ["--resume", "{session}"]}],
                           "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [], "timeout_seconds": 60}
        plats["chatty"]["idle_timeout_seconds"] = 60
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *a, timeout=120):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=env, timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def watch(self, platform, *extra):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", platform, "--readonly", "--watch", *(FAST + list(extra)))
        return rc, out, self.only_watch()

    def only_watch(self):
        ws = collab.all_watches(self.c)
        self.assertEqual(len(ws), 1, ws)
        return ws[0]

    def launches(self):
        return [r for r in collab.ledger_runs(self.c) if r.get("kind") == "launch"]

    def events(self):
        return [r.get("event") for r in collab.ledger_runs(self.c) if r.get("kind") == "watch"]

    def inbox(self, box, word=""):
        return [p for p in (self.c / "inbox" / box).glob("*.md") if word in p.name]

    def lock_held(self):
        return any(p.name.startswith("watch-") for p in (self.c / "locks").glob("*.md"))

    # ---- 续跑与 K ----

    def test_flaky_resumes_until_done(self):
        rc, out, w = self.watch("flaky")
        self.assertEqual(rc, 0, out)
        self.assertEqual(w["state"], "done", out)
        runs = self.launches()
        self.assertEqual([r["outcome"] for r in runs], ["failed", "failed", "ok"])
        self.assertEqual(runs[1]["retry_of"], runs[0]["run_id"])
        self.assertEqual(runs[2]["retry_of"], runs[1]["run_id"])
        self.assertTrue(all(r.get("watch_chain") == w["chain"] for r in runs))
        self.assertIn("发「继续」", out)                      # 有进度就发「继续」
        self.assertIn("ARGV --resume 0199aaaa-bbbb-cccc-dddd-000000000001", out)   # 续接上一次的会话
        self.assertEqual(w["resumes"], 2)
        self.assertEqual(w["fails"], 0)                       # 每次都有新进度，不累计
        self.assertEqual(len(self.inbox("coordinator", "中断已自动续跑")), 2)
        self.assertEqual(len(self.inbox("coordinator", "完成")), 1)
        self.assertEqual(self.inbox("user"), [])
        self.assertEqual(self.events(), ["start", "interrupt", "resume", "interrupt", "resume", "done"])
        self.assertFalse(self.lock_held())

    def test_no_progress_gives_up_after_k(self):
        rc, out, w = self.watch("noprog", "--max-retries", "2")
        self.assertEqual(w["state"], "gave_up", out)
        self.assertEqual(len(self.launches()), 3)             # 第一次 + 续 2 次，第 3 次再断就放弃
        self.assertEqual(w["fails"], 3)
        letters = self.inbox("user", "连续失败放弃")
        self.assertEqual(len(letters), 1)
        text = letters[0].read_text(encoding="utf-8")
        self.assertIn("K=2", text)
        self.assertIn("第 3 次", text)
        self.assertEqual(len(self.inbox("coordinator", "连续失败放弃")), 1)
        self.assertFalse(self.lock_held())

    def test_ok_but_still_in_progress_resumes(self):
        rc, out, w = self.watch("okprog")
        self.assertEqual(w["state"], "done", out)
        self.assertEqual(len(self.launches()), 2)

    def test_ok_without_progress_section_stops(self):
        rc, out, w = self.watch("nosection")
        self.assertEqual(w["state"], "stopped", out)
        self.assertEqual(len(self.launches()), 1)
        self.assertIn("没有 T-001 的段落", w["note"])

    def test_blocked_state_stops(self):
        rc, out, w = self.watch("blocked")
        self.assertEqual(w["state"], "stopped")
        self.assertEqual(len(self.launches()), 1)
        self.assertIn("阻塞", w["note"])
        self.assertEqual(self.inbox("user"), [])

    def test_auth_stops_and_tells_user(self):
        rc, out, w = self.watch("auth")
        self.assertEqual(w["state"], "stopped")
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(len(self.inbox("user")), 1)

    def test_gives_way_when_retry_claimed(self):
        rc, out, w = self.watch("claim")
        self.assertEqual(w["state"], "stopped", out)
        self.assertEqual(len(self.launches()), 1)
        self.assertIn("续跑被拒", w["note"])
        self.assertEqual(len(self.inbox("coordinator", "让路")), 1)

    # ---- 额度 ----

    def test_quota_waits_for_reset_then_resumes(self):
        rc, out, w = self.watch("quota_soon")
        self.assertEqual(w["state"], "done", out)
        runs = self.launches()
        self.assertEqual([r["outcome"] for r in runs], ["quota", "ok"])
        self.assertEqual(w["quota_waits"], 1)
        self.assertEqual(w["fails"], 0)                       # 等额度不算失败
        self.assertIn("wait", self.events())
        user = self.inbox("user")
        self.assertEqual(len(user), 1)                        # 额度用完仍立刻告诉用户，但写明看门狗会续
        self.assertIn("看门狗在管", user[0].read_text(encoding="utf-8"))

    def test_quota_without_reset_uses_backoff(self):
        old = collab.QUOTA_BACKOFF_MIN
        collab.QUOTA_BACKOFF_MIN = (0.02,)                    # 1.2 秒，免得测试等 15 分钟
        argv = sys.argv
        sys.argv = ["collab.py", "--collab", str(self.c), "launch", "T-001", "fake", "--platform", "quota_noreset",
                    "--readonly", "--watch"] + FAST
        try:
            with redirect_stdout(io.StringIO()) as buf:
                with self.assertRaises(SystemExit):
                    collab.main()
        finally:
            collab.QUOTA_BACKOFF_MIN = old
            sys.argv = argv
        w = self.only_watch()
        self.assertEqual(w["state"], "done", buf.getvalue())
        self.assertEqual([r["outcome"] for r in self.launches()], ["quota", "ok"])
        self.assertIn("按退避等", buf.getvalue())

    def test_quota_too_far_gives_up(self):
        collab.ledger_append(self.c, {"run_id": "x", "kind": "launch", "platform": "p", "status": "done",
                                      "outcome": "quota", "reset_at": collab.iso(collab.now() + dt.timedelta(days=3)),
                                      "end": collab.iso(collab.now())})
        w = {"interval_min": 5, "quota_waits": 0, "failover": False}
        at, plat, why = collab.quota_free_at(self.c, w, {"platform": "p"})
        self.assertGreater(at, collab.now() + dt.timedelta(days=2))
        self.assertEqual(plat, "p")

    # ---- 进度 M 分钟不动 ----

    def test_stale_progress_kills_silent_run(self):
        t0 = time.time()
        rc, out, w = self.watch("silent", "--stale-minutes", "0.03")
        self.assertLess(time.time() - t0, 25, "应在 30 秒的假 hang 结束前停掉")
        self.assertEqual(w["state"], "done", out)
        first = self.launches()[0]
        self.assertEqual(first["outcome"], "stalled")
        self.assertEqual(first["stall_reason"], "progress")

    def test_stale_progress_spares_chatty_run(self):
        rc, out, w = self.watch("chatty", "--stale-minutes", "0.02")
        self.assertEqual(w["state"], "done", out)
        self.assertEqual([r["outcome"] for r in self.launches()], ["ok"])

    # ---- 不撞车：锁、手动 launch / retry、stop、abort ----

    def fake_watch(self, state="running", pid=None, updated=None, **kw):
        w = dict(chain="T-001-fake-chain", task="T-001", agent="fake", state=state, pid=pid or os.getpid(),
                 interval_min=5, max_retries=3, current="T-001-fake-run", runs=["T-001-fake-run"], resumes=0, fails=0,
                 started=collab.iso(collab.now()), max_hours=24, lock="watch-t-001-fake", stale_min=0)
        w.update(kw)
        collab.save_watch(self.c, w)
        if updated:
            w["updated"] = updated
            collab.write_json(collab.watch_file(self.c, w["chain"]), w)
        return w

    def test_manual_launch_and_retry_refused_while_watched(self):
        self.fake_watch()
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "finish", "--readonly")
        self.assertNotEqual(rc, 0)
        self.assertIn("watch stop", out)
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "finish", "--readonly", "--force")
        self.assertEqual(rc, 0, out)
        run = self.launches()[-1]
        rc, out = self.run_cli("retry", run["run_id"], "--readonly")
        self.assertNotEqual(rc, 0)
        self.assertIn("看门狗", out)

    def test_second_watch_refused(self):
        collab.acquire_lock(self.c, "watch-t-001-fake", "T-001-fake-chain", "T-001", 48)
        self.fake_watch()
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "finish", "--readonly", "--watch", *FAST)
        self.assertNotEqual(rc, 0)
        self.assertIn("已经有看门狗", out)

    def test_stop_while_waiting(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.Popen([sys.executable, str(SCRIPT), "--collab", str(self.c), "launch", "T-001", "fake",
                              "--platform", "quota_noreset", "--readonly", "--watch"] + FAST,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        try:
            deadline = time.time() + 60
            while time.time() < deadline:
                ws = collab.all_watches(self.c)
                if ws and ws[0].get("state") == "waiting":
                    break
                time.sleep(0.3)
            self.assertEqual(ws[0]["state"], "waiting")       # 额度没给重置时间，按退避等 15 分钟
            rc, out = self.run_cli("watch", "stop", "T-001", "--reason", "协调者接手")
            self.assertEqual(rc, 0, out)
            p.wait(timeout=30)
        finally:
            if p.poll() is None:
                p.kill()
        w = self.only_watch()
        self.assertEqual(w["state"], "stopped")
        self.assertIn("协调者接手", w["note"])
        self.assertEqual(len(self.launches()), 1)
        self.assertFalse(self.lock_held())

    def test_abort_finished_run_stops_waiting_watch(self):
        w = self.fake_watch(state="waiting")
        collab.ledger_append(self.c, {"run_id": "T-001-fake-run", "kind": "launch", "task": "T-001", "agent": "fake",
                                      "status": "done", "outcome": "quota", "start": collab.iso(collab.now())})
        rc, out = self.run_cli("abort", "T-001-fake-run", "--reason", "不做了")
        self.assertEqual(rc, 0, out)
        self.assertTrue(collab.watch_stop_file(self.c, w["chain"]).exists())

    # ---- 失联与接手 ----

    def test_lost_watch_detected_and_adopted(self):
        start = collab.now() - dt.timedelta(seconds=5)
        orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            collab.ledger_append(self.c, {
                "run_id": "T-001-fake-run", "kind": "launch", "task": "T-001", "agent": "fake", "platform": "finish",
                "status": "running", "start": collab.iso(start), "timeout": 60, "readonly": True,
                "root": str(self.c.parent), "workdir": str(self.c.parent), "pid": 99999999, "child_pid": orphan.pid,
                "watch_chain": "T-001-fake-chain"})
            self.fake_watch(pid=99999999, interval_min=0.01)
            rc, out = self.run_cli("status")
            self.assertIn("失联", out)
            self.assertIn("watch adopt", out)
            rc, out = self.run_cli("watch", "adopt", "T-001-fake-chain", "--foreground")
            self.assertEqual(rc, 0, out)
            orphan.wait(timeout=10)                           # 孤儿平台进程被停掉
        finally:
            if orphan.poll() is None:
                orphan.kill()
        runs = self.launches()
        self.assertEqual(runs[0]["outcome"], "interrupted")
        self.assertIn("看门狗接手", runs[0]["error_line"])
        self.assertEqual(runs[-1]["retry_of"], "T-001-fake-run")
        w = self.only_watch()
        self.assertEqual(w["state"], "done", out)
        self.assertIn("adopt", self.events())

    def test_adopt_refuses_live_watch(self):
        self.fake_watch()
        rc, out = self.run_cli("watch", "adopt", "T-001")
        self.assertNotEqual(rc, 0)
        self.assertIn("还活着", out)

    # ---- 后台 ----

    def test_background_watch(self):
        rc, out = self.run_cli("launch", "T-001", "fake", "--platform", "flaky", "--readonly", "--watch", "--background",
                               *FAST)
        self.assertEqual(rc, 0, out)
        self.assertIn("看门狗 PID", out)
        deadline = time.time() + 90
        w = {}
        while time.time() < deadline:
            ws = collab.all_watches(self.c)
            w = ws[0] if ws else {}
            if w.get("state") not in (None, "running", "waiting"):
                break
            time.sleep(0.5)
        self.assertEqual(w.get("state"), "done", w)
        self.assertEqual(len(self.launches()), 3)
        rc, out = self.run_cli("watch", "list")
        self.assertIn("已完成", out)
        rc, out = self.run_cli("runs")
        self.assertIn("看门狗", out)

    # ---- 小函数 ----

    def test_helpers(self):
        alive, started = collab.proc_info(os.getpid())
        self.assertTrue(alive)
        if sys.platform.startswith("linux") or os.name == "nt":
            self.assertLess(abs(started - time.time()), 24 * 3600 * 30)
        self.assertFalse(collab.proc_info(99999999)[0])
        w = {"state": "running", "pid": os.getpid(), "updated": collab.iso(collab.now()), "interval_min": 5}
        collab.mark_pid(w)
        self.assertEqual(collab.watch_lost(w), "")
        if started:                                           # PID 被别的进程复用：启动时间对不上
            self.assertIn("复用", collab.watch_lost(dict(w, pid_started=started - 100)))
        old = collab.iso(collab.now() - dt.timedelta(hours=2))
        self.assertEqual(collab.watch_lost(dict(w, updated=old)) == "", bool(started))   # 进程确认还在时不看心跳
        self.assertIn("已不在", collab.watch_lost(dict(w, pid=99999999)))
        self.assertEqual(collab.watch_lock_name("T-001", "Codex_B"), "watch-t-001-codex_b")
        (self.c / "progress").mkdir(exist_ok=True)
        (self.c / "progress" / "fake.md").write_text(
            "# p\n\n## T-001 测试\n\n- 状态：待验收，见下\n- 更新时间：2026-12-14 10:00 +08:00\n\n## T-002 别的\n\n- 状态：进行中\n",
            encoding="utf-8")
        st, t, h = collab.task_progress(self.c, "fake", "T-001")
        self.assertEqual(st, "待验收")
        self.assertEqual((t.hour, t.minute), (10, 0))
        self.assertTrue(h)
        self.assertEqual(collab.task_progress(self.c, "fake", "T-009"), ("", None, ""))
        prev = {"run_id": "r", "task": "T-001", "agent": "fake", "platform": "p", "outcome": "quota", "reset_at": ""}
        self.assertTrue(any("没给重置时间" in b for b in collab.retry_blockers(self.c, prev, "p")))
        self.assertFalse(any("没给重置时间" in b for b in collab.retry_blockers(self.c, prev, "p", quota_ok=True)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
