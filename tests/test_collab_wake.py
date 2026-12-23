"""collab.py 唤醒协调者（wake_coordinator / wake / notify），3.6.0 自测：只用标准库。

运行：python tests/test_collab_wake.py
在临时目录里装一套 .collab，用假协调者（本机 Python）当平台，跑真实的 watch / wake / notify，不碰真实项目。
覆盖：有新事件才唤醒（没有就不调模型）；冷却、每日上限、不重叠；唤醒的运行不写信（不会自己唤醒自己）；
失败时通知用户、没处理的下次再交；给用户的信不唤醒；自定义命令；协调者自己的定时任务用 wake prompt --if-pending；
通知渠道可选（不配只写文件，配一个或多个命令，失败的渠道单独补发）。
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

# 假协调者：把收到的指令存下来，按模式处理收件箱、发汇报
COORD = textwrap.dedent('''
    import os, shutil, subprocess, sys, time
    mode, collab, script, prompt = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    if prompt.startswith("@"):
        prompt = open(prompt[1:], encoding="utf-8").read()
    n = len([f for f in os.listdir(collab) if f.startswith("prompt-")]) + 1
    open(os.path.join(collab, "prompt-%d.txt" % n), "w", encoding="utf-8").write(
        prompt + "\\n--env--\\n" + os.environ.get("COLLAB_WAKE", "") + "|" + os.environ.get("COLLAB_RUN_ID", ""))

    def cli(*a):
        return subprocess.run([sys.executable, script, "--collab", collab] + list(a), capture_output=True, text=True,
                              encoding="utf-8")

    if mode == "fail":
        print("ERROR: something broke")
        sys.exit(1)
    if mode == "sleep":
        time.sleep(30)
    if mode == "recurse":
        cli("watch")       # 被唤醒的协调者自己跑巡检，不能再唤醒一个
    box = os.path.join(collab, "inbox", "coordinator")
    os.makedirs(os.path.join(box, "done"), exist_ok=True)
    for f in os.listdir(box):
        if f.endswith(".md") and f.lower() != "readme.md":
            shutil.move(os.path.join(box, f), os.path.join(box, "done", f))
    r = cli("notify", "--kind", "report", "处理了 %d 号唤醒" % n)
    print(r.stdout + r.stderr)
''')

MODES = ("ok", "fail", "sleep", "recurse")


def wait_for(cond, timeout=60, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("等了 %s 秒条件仍不成立" % timeout)


class WakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                       check=True, capture_output=True)
        self.c = root / ".collab"
        self.coord = Path(self.tmp.name) / "coord.py"
        self.coord.write_text(COORD, encoding="utf-8")
        plats = {m: {"auto": True, "exe": [sys.executable], "args": [str(self.coord), m, "{collab}", str(SCRIPT), "{prompt}"],
                     "version_args": [], "timeout_seconds": 120} for m in MODES}
        (self.c / "launchers.json").write_text(json.dumps({"platforms": plats}), encoding="utf-8")
        self.sink = Path(self.tmp.name) / "sent.txt"

    def tearDown(self):
        # 巡检刚拉起的唤醒可能还没登记进账本；Windows 上它开着的日志会让删目录失败，所以重试几轮、每轮再杀一遍
        for attempt in range(50):
            for r in collab.ledger_runs(self.c):
                if r.get("status") == "running" and r.get("pid"):
                    collab.kill_tree(r["pid"])
            time.sleep(0.2)
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                if attempt == 49:
                    raise

    # ---- 工具 ----

    def cli(self, *a, timeout=120):
        e = dict(os.environ, PYTHONIOENCODING="utf-8")
        for k in ("COLLAB_RUN_ID", "COLLAB_WAKE", "COLLAB_AGENT"):
            e.pop(k, None)
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=e, timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def scan(self):
        rc, out = self.cli("watch")
        self.assertEqual(rc, 0, out)
        return out

    def sink_cmd(self, tag="", fail_flag=None):
        code = ("import os,sys;"
                "sys.exit(3) if sys.argv[2] and os.path.exists(sys.argv[2]) else "
                "open(sys.argv[1],'a',encoding='utf-8').write(sys.argv[3]+'|'+sys.argv[4].replace(chr(10),' ')+'\\n')")
        return [sys.executable, "-c", code, str(self.sink), str(fail_flag or ""), tag, "{text}"]

    def cfg(self, wake=None, notify=None):
        obj = {"notify": notify if notify is not None else {"command": self.sink_cmd("ch")}}
        if wake is not None:
            obj["wake_coordinator"] = dict({"enabled": True, "platform": "ok", "agent": "coord"}, **wake)
        (self.c / "watchdog.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def letter(self, name, box="coordinator"):
        (self.c / "inbox" / box / name).write_text("# %s\n\n内容" % name, encoding="utf-8")

    def wakes(self):
        return [r for r in collab.ledger_runs(self.c) if r.get("kind") == "wake"]

    def wait_wakes_done(self, n):
        return wait_for(lambda: len(self.wakes()) == n and all(r.get("status") == "done" for r in self.wakes())
                        and self.wakes())

    def state(self):
        return collab.load_watchdog_state(self.c)

    def sent(self):
        return self.sink.read_text(encoding="utf-8").splitlines() if self.sink.exists() else []

    def age_last_wake(self, minutes):
        st = self.state()
        st["wake"]["last_start"] = collab.iso(collab.now() - dt.timedelta(minutes=minutes))
        collab.write_atomic(collab.watchdog_state_path(self.c), json.dumps(st, ensure_ascii=False))

    # ---- 唤醒 ----

    def test_no_wake_without_config_or_events(self):
        self.cfg()
        self.letter("a.md")
        self.scan()
        self.assertEqual(self.wakes(), [])                      # 没配 wake_coordinator：照 3.5.0，只通知
        self.cfg(wake={})
        self.scan()                                             # 没有新事件：不唤醒（纯脚本）
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])

    def test_new_letter_wakes_coordinator_which_handles_and_reports(self):
        self.cfg(wake={})
        self.letter("20261216-1000-codex-T-001.md")
        self.scan()
        r = self.wait_wakes_done(1)[0]
        self.assertEqual(r["outcome"], "ok", collab.read(r["log"]))
        self.assertEqual(r["task"], collab.WAKE_TASK)
        self.assertEqual(r["agent"], "coord")
        self.assertFalse(r.get("lock"))                         # 不拿工作区锁
        prompt = (self.c / "prompt-1.txt").read_text(encoding="utf-8")
        self.assertIn("20261216-1000-codex-T-001.md", prompt)
        self.assertIn("[A-1]", prompt)
        self.assertIn("collab.py ask ", prompt)             # 3.9.0：要用户拍板的统一用 ask（背景、选项、推荐项）
        self.assertIn("1|" + r["run_id"], prompt)               # COLLAB_WAKE=1、运行 ID 在环境变量里
        self.assertTrue(any("处理了 1 号唤醒" in x for x in self.sent()))   # 汇报走通知渠道
        # 唤醒的运行不写结束通知；收到的信已移走
        self.assertEqual([f.name for f in (self.c / "inbox" / "coordinator").glob("*.md") if f.name != "README.md"], [])
        self.scan()
        st = self.state()
        self.assertEqual(st["wake"]["last_result"]["outcome"], "ok")
        self.assertEqual(collab.open_alerts(st), [])
        self.assertEqual(st["wake"].get("pending"), [])
        self.assertEqual(len(self.wakes()), 1)                  # 不会自己唤醒自己
        n_notify = [f.name for f in (self.c / "inbox" / "user").glob("*-notify-*.md")]
        self.assertEqual(len(n_notify), 1)                      # 汇报也存档在 inbox/user/，巡检不当新信
        rc, out = self.cli("status")
        self.assertIn("唤醒协调者：平台 ok", out)
        rc, out = self.cli("runs", "--task", collab.WAKE_TASK)
        self.assertIn("唤醒协调者", out)

    def test_no_overlap_and_cooldown(self):
        self.cfg(wake={"platform": "sleep", "cooldown_minutes": 60})
        self.letter("a.md")
        self.scan()
        wait_for(lambda: self.wakes())
        self.letter("b.md")
        self.scan()
        self.assertEqual(len(self.wakes()), 1)                  # 正在跑：不重叠
        self.assertEqual(len(self.state()["wake"]["pending"]), 1)
        rc, out = self.cli("wake", "now")
        self.assertNotEqual(rc, 0)
        self.assertIn("还在跑", out)
        collab.kill_tree(self.wakes()[0]["pid"])
        wait_for(lambda: collab.proc_info(self.wakes()[0]["pid"])[0] is False)
        out = self.scan()
        self.assertIn("唤醒协调者失败", out)                     # 进程死了：补记，通知用户
        self.assertEqual(self.wakes()[0]["outcome"], "interrupted")
        self.assertEqual(len(self.wakes()), 1)                  # 冷却中
        self.assertEqual(len(self.state()["wake"]["pending"]), 2)   # 没处理的 a 也排回去
        self.cfg(wake={"platform": "ok", "cooldown_minutes": 60})
        self.age_last_wake(61)
        self.scan()
        r = self.wait_wakes_done(2)[-1]
        self.assertEqual(r["outcome"], "ok")
        prompt = (self.c / "prompt-2.txt").read_text(encoding="utf-8")
        self.assertIn("a.md", prompt)
        self.assertIn("b.md", prompt)
        self.assertNotIn("唤醒协调者失败", prompt.split("## 怎么做")[0].split("## 这次要处理的")[1].split("\n- [")[1])

    def test_daily_cap(self):
        self.cfg(wake={"daily_max": 1, "cooldown_minutes": 0})
        self.letter("a.md")
        self.scan()
        self.wait_wakes_done(1)
        self.scan()
        self.letter("b.md")
        self.scan()
        out = self.scan()
        self.assertEqual(len(self.wakes()), 1)
        self.assertIn("唤醒次数用完", out)
        self.assertEqual(self.scan(), "")                       # 一天只报一次
        rc, out = self.cli("wake", "now", "--force")
        self.assertEqual(rc, 0, out)
        self.wait_wakes_done(2)

    def test_failed_wake_reported_not_looping(self):
        self.cfg(wake={"platform": "fail", "cooldown_minutes": 0})
        self.letter("a.md")
        self.scan()
        r = self.wait_wakes_done(1)[0]
        self.assertEqual(r["outcome"], "failed")
        out = self.scan()
        self.assertIn("唤醒协调者失败", out)
        self.assertEqual([f for f in (self.c / "inbox" / "coordinator").glob("*collab-WAKE*")], [])   # 没给协调者写信
        self.wait_wakes_done(2)                                 # a 没处理成：冷却 0，再交一次
        self.scan()
        kinds = [a["kind"] for a in self.state()["alerts"].values()]
        self.assertEqual(kinds.count("wake-failed"), 2)
        prompt = (self.c / "prompt-2.txt").read_text(encoding="utf-8")
        self.assertIn("a.md", prompt)

    def test_user_letters_and_info_dont_wake(self):
        self.cfg(wake={})
        self.letter("for-user.md", box="user")
        out = self.scan()
        self.assertIn("inbox/user 有新信", out)
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])
        self.cfg(wake={"inbox_boxes": ["coordinator", "user"], "kinds": ["stale"]})
        self.letter("again.md", box="user")
        self.scan()
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])                      # kinds 收窄后 inbox 不唤醒

    def test_recursive_scan_inside_wake_does_not_wake_again(self):
        self.cfg(wake={"platform": "recurse", "cooldown_minutes": 0})
        self.letter("a.md")
        self.scan()
        self.wait_wakes_done(1)
        time.sleep(0.5)
        self.assertEqual(len(self.wakes()), 1)

    def test_custom_command_with_prompt_file(self):
        self.cfg(wake={"platform": None, "command": [sys.executable, str(self.coord), "ok", "{collab}", str(SCRIPT),
                                                     "@{prompt_file}"]})
        self.letter("a.md")
        self.scan()
        r = self.wait_wakes_done(1)[0]
        self.assertEqual(r["outcome"], "ok", collab.read(r["log"]))
        self.assertEqual(r["platform"], "command")
        prompt = (self.c / "prompt-1.txt").read_text(encoding="utf-8")
        self.assertIn("a.md", prompt)
        self.assertIn(r["run_id"], prompt)

    # ---- 3.13.0：跟着现任协调者走 ----

    def seat(self, who, *a):
        rc, out = self.cli("coord", "take", "--id", who, "--prompt", "你来协调", *a)
        self.assertEqual(rc, 0, out)
        (self.c / "runs" / "coord" / "seen.json").unlink()      # 当作窗口早就停下了
        return out

    def follow(self, **k):
        """两个假平台冒充 codex 和 claude，唤醒配成 auto。"""
        cfg = json.loads((self.c / "launchers.json").read_text(encoding="utf-8"))
        acc = {"aliases": {"work": "w"}, "modes": {"w": {"args": []}}}
        for n in ("codex", "claude"):
            cfg["platforms"][n] = dict(cfg["platforms"]["ok"], family=n, access=acc, args=cfg["platforms"]["ok"]["args"] + [{"access": True}])
        (self.c / "launchers.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.cfg(wake=dict({"platform": "auto", "cooldown_minutes": 0}, **k))

    def test_follows_seat(self):
        self.follow()
        self.seat("manual-codex")
        self.letter("a.md")
        self.scan()
        r = self.wait_wakes_done(1)[0]
        self.assertEqual((r["platform"], r["agent"], r["access"]), ("codex", "manual-codex", "w"))
        prompt = (self.c / "prompt-1.txt").read_text(encoding="utf-8")
        self.assertIn("--as manual-codex", prompt)
        self.assertIn("最多 20 封", prompt)
        self.assertIn("平台 claude 拉起", self.seat("manual-claude"))
        self.letter("b.md")
        self.scan()
        r = self.wait_wakes_done(2)[1]
        self.assertEqual((r["platform"], r["agent"]), ("claude", "manual-claude"))
        rc, out = self.cli("wake")
        self.assertIn("跟着现任协调者 manual-claude", out)

    def test_cloud_seat_needs_fallback(self):
        self.follow()
        self.seat("claude-cloud-1")
        self.letter("a.md")
        self.scan()
        self.assertIn("在本机拉不起来", self.scan())
        self.assertEqual(self.scan(), "")                       # 同一个原因只报一次
        self.assertEqual(self.wakes(), [])
        self.follow(fallback_platform="claude")
        self.scan()
        r = self.wait_wakes_done(1)[0]
        self.assertEqual((r["platform"], r["agent"]), ("claude", "claude-cloud-1"))

    def test_quiet_window_and_quota(self):
        self.follow()
        self.seat("manual-codex")
        self.cli("task", "new", "x", "--as", "manual-codex")
        self.letter("a.md")
        self.scan()
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])                      # 协调者的窗口刚动过总表
        self.assertIn("先不唤醒", self.cli("wake")[1])
        (self.c / "runs" / "coord" / "seen.json").unlink()
        until = collab.iso(collab.now() + dt.timedelta(hours=1))
        collab.ledger_append(self.c, {"run_id": "q", "kind": "launch", "platform": "codex", "status": "done", "outcome": "quota", "start": until, "reset_at": until})
        self.scan()
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])                      # 额度没恢复，不去撞
        self.follow(fallback_platform="claude")
        self.scan()
        self.assertEqual(self.wait_wakes_done(1)[0]["platform"], "claude")

    def test_woken_session_loses_power_when_replaced(self):
        self.follow()
        self.seat("manual-codex")
        self.cli("task", "new", "x", "--as", "manual-codex")
        self.seat("manual-claude")
        e = dict(os.environ, PYTHONIOENCODING="utf-8", COLLAB_WAKE="1", COLLAB_AGENT="manual-codex", COLLAB_RUN_ID="w")
        for a in (["task", "set", "T-001", "--as", "manual-codex", "--state", "暂停"], ["launch", "T-001", "z", "--platform", "ok"]):
            r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + a, capture_output=True, text=True, encoding="utf-8", env=e)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("现在的协调者是 manual-claude", r.stderr)

    def test_switch_on_off(self):
        self.follow()
        self.cfg()
        self.seat("manual-codex")
        rc, out = self.cli("wake", "on")
        self.assertIn("只有用户能打开", out)
        rc, out = self.cli("wake", "on", "--prompt", "打开唤醒", "--daily-max", "3")
        self.assertEqual(rc, 0, out)
        self.assertIn("平台 codex", out)
        self.assertIn("从没跑过", out)
        w = json.loads((self.c / "watchdog.json").read_text(encoding="utf-8"))
        self.assertEqual((w["wake_coordinator"]["platform"], w["wake_coordinator"]["daily_max"]), ("auto", 3))
        self.assertTrue(w["notify"]["command"])                 # 其余配置不动
        self.assertEqual(self.cli("wake", "off")[0], 0)
        self.letter("a.md")
        self.scan()
        time.sleep(0.5)
        self.assertEqual(self.wakes(), [])
        self.seat("coordinator")
        rc, out = self.cli("wake", "on", "--prompt", "打开唤醒")
        self.assertNotEqual(rc, 0)
        self.assertIn("没打开", out)
        self.assertFalse(json.loads((self.c / "watchdog.json").read_text(encoding="utf-8"))["wake_coordinator"]["enabled"])

    def test_bad_wake_config_reported(self):
        self.cfg(wake={"platform": None})
        out = self.scan()
        self.assertIn("唤醒配置错误", out)

    def test_unknown_platform_reported_once(self):
        self.cfg(wake={"platform": "nope"})
        self.letter("a.md")
        self.scan()
        out = self.scan()
        self.assertIn("唤醒协调者没拉起来", out)
        self.assertEqual(self.scan(), "")
        self.assertEqual(self.wakes(), [])

    def test_wake_now_dry_run_and_status(self):
        self.cfg(wake={})
        rc, out = self.cli("wake", "now")
        self.assertIn("没有未处理消息", out)
        self.letter("a.md")
        self.cli("watch", "--no-wake")
        self.assertEqual(self.wakes(), [])
        rc, out = self.cli("wake", "now", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("a.md", out)
        self.assertEqual(self.wakes(), [])
        rc, out = self.cli("wake")
        self.assertIn("唤醒协调者：平台 ok", out)

    # ---- 协调者自己的定时任务 ----

    def test_wake_prompt_if_pending(self):
        self.cfg(wake={"enabled": False, "agent": "cloud-claude", "reply_instructions": "看飞书",
                       "extra_instructions": "能直接验收的就验收"})
        rc, out = self.cli("wake", "prompt", "--if-pending")
        self.assertEqual(rc, collab.WAKE_EXIT_NOTHING, out)
        self.letter("a.md")
        self.scan()
        self.assertEqual(self.wakes(), [])                      # enabled=false 不拉起
        rc, out = self.cli("wake", "prompt", "--if-pending")
        self.assertEqual(rc, 0, out)
        self.assertIn("cloud-claude", out)
        self.assertIn("a.md", out)
        self.assertIn("看飞书", out)
        self.assertIn("能直接验收的就验收", out)

    # ---- 通知渠道 ----

    def test_notify_without_channel_writes_plain_letter(self):
        self.cfg(notify={})
        rc, out = self.cli("notify", "--kind", "question", "--title", "要不要合并", "选 A 还是 B")
        self.assertEqual(rc, 0, out)
        self.assertIn("没配通知渠道", out)
        files = [f.name for f in (self.c / "inbox" / "user").glob("*.md") if f.name != "README.md"]
        self.assertEqual(len(files), 1)
        self.assertNotIn("-notify-", files[0])                  # 没推送出去：按普通信写，巡检会报
        self.assertIn("inbox/user 有新信", self.scan())

    def test_notify_multiple_channels_retry_only_failed(self):
        flag = Path(self.tmp.name) / "fail-b"
        flag.write_text("", encoding="utf-8")
        self.cfg(notify={"channels": [{"name": "A", "command": self.sink_cmd("A")},
                                      {"name": "B", "command": self.sink_cmd("B", flag)},
                                      {"name": "C", "command": self.sink_cmd("C"), "enabled": False}]})
        rc, out = self.cli("notify", "--kind", "report", "办完了")
        self.assertEqual(rc, 1, out)
        self.assertEqual([x.split("|")[0] for x in self.sent()], ["A"])
        self.assertEqual(list(self.state()["pending_push"]), ["B"])
        self.assertEqual(self.scan(), "")                       # 推送过的存档不当新信
        self.assertEqual([x.split("|")[0] for x in self.sent()], ["A"])   # B 还在失败
        flag.unlink()
        self.scan()
        sent = self.sent()
        self.assertEqual([x.split("|")[0] for x in sent], ["A", "B"])     # 只给 B 补发
        self.assertIn("办完了", sent[1])
        self.assertEqual(self.state().get("pending_push"), {})

    def test_legacy_pending_command_migrates(self):
        self.cfg()
        st = {"pending_command": ["上次没发出去的"], "alerts": {}}
        collab.watchdog_dir(self.c).mkdir(parents=True, exist_ok=True)
        collab.write_atomic(collab.watchdog_state_path(self.c), json.dumps(st, ensure_ascii=False))
        self.scan()
        self.assertTrue(any("上次没发出去的" in x for x in self.sent()))
        self.assertNotIn("pending_command", self.state())


if __name__ == "__main__":
    unittest.main()
