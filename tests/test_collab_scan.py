"""collab.py 定时巡检（watch / watch scan）和插话信箱（steer），3.5.0 自测：只用标准库。

运行：python tests/test_collab_scan.py
在临时目录里装一套 .collab，用假平台（本机 Python）跑真实的 launch / steer / watch，不碰真实项目。
覆盖验收项：杀掉后台运行一个周期内只报一次；inbox/coordinator 放信一个周期内报；循环任务收到插话下一步就在进度里确认，
不确认时巡检消息；巡检空跑很快、不起任何子进程（不调模型）。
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
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"

spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

FAKE = textwrap.dedent('''
    import datetime, json, os, subprocess, sys, time
    mode, collab, script = sys.argv[1], sys.argv[2], sys.argv[3]
    task, agent, run_id = os.environ["COLLAB_TASK"], os.environ["COLLAB_AGENT"], os.environ["COLLAB_RUN_ID"]
    cnt = os.path.join(collab, "count-" + mode)
    n = int(open(cnt).read()) + 1 if os.path.exists(cnt) else 1
    open(cnt, "w").write(str(n))
    print("session id: 0199aaaa-bbbb-cccc-dddd-%012d" % n, flush=True)

    def progress(state, lines=()):
        t = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
        body = "".join("- %s\\n" % l for l in lines)
        with open(os.path.join(collab, "progress", agent + ".md"), "w", encoding="utf-8") as fh:
            fh.write("# %s 的进度\\n\\n## %s 测试\\n\\n- 状态：%s\\n- 更新时间：%s\\n%s" % (agent, task, state, t, body))

    def cli(*a):
        return subprocess.run([sys.executable, script, "--collab", collab] + list(a), capture_output=True)

    if mode == "sleeper":
        progress("进行中")
        time.sleep(60)
        sys.exit(0)
    if mode == "fail":
        print("ERROR: stream disconnected before completion: error sending request for url")
        sys.exit(1)
    if mode == "loop":
        acks = []
        for step in range(300):
            progress("进行中", acks + ["第 %d 步" % step])
            if cli("steer", "check", run_id, "--quiet").returncode == 10:
                s = json.load(open(os.path.join(collab, "steer", run_id + ".json"), encoding="utf-8"))
                for e in s["entries"]:
                    if not e.get("ack") and not e.get("moved_to"):
                        acks.append("已收到 steer#%d，处理方式：照做（%s）" % (e["n"], e["text"]))
                        progress("进行中", acks)
                        cli("steer", "ack", run_id, str(e["n"]), "--text", "照做")
            if os.path.exists(os.path.join(collab, "stop-loop")):
                break
            time.sleep(0.2)
        progress("待验收", acks)
        sys.exit(0)
    progress("待验收")
''')

TASKS = textwrap.dedent('''
    # 任务总表

    | 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |
    | --- | --- | --- | --- | --- | --- | --- | --- | --- |
    | T-001 | 测试 | fake | 进行中 | 无 | 无 | 无 | 2026-12-03 10:00 +08:00 | 无 |
''')

MODES = ("sleeper", "fail", "loop", "finish")


def kill_one(pid):
    """只杀这一个进程，不连带子进程（Windows 上 kill_tree 用 taskkill /T 会把平台进程一起杀掉）。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=30)
    else:
        collab.kill_tree(pid)


def wait_for(cond, timeout=30, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("等了 %s 秒条件仍不成立" % timeout)


class ScanTest(unittest.TestCase):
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
        plats = {m: {"auto": True, "exe": [sys.executable], "args": [str(fake), m, "{collab}", str(SCRIPT)],
                     "session_regex": r"session id:\s*([0-9a-fA-F-]{36})", "version_args": [], "timeout_seconds": 120}
                 for m in MODES}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")
        self.pids = []

    def tearDown(self):
        for pid in self.pids:
            collab.kill_tree(pid)
        (self.c / "stop-loop").write_text("", encoding="utf-8")
        time.sleep(0.3)
        self.tmp.cleanup()

    def cli(self, *a, timeout=120, env=None):
        e = dict(os.environ, PYTHONIOENCODING="utf-8")
        e.pop("COLLAB_RUN_ID", None)
        e.update(env or {})
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=e, timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def scan(self, *extra):
        rc, out = self.cli("watch", *extra)
        self.assertEqual(rc, 0, out)
        return out

    def state(self):
        return collab.load_watchdog_state(self.c)

    def summaries(self):
        return sorted((self.c / "inbox" / "user").glob("*-watchdog-*.md"))

    def cfg(self, obj):
        (self.c / "watchdog.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def launches(self):
        return [r for r in collab.ledger_runs(self.c) if r.get("kind") == "launch"]

    def bg(self, mode):
        rc, out = self.cli("launch", "T-001", "fake", "--platform", mode, "--readonly", "--background")
        self.assertEqual(rc, 0, out)
        r = wait_for(lambda: next((x for x in self.launches() if x.get("child_pid")), None))
        self.pids += [r["pid"], r["child_pid"]]
        wait_for(lambda: "session id" in collab.read(r["log"]))   # 平台进程已经开始干活（输出过东西）
        return r

    # ---- 验收：inbox ----

    def test_inbox_letter_notified_once_then_closes(self):
        self.assertEqual(self.scan(), "")                 # 没异常不输出
        self.assertEqual(self.summaries(), [])
        (self.c / "inbox" / "coordinator" / "20261216-1000-codex-T-001.md").write_text("# T-001 交付\n\n做完了", encoding="utf-8")
        out = self.scan()
        self.assertIn("inbox/coordinator 有新信", out)
        self.assertIn("T-001 交付", out)
        self.assertEqual(len(self.summaries()), 1)
        self.assertEqual(self.scan(), "")                 # 同一封信不再报
        self.assertEqual(len(self.summaries()), 1)        # 自己写的汇总不当成新信
        self.assertEqual(len(collab.open_alerts(self.state())), 1)
        done = self.c / "inbox" / "coordinator" / "done"
        done.mkdir()
        (self.c / "inbox" / "coordinator" / "20261216-1000-codex-T-001.md").rename(done / "x.md")
        self.scan()
        self.assertEqual(collab.open_alerts(self.state()), [])   # 信处理掉，消息自动关

    # ---- 验收：手动杀掉后台运行 ----

    def test_killed_background_run_reported_once(self):
        r = self.bg("sleeper")
        collab.kill_tree(r["pid"])
        collab.kill_tree(r["child_pid"])
        wait_for(lambda: collab.proc_info(r["child_pid"])[0] is False and collab.proc_info(r["pid"])[0] is False)
        out = self.scan()
        self.assertIn("已中断", out)
        self.assertIn(r["run_id"], out)
        self.assertEqual(len(self.summaries()), 1)
        row = collab.find_run(self.c, r["run_id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["outcome"], "interrupted")    # 补记了终态，看板不再显示运行中
        self.assertIn("巡检补记", row["error_line"])
        self.assertEqual(self.scan(), "")                 # 第二个周期不重复
        self.assertEqual(len(self.summaries()), 1)
        kinds = [a["kind"] for a in self.state()["alerts"].values()]
        self.assertEqual(kinds, ["run-dead"])

    def test_killed_platform_only_one_alert(self):
        """只杀平台进程：监督进程会记账并写 inbox/coordinator，巡检把这封信并进运行那条，只报一条。"""
        r = self.bg("sleeper")
        collab.kill_tree(r["child_pid"])
        wait_for(lambda: collab.find_run(self.c, r["run_id"]).get("status") == "done")
        wait_for(lambda: list((self.c / "inbox" / "coordinator").glob("*.md")))
        out = self.scan()
        self.assertEqual(out.count("- [A-"), 1, out)
        self.assertIn(r["run_id"], out)
        self.assertEqual(self.scan(), "")

    def test_orphan_platform_process_not_touched(self):
        r = self.bg("sleeper")
        kill_one(r["pid"])                                 # 只杀监督进程，平台进程成了孤儿
        wait_for(lambda: collab.proc_info(r["pid"])[0] is False)
        out = self.scan()
        self.assertIn("成了孤儿", out)
        self.assertEqual(collab.find_run(self.c, r["run_id"])["status"], "running")   # 不替它收尾、不杀
        self.assertTrue(collab.proc_info(r["child_pid"])[0])

    # ---- 验收：插话 ----

    def test_steer_loop_acknowledges_next_step(self):
        r = self.bg("loop")
        prompt = Path(collab.find_run(self.c, r["run_id"])["prompt_file"]).read_text(encoding="utf-8")
        self.assertIn("steer check %s" % r["run_id"], prompt)
        rc, out = self.cli("steer", "T-001", "加测换节点重入耗时", "--from", "用户")
        self.assertEqual(rc, 0, out)
        self.assertIn("steer#1", out)
        md = (self.c / "steer" / (r["run_id"] + ".md")).read_text(encoding="utf-8")
        self.assertIn("加测换节点重入耗时", md)
        self.assertIn("来自 用户", md)
        prog = self.c / "progress" / "fake.md"
        wait_for(lambda: "已收到 steer#1" in prog.read_text(encoding="utf-8"), timeout=20)
        self.assertIn("照做（加测换节点重入耗时）", prog.read_text(encoding="utf-8"))
        wait_for(lambda: collab.load_steer(self.c, r["run_id"])["entries"][0].get("ack"))
        self.cfg({"steer_ack_minutes": 0.001})
        time.sleep(0.2)
        self.assertNotIn("插话未确认", self.scan())
        rc, out = self.cli("steer", "check", r["run_id"])
        self.assertEqual(rc, 0, out)

    def test_unacknowledged_steer_alerts(self):
        r = self.bg("sleeper")                            # 不查信箱的 Agent
        self.cfg({"steer_ack_minutes": 0.001})
        rc, out = self.cli("steer", r["run_id"], "先停一下", "--from", "coordinator-cloud")
        self.assertEqual(rc, 0, out)
        rc, out = self.cli("steer", "check", r["run_id"])
        self.assertEqual(rc, collab.STEER_EXIT, out)
        self.assertIn("先停一下", out)
        time.sleep(0.2)
        out = self.scan()
        self.assertIn("插话未确认", out)
        self.assertIn("steer#1", out)
        self.assertEqual(self.scan(), "")
        rc, out = self.cli("steer", "ack", r["run_id"], "1", "--text", "已停")
        self.assertEqual(rc, 0, out)
        self.scan()
        self.assertFalse([a for a in collab.open_alerts(self.state()) if a["kind"] == "steer"])

    def test_steer_progress_text_counts_as_ack(self):
        rid = "T-001-fake-20261216-100000-abcd"
        collab.ledger_append(self.c, {"run_id": rid, "kind": "launch", "task": "T-001", "agent": "fake", "status": "running",
                                      "start": collab.iso(collab.now()), "pid": os.getpid(),
                                      "pid_started": collab.proc_info(os.getpid())[1]})
        self.cli("steer", rid, "第一条")
        self.cli("steer", rid, "第二条")
        rc, out = self.cli("steer", "check", rid)
        self.assertEqual(rc, collab.STEER_EXIT)
        (self.c / "progress" / "fake.md").write_text("# fake\n\n## T-001 测试\n\n- 状态：进行中\n- 已收到 steer#1，处理方式：照做\n",
                                                     encoding="utf-8")
        rc, out = self.cli("steer", "check", rid)
        self.assertEqual(rc, collab.STEER_EXIT)
        self.assertNotIn("第一条", out)
        self.assertIn("第二条", out)
        self.cli("steer", "ack", rid, "all")
        self.assertEqual(self.cli("steer", "check", rid, "--quiet")[0], 0)

    def test_unread_steer_carried_into_next_run(self):
        rc, out = self.cli("launch", "T-001", "fake", "--platform", "fail", "--readonly")
        first = self.launches()[-1]["run_id"]
        rc, out = self.cli("steer", first, "换个节点再测")
        self.assertIn("已经结束", out)
        rc, out = self.cli("launch", "T-001", "fake", "--platform", "finish", "--readonly")
        second = self.launches()[-1]
        prompt = Path(second["prompt_file"]).read_text(encoding="utf-8")
        self.assertIn("没来得及处理的插话", prompt)
        self.assertIn("换个节点再测", prompt)
        old = collab.load_steer(self.c, first)["entries"][0]
        self.assertEqual(old["moved_to"], second["run_id"])
        new = collab.load_steer(self.c, second["run_id"])["entries"][0]
        self.assertEqual(new["n"], 1)
        self.assertFalse(new.get("ack"))

    # ---- 进度、锁、配置 ----

    def test_stale_progress_and_expired_lock(self):
        old = (collab.now() - dt.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M %z")
        (self.c / "progress" / "fake.md").write_text(
            "# fake\n\n## T-001 测试\n\n- 状态：进行中\n- 更新时间：%s\n" % old, encoding="utf-8")
        (self.c / "progress" / "manual-codex.md").write_text(
            "# m\n\n## M-20261216-01 手动\n\n- 状态：进行中\n- 更新时间：%s\n" % old, encoding="utf-8")
        (self.c / "locks" / "test-env.md").write_text(
            "# 锁：test-env\n\n- 状态：持有\n- 持有者：codex\n- 任务：T-001\n- 开始：%s\n- 到期：%s\n" % (old, old), encoding="utf-8")
        out = self.scan()
        self.assertIn("fake 的 T-001 进行中", out)
        self.assertNotIn("manual-codex", out)             # 手动客户端默认不按进度停滞报
        self.assertIn("锁 test-env 已过期", out)
        self.assertEqual(self.scan(), "")
        self.cfg({"tasks": {"T-001": {"stale_minutes": 600}}})
        self.scan()
        self.assertEqual([a["kind"] for a in collab.open_alerts(self.state())], ["lock"])  # 每任务阈值生效，旧消息关掉

    def test_bad_config_reported(self):
        (self.c / "watchdog.json").write_text("{坏", encoding="utf-8")
        self.assertIn("配置错误", self.scan())

    # ---- 通知渠道 ----

    def test_external_command_called_once_and_retried_on_failure(self):
        sink = Path(self.tmp.name) / "sent.txt"
        flag = Path(self.tmp.name) / "fail"
        code = ("import os,sys;"
                "sys.exit(3) if os.path.exists(sys.argv[2]) else open(sys.argv[1],'a',encoding='utf-8')"
                ".write(sys.argv[3]+'|'+os.environ['COLLAB_ALERT_COUNT']+'\\n')")
        self.cfg({"notify": {"command": [sys.executable, "-c", code, str(sink), str(flag), "{text}"]}})
        (self.c / "inbox" / "coordinator" / "a.md").write_text("# 信 A", encoding="utf-8")
        self.scan()
        self.scan()
        lines = sink.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("信 A", lines[0])
        flag.write_text("", encoding="utf-8")
        (self.c / "inbox" / "coordinator" / "b.md").write_text("# 信 B", encoding="utf-8")
        self.scan()
        self.assertFalse(self.state()["last_notify"]["ok"])
        rc, out = self.cli("status")
        self.assertIn("外部通知命令上次失败", out)
        flag.unlink()
        self.scan()                                       # 没有新消息，也补发上次没发出去的
        lines = sink.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("信 B", lines[1])
        self.assertTrue(self.state()["last_notify"]["ok"])

    def test_inbox_summary_not_truncated_in_body(self):
        """3.6.1：汇总 {body} 带信的摘要（首行超长放整段首行；首行是标题放正文第一段，跳过 > 说明行），最多 800 字。"""
        sink = Path(self.tmp.name) / "body.txt"
        code = "import sys;open(sys.argv[1],'w',encoding='utf-8').write(sys.argv[2])"
        self.cfg({"notify": {"command": [sys.executable, "-c", code, str(sink), "{body}"]}})
        long_line = "请同步 TASKS：" + "第十六柜 4×4 S1-2 单次通过，四 Pod 退出 0、零分配，已释放；" * 8 + "尾巴标记"
        (self.c / "inbox" / "coordinator" / "a.md").write_text(long_line + "\n\n- 别的", encoding="utf-8")
        body = "正文第一段：" + "需要你决定是否切到 4×4，" * 20 + "末尾标记"
        (self.c / "inbox" / "coordinator" / "b.md").write_text(
            "# T-017 资源范围更新\n\n> 由某某转来\n\n%s\n\n第二段不要" % body, encoding="utf-8")
        huge = "# 超长\n\n" + "很长" * 1000
        (self.c / "inbox" / "coordinator" / "c.md").write_text(huge, encoding="utf-8")
        self.scan()
        sent = sink.read_text(encoding="utf-8")
        self.assertIn("尾巴标记", sent)                     # 首行超长：整段首行都在（不截在 80 或 300 字）
        self.assertIn("末尾标记", sent)                     # 标题信：正文第一段完整
        self.assertNotIn("由某某转来", sent)
        self.assertNotIn("第二段不要", sent)
        detail = next(l for l in sent.splitlines() if "详情" in l and "很长" in l)
        self.assertLessEqual(detail.count("很长"), collab.SCAN_DETAIL_MAX // 2)   # 有上限
        rc, out = self.cli("watch", "alerts")
        self.assertNotIn("尾巴标记", out)                   # 消息列表仍简短

    def test_inbox_box_configurable(self):
        self.cfg({"notify": {"inbox": ""}})
        (self.c / "inbox" / "coordinator" / "a.md").write_text("# 信", encoding="utf-8")
        self.assertIn("有新信", self.scan())
        self.assertEqual(self.summaries(), [])

    # ---- 自动续跑 ----

    def test_auto_retry_with_cap(self):
        self.cfg({"tasks": {"T-001": {"retry": {"cooldown_minutes": 0, "max": 1}}}})
        rc, out = self.cli("launch", "T-001", "fake", "--platform", "fail", "--readonly")
        first = self.launches()[-1]["run_id"]
        out = self.scan()
        self.assertIn("已自动续跑", out)
        wait_for(lambda: len(self.launches()) == 2 and self.launches()[-1].get("status") == "done")
        second = self.launches()[-1]
        self.assertEqual(second["retry_of"], first)
        out = self.scan()
        self.assertIn("自动续跑已用完 1 次", out)
        time.sleep(0.5)
        self.assertEqual(len(self.launches()), 2)         # 到上限不再续
        self.assertEqual(self.scan(), "")

    def test_no_retry_without_policy_or_when_done(self):
        rc, out = self.cli("launch", "T-001", "fake", "--platform", "fail", "--readonly")
        out = self.scan()
        self.assertIn("运行失败", out)
        self.assertNotIn("已自动续跑", out)
        self.assertEqual(len(self.launches()), 1)
        self.cfg({"tasks": {"*": {"retry": True}}, "retry_cooldown_ignored": 1})
        (self.c / "progress" / "fake.md").write_text("# fake\n\n## T-001 测试\n\n- 状态：待验收\n", encoding="utf-8")
        rows = self.launches()
        collab.ledger_append(self.c, {"run_id": rows[0]["run_id"], "end": collab.iso(collab.now() - dt.timedelta(hours=1))})
        self.scan()
        self.assertEqual(len(self.launches()), 1)         # 进度已是待验收：做完了，不续

    # ---- status / 子命令 ----

    def test_status_shows_last_scan_and_open_alerts(self):
        rc, out = self.cli("status")
        self.assertIn("从没跑过", out)
        (self.c / "inbox" / "coordinator" / "a.md").write_text("# 信", encoding="utf-8")
        self.scan()
        rc, out = self.cli("status")
        self.assertIn("## 定时巡检", out)
        self.assertIn("最近一次", out)
        self.assertIn("A-1", out)
        self.assertIn("未处理消息", out)
        rc, out = self.cli("watch", "alerts")
        self.assertIn("A-1", out)
        rc, out = self.cli("watch", "ack", "A-1", "--note", "看过了")
        self.assertEqual(rc, 0, out)
        rc, out = self.cli("status")
        self.assertIn("没有未处理消息", out)
        self.assertEqual(self.scan(), "")                 # 确认过的不再报

    def test_stale_scan_warned_in_status(self):
        (self.c / "runs" / "watchdog").mkdir(parents=True)
        collab.write_atomic(collab.watchdog_state_path(self.c), json.dumps(
            {"last_run": collab.iso(collab.now() - dt.timedelta(hours=1)), "interval_minutes": 5}))
        rc, out = self.cli("status")
        self.assertIn("计划任务可能停了", out)

    def test_old_watch_subcommands_and_schedule(self):
        rc, out = self.cli("watch", "list")
        self.assertEqual(rc, 0, out)
        self.assertIn("没有看门狗", out)
        rc, out = self.cli("watch", "scan", "--verbose")
        self.assertIn("没有新异常", out)
        rc, out = self.cli("watch", "schedule", "--every", "3")
        self.assertEqual(rc, 0, out)
        self.assertIn("watch --quiet", out)
        if os.name == "nt":
            self.assertIn("schtasks", out)
            self.assertIn("pythonw", out.lower())
        else:
            self.assertIn("*/3 * * * *", out)

    def test_dry_run_changes_nothing(self):
        (self.c / "inbox" / "coordinator" / "a.md").write_text("# 信", encoding="utf-8")
        self.assertIn("有新信", self.scan("--dry-run"))
        self.assertFalse(collab.watchdog_state_path(self.c).exists())
        self.assertEqual(self.summaries(), [])

    # ---- 验收：空跑开销 ----

    def test_idle_scan_is_cheap_and_spawns_nothing(self):
        for i in range(30):   # 账本里有些历史，进度、锁、信也有
            collab.ledger_append(self.c, {"run_id": "T-001-fake-x%d" % i, "kind": "launch", "task": "T-001", "agent": "fake",
                                          "status": "done", "outcome": "ok", "start": collab.iso(collab.now()),
                                          "end": collab.iso(collab.now())})
        (self.c / "progress" / "fake.md").write_text("# fake\n\n## T-001 测试\n\n- 状态：待验收\n", encoding="utf-8")
        self.scan()
        boom = mock.Mock(side_effect=AssertionError("巡检不应起任何子进程"))
        with mock.patch.object(collab.subprocess, "run", boom), mock.patch.object(collab.subprocess, "Popen", boom):
            new, written, body = collab.watch_scan(self.c)
        self.assertEqual(new, [])
        t0 = time.time()
        rc, out = self.cli("watch")
        took = time.time() - t0
        self.assertEqual((rc, out), (0, ""))
        self.assertLess(took, 5)
        self.assertLess(self.state()["last_duration_ms"], 2000)
        try:
            import resource
        except ImportError:
            return
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        self.cli("watch")
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        self.assertLess(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 2.0)
        self.assertLess(after.ru_maxrss, 200 * 1024)     # KB：一个 Python 进程的量级


if __name__ == "__main__":
    unittest.main(verbosity=2)
