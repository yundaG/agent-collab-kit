"""collab.py 3.4.0 自测：客户端手动提问登记（adhoc）（只用标准库）。

运行：python tests/test_collab_adhoc.py
在临时目录里装一套 .collab，用真实的 collab.py 子进程登记、记进展、收尾、转正，并让多个进程同时登记，
确认 TASKS-adhoc.md 和进度文件不冲突、不丢条目。不碰真实项目。
"""
import importlib.util
import json
import os
import re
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

# 并发登记用的小程序：等到约定时刻一起开跑，每个进程连续登记 n 条
BURST = textwrap.dedent('''
    import os, subprocess, sys, time
    script, collab_dir, aid, n, start_at = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])
    env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
    env["PYTHONIOENCODING"] = "utf-8"
    while time.time() < start_at:
        time.sleep(0.005)
    bad = 0
    for i in range(n):
        r = subprocess.run([sys.executable, script, "--collab", collab_dir, "adhoc", "%s 的第 %d 个手动请求" % (aid, i),
                            "--id", aid, "--prompt", "用户原话 %s %d" % (aid, i), "--scope", "docs/%s-%d.md" % (aid, i)],
                           capture_output=True, text=True, encoding="utf-8", env=env)
        bad += r.returncode != 0
        if r.returncode:
            sys.stderr.write(r.stdout + r.stderr)
    sys.exit(1 if bad else 0)
''')


class AdhocTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        self.root.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(self.root)],
                       check=True, capture_output=True)
        self.c = self.root / ".collab"
        self.ok("adhoc", "setup")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *a, env_extra=None, stdin=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")
               and k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")}
        env["PYTHONIOENCODING"] = "utf-8"
        env.update(env_extra or {})
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(self.c)] + list(a),
                           capture_output=True, text=True, encoding="utf-8", env=env, input=stdin)
        return r.returncode, r.stdout + r.stderr

    def ok(self, *a, **kw):
        rc, out = self.cli(*a, **kw)
        self.assertEqual(rc, 0, out)
        return out

    def rows(self):
        return {r["任务 ID"]: r for r in collab.adhoc_rows(self.c)}

    def progress(self, aid):
        return (self.c / "progress" / (aid + ".md")).read_text(encoding="utf-8")

    def section_state(self, aid, tid):
        for t, _, fl in collab.progress_sections(self.progress(aid)):
            if t == tid:
                return fl.get("状态")
        return None

    def test_register_writes_ledger_dispatch_progress_and_results(self):
        tasks_before = (self.c / "TASKS.md").read_text(encoding="utf-8")
        out = self.ok("adhoc", "把 README 的安装步骤改成三步", "--id", "manual-codex", "--scope", "README.md",
                      "--prompt", "README 安装那段太长了 | 帮我改成三步，别动其他段落")
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        self.assertEqual(tid, "M-%s-01" % time.strftime("%Y%m%d"))
        row = self.rows()[tid]
        self.assertEqual((row["负责人"], row["状态"], row["范围与资源"]), ("manual-codex", "进行中", "README.md"))
        # TASKS.md 仍只归协调者，adhoc 不碰
        self.assertEqual((self.c / "TASKS.md").read_text(encoding="utf-8"), tasks_before)
        disp = (self.c / "dispatch" / ("%s-manual-codex.md" % tid)).read_text(encoding="utf-8")
        self.assertIn("你的 Agent ID 是 `manual-codex`", disp)      # 和派活单同一模板
        self.assertIn("本次任务：%s" % tid, disp)
        self.assertIn("## 用户原话", disp)
        self.assertIn("README 安装那段太长了 | 帮我改成三步", disp)  # 原话原样保存（表格里才替换竖线）
        self.assertEqual(self.section_state("manual-codex", tid), "进行中")
        self.assertTrue((self.c / "results" / tid / "manual-codex").is_dir())
        # 看板单列显示
        status = self.ok("status")
        self.assertIn("## 临时任务", status)
        self.assertRegex(status, r"- %s \| 把 README 的安装步骤改成三步 \| manual-codex \| 进行中" % tid)
        self.assertNotIn("不在 TASKS.md", status)
        # 记进展、收尾
        self.ok("adhoc", "note", tid, "改完第一稿", "--set", "踩过的坑=markdown 表格里不能直接写竖线")
        self.assertIn("踩过的坑：markdown 表格里不能直接写竖线", self.progress("manual-codex"))
        self.ok("adhoc", "done", tid, "--summary", "安装步骤改成三步")
        self.assertEqual(self.rows()[tid]["状态"], "已完成")
        self.assertEqual(self.section_state("manual-codex", tid), "已完成")
        prog = self.progress("manual-codex")
        self.assertIn("已完成：安装步骤改成三步", prog)
        self.assertEqual(len(re.findall(r"^- .* %s " % tid, prog, re.M)), 3)   # 登记、进展、完成三行日志
        status = self.ok("status")
        self.assertIn("没有进行中的", status)
        self.assertIn("24 小时内结束", status)

    def test_two_processes_register_at_once_without_losing_entries(self):
        burst = Path(self.tmp.name) / "burst.py"
        burst.write_text(BURST, encoding="utf-8")
        n = 12
        start_at = time.time() + 1.5
        # 两个不同客户端，外加和第一个共用常驻 ID 的第二个窗口（进度文件也被并发写）
        ids = ["manual-codex", "manual-claude", "manual-codex"]
        procs = [subprocess.Popen([sys.executable, str(burst), str(SCRIPT), str(self.c), aid, str(n), str(start_at)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for aid in ids]
        for p in procs:
            _, err = p.communicate(timeout=300)
            self.assertEqual(p.returncode, 0, err.decode("utf-8", "replace"))
        rows = collab.adhoc_rows(self.c)
        tids = [r["任务 ID"] for r in rows]
        self.assertEqual(len(tids), n * len(ids))
        self.assertEqual(len(set(tids)), len(tids), "编号重复")
        day = time.strftime("%Y%m%d")
        self.assertEqual(sorted(tids), ["M-%s-%02d" % (day, i) for i in range(1, n * len(ids) + 1)])
        descs = {r["目标与交付物"] for r in rows}
        for aid in set(ids):
            for i in range(n):
                self.assertIn("%s 的第 %d 个手动请求" % (aid, i), descs)
        for r in rows:
            self.assertTrue((self.c / "dispatch" / ("%s-%s.md" % (r["任务 ID"], r["负责人"]))).exists())
        for aid in set(ids):
            secs = [t for t, _, _ in collab.progress_sections(self.progress(aid))]
            want = sorted(r["任务 ID"] for r in rows if r["负责人"] == aid)
            self.assertEqual(sorted(secs), want)
            self.assertEqual(len(re.findall(r"登记手动提问", self.progress(aid))), len(want))
        self.assertFalse(list(self.c.glob("*.lock")) + list((self.c / "progress").glob("*.lock")), "锁文件没释放")
        self.assertIn("M-%s-%02d" % (day, n * len(ids)), self.ok("status"))

    def test_workspace_lock_blocks_writes_until_readonly_or_user_insists(self):
        ws = collab.workspace_lock_name(str(self.root))
        self.ok("lock", ws, "--agent", "codex", "--task", "T-001", "--note", "launch 自动拿的工作区锁")
        rc, out = self.cli("adhoc", "改 README", "--id", "manual-codex")
        self.assertEqual(rc, collab.ADHOC_LOCKED_EXIT, out)
        self.assertIn("codex 持有", out)
        self.assertEqual(self.rows(), {})
        out = self.ok("adhoc", "看下 README 写了什么", "--id", "manual-codex", "--readonly")
        self.assertIn("只读", self.rows()[re.search(r"(M-\d{8}-\d{2})", out).group(1)]["备注"])
        out = self.ok("adhoc", "改 README", "--id", "manual-codex", "--ignore-lock")
        self.assertIn("用户坚持", self.rows()[re.search(r"(M-\d{8}-\d{2})", out).group(1)]["备注"])

    def test_named_locks_taken_and_released(self):
        out = self.ok("adhoc", "重启测试环境", "--id", "manual-opencode", "--lock", "test-env")
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        fl = collab.fields((self.c / "locks" / "test-env.md").read_text(encoding="utf-8"))
        self.assertEqual((fl["持有者"], fl["任务"]), ("manual-opencode", tid))
        # 同一常驻 ID 的另一个窗口也不能抢这把锁
        rc, out = self.cli("adhoc", "也要重启测试环境", "--id", "manual-opencode", "--lock", "test-env")
        self.assertEqual(rc, collab.ADHOC_LOCKED_EXIT, out)
        # 正式派活想拿这把锁同样被挡
        rc, out = self.cli("lock", "test-env", "--agent", "codex", "--task", "T-001")
        self.assertNotEqual(rc, 0)
        self.ok("adhoc", "done", tid, "--summary", "已重启")
        self.assertFalse((self.c / "locks" / "test-env.md").exists())

    def test_promote_to_formal_task(self):
        out = self.ok("adhoc", "整理登录模块的重试逻辑", "--id", "manual-claude", "--scope", "src/login")
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        out = self.ok("adhoc", "promote", tid, "--owner", "codex")
        tasks = collab.md_table((self.c / "TASKS.md").read_text(encoding="utf-8"))
        self.assertEqual(len(tasks), 1)
        t = tasks[0]
        self.assertEqual((t["任务 ID"], t["负责人"], t["状态"], t["范围与资源"]), ("T-001", "codex", "进行中", "src/login"))
        self.assertIn(tid, t["备注"])
        self.assertEqual(self.rows()[tid]["状态"], "已转正")
        self.assertTrue(self.section_state("manual-claude", tid).startswith("已移交"))
        status = self.ok("status")
        self.assertNotIn("不在 TASKS.md", status)
        self.assertNotIn("应标「已移交」", status)
        rc, out = self.cli("adhoc", "note", tid, "继续")
        self.assertNotEqual(rc, 0)
        self.assertIn("已转正", out)
        # 第二次转正接着编号，手写的 --as 不许重号
        out = self.ok("adhoc", "另一件事", "--id", "manual-claude")
        tid2 = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        rc, out = self.cli("adhoc", "promote", tid2, "--as", "T-001")
        self.assertNotEqual(rc, 0)
        self.ok("adhoc", "promote", tid2)
        self.assertEqual([r["任务 ID"] for r in collab.md_table((self.c / "TASKS.md").read_text(encoding="utf-8"))],
                         ["T-001", "T-002"])

    def test_refuses_inside_launched_run_and_without_id(self):
        rc, out = self.cli("adhoc", "顺手改个错别字", "--id", "manual-codex",
                           env_extra={"COLLAB_RUN_ID": "T-001-codex-x", "COLLAB_TASK": "T-001"})
        self.assertNotEqual(rc, 0)
        self.assertIn("派活会话", out)
        rc, out = self.cli("adhoc", "顺手改个错别字")
        self.assertNotEqual(rc, 0)
        self.assertIn("manual-codex", out)
        out = self.ok("adhoc", "顺手改个错别字", env_extra={"CLAUDECODE": "1"})
        self.assertIn("manual-claude", out)

    def test_prompt_from_file_and_stdin_and_truncation(self):
        f = Path(self.tmp.name) / "ask.txt"
        f.write_text('他说："```别动 secrets/```"\n第二行', encoding="utf-8")
        out = self.ok("adhoc", "按文件里的话做", "--id", "manual-agy", "--prompt-file", str(f))
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        disp = (self.c / "dispatch" / ("%s-manual-agy.md" % tid)).read_text(encoding="utf-8")
        self.assertIn("~~~~ text\n他说：\"```别动 secrets/```\"\n第二行\n~~~~", disp)
        out = self.ok("adhoc", "从标准输入读", "--id", "manual-agy", "--prompt", "-", stdin="标准输入里的原话")
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        self.assertIn("标准输入里的原话", (self.c / "dispatch" / ("%s-manual-agy.md" % tid)).read_text(encoding="utf-8"))
        f.write_text("长" * (collab.ADHOC_PROMPT_MAX + 50), encoding="utf-8")
        out = self.ok("adhoc", "很长的要求", "--id", "manual-agy", "--prompt-file", str(f))
        tid = re.search(r"(M-\d{8}-\d{2})", out).group(1)
        disp = (self.c / "dispatch" / ("%s-manual-agy.md" % tid)).read_text(encoding="utf-8")
        self.assertIn("过长，只存了前", disp)
        self.assertIn("长" * collab.ADHOC_PROMPT_MAX, disp)
        self.assertNotIn("长" * (collab.ADHOC_PROMPT_MAX + 1), disp)

    def test_roster_setup_and_warning(self):
        roster = collab.roster_ids(self.c)
        for aid, _ in collab.ADHOC_RESIDENTS:
            self.assertIn(aid, roster)
        self.assertIn("未改动", self.ok("adhoc", "setup"))
        out = self.ok("adhoc", "试试新客户端", "--id", "manual-cursor")
        self.assertIn("adhoc setup", out)
        self.assertIn("名册里没有", self.ok("status"))
        self.ok("adhoc", "setup", "--extra", "manual-cursor")
        self.assertIn("manual-cursor", collab.roster_ids(self.c))
        self.assertNotIn("名册里没有", self.ok("status"))

    def test_keeps_crlf_of_coordinator_files(self):
        p = self.c / "PROJECT.md"
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n").replace(b"`manual-agy`", b"`manual-x`"))
        self.ok("adhoc", "setup")
        raw = p.read_bytes()
        self.assertIn(b"`manual-agy`", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

    def test_stale_file_lock_is_cleared(self):
        lk = Path(str(self.c / collab.ADHOC_FILE) + ".lock")
        lk.write_text("99999 old", encoding="utf-8")
        old = time.time() - collab.FILE_LOCK_STALE_S - 5
        os.utime(lk, (old, old))
        self.ok("adhoc", "锁残留也能登记", "--id", "manual-codex")
        self.assertFalse(lk.exists())

    def test_init_does_not_copy_adhoc_ledger_and_ids_parse(self):
        self.ok("adhoc", "随便一件事", "--id", "manual-codex")
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.ok("init", str(other))
        self.assertFalse((other / ".collab" / collab.ADHOC_FILE).exists())
        self.assertFalse(list((other / ".collab" / "progress").glob("manual-*")))
        self.assertEqual(collab.TASK_ID_RE.match("M-20261216-07 修 README").group(1), "M-20261216-07")
        self.assertEqual(collab.TASK_ID_RE.match("codex-20261202-1038（旧式）").group(1), "codex-20261202-1038")

    def test_launch_warns_about_manual_work_in_same_dir(self):
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        (self.c / "launchers.json").write_text(json.dumps({"platforms": {"fake": {
            "auto": True, "exe": [sys.executable], "args": [str(fake)], "version_args": []}}}), encoding="utf-8")
        (self.c / "TASKS.md").write_text(textwrap.dedent('''
            | 任务 ID | 标题 | 负责人 | 状态 | 目标与交付物 | 范围与资源 | 对外渠道发送人 | 最近更新 | 备注 |
            | --- | --- | --- | --- | --- | --- | --- | --- | --- |
            | T-001 | 改 README | codex | 进行中 | 改 README | README.md | 无 | 2026-12-16 10:00 +08:00 | 无 |
        '''), encoding="utf-8")
        self.ok("adhoc", "改 README 的安装段", "--id", "manual-claude", "--scope", "README.md")
        out = self.ok("launch", "T-001", "codex", "--platform", "fake", "--dry-run")
        self.assertIn("用户正在客户端里手动做", out)
        out = self.ok("launch", "T-001", "codex", "--platform", "fake", "--dry-run", "--readonly")
        self.assertNotIn("用户正在客户端里手动做", out)
        rc, out = self.cli("prompt", re.search(r"(M-\d{8}-\d{2})", self.ok("adhoc", "list")).group(1), "codex")
        self.assertNotEqual(rc, 0)
        self.assertIn("promote", out)

    # ---- 3.14.0：归档和会话 ----
    def new(self, desc, aid="manual-codex", **kw):
        return re.search(r"(M-\d{8}-\d{2})", self.ok("adhoc", desc, "--id", aid, **kw)).group(1)

    def age(self, tid, days):
        """把一条的「最近更新」改成 days 天前。"""
        rows = collab.adhoc_rows(self.c)
        for r in rows:
            if r["任务 ID"] == tid:
                r["最近更新"] = collab.fmt(collab.now() - collab.dt.timedelta(days=days))
        collab.adhoc_save(self.c, rows)

    def test_archive_moves_old_finished_tasks_and_keeps_the_rest(self):
        old, fresh, live, other = self.new("老的"), self.new("刚做完的"), self.new("还在做的"), self.new("别人的老任务", "manual-claude")
        self.ok("adhoc", "note", old, "老任务的进展", "--set", "踩过的坑=路径里有空格")
        for t in (old, fresh, other):
            self.ok("adhoc", "done", t, "--summary", "%s 的结论" % t)
        self.ok("adhoc", "note", live, "提到 %s 但不是它的日志" % old)
        self.age(old, 5), self.age(other, 5), self.age(live, 9)
        before = {f: f.read_bytes() for f in self.c.rglob("*") if f.is_file()}
        out = self.ok("adhoc", "archive", "--dry-run")
        self.assertIn(old, out)
        self.assertNotIn(fresh, out)
        self.assertEqual(before, {f: f.read_bytes() for f in self.c.rglob("*") if f.is_file()})
        self.assertIn("已归档 2 条临时任务、2 段进度", self.ok("adhoc", "archive"))
        self.assertEqual(set(self.rows()), {fresh, live})
        month = old[2:8]
        gone = (self.c / "archive" / ("progress-manual-codex-%s.md" % month)).read_text(encoding="utf-8")
        for x in ("踩过的坑：路径里有空格", "老任务的进展", "%s 的结论" % old):
            self.assertIn(x, gone)
            self.assertNotIn(x, self.progress("manual-codex"))
        self.assertIn("提到 %s 但不是它的日志" % old, self.progress("manual-codex"))
        self.assertEqual(self.section_state("manual-codex", fresh), "已完成")
        self.assertEqual(self.section_state("manual-codex", live), "进行中")
        self.assertTrue((self.c / "dispatch" / ("%s-manual-codex.md" % old)).exists())
        self.assertTrue((self.c / "results" / old / "manual-codex").is_dir())
        listed = self.ok("adhoc", "list", "--all")
        for t in (old, fresh, live, other):
            self.assertEqual(listed.count("- %s " % t), 1)
        rc, out = self.cli("adhoc", "note", old, "再写一句")
        self.assertNotEqual(rc, 0)
        self.assertIn("归档", out)

    def test_archive_never_reuses_ids_and_can_be_repeated(self):
        a = self.new("一")
        self.ok("adhoc", "done", a)
        self.age(a, 1)
        self.ok("adhoc", "archive", "--days", "0")
        b = self.new("二")
        self.assertEqual(int(b[-2:]), int(a[-2:]) + 1)
        # 模拟归档写完、原表还没改就断了：同一条在两边都有，再跑一次不重复
        row = next(r for r in collab.adhoc_archive_rows(self.c) if r["任务 ID"] == a)
        collab.adhoc_save(self.c, [row] + collab.adhoc_rows(self.c))
        self.ok("adhoc", "archive", "--days", "0")
        self.assertEqual([r["任务 ID"] for r in collab.adhoc_archive_rows(self.c)], [a])
        self.assertEqual(set(self.rows()), {b})
        self.assertIn("已归档 0 条", self.ok("adhoc", "archive"))

    def test_archive_skips_promoted_and_tasks_with_open_subtasks(self):
        a, b = self.new("转正的"), self.new("子任务没收尾的")
        self.ok("adhoc", "promote", a)
        self.ok("adhoc", "done", b)
        self.age(a, 9), self.age(b, 9)
        real = collab.all_subs
        collab.all_subs = lambda c, parent=None: [{"id": b + "-S1", "state": "进行中"}]
        try:
            self.assertEqual(collab.adhoc_archivable(self.c, 3), [])
        finally:
            collab.all_subs = real
        self.assertEqual([r["任务 ID"] for r in collab.adhoc_archivable(self.c, 3)], [b])

    def test_archive_reads_ledger_without_session_column(self):
        a = self.new("旧格式")
        p = self.c / collab.ADHOC_FILE
        lines = [re.sub(r" [^|]*\|$", "", l) if l.startswith("|") else l for l in p.read_text(encoding="utf-8").splitlines()]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertNotIn("会话", self.rows()[a])
        self.ok("adhoc", "done", a)
        self.assertEqual(self.rows()[a]["会话"], "")

    def test_session_mark_tells_windows_apart(self):
        one, two = {"CLAUDE_CODE_SESSION_ID": "aaaaaaaa-1111"}, {"CLAUDE_CODE_SESSION_ID": "bbbbbbbb-2222"}
        t = self.new("甲窗口的事", "manual-claude", env_extra=one)
        self.assertEqual(self.rows()[t]["会话"], "aaaaaaaa")
        self.assertIn("会话 aaaaaaaa（本窗口）", self.ok("adhoc", "list", env_extra=one))
        out = self.ok("adhoc", "乙窗口的事", "--id", "manual-claude", env_extra=two)
        self.assertIn("会话 aaaaaaaa，范围", out)
        self.ok("adhoc", "note", t, "换到乙窗口接着做", env_extra=two)
        self.assertEqual(self.rows()[t]["会话"], "bbbbbbbb")
        self.ok("adhoc", "note", t, "没有会话 ID 的客户端来记一句")
        self.assertEqual(self.rows()[t]["会话"], "bbbbbbbb")

    def test_note_extends_lock_but_never_shortens_it(self):
        def left():
            fl = collab.fields((self.c / "locks" / "gpu.md").read_text(encoding="utf-8"))
            return (collab.parse_time(fl["到期"]) - collab.now()).total_seconds() / 3600
        t = re.search(r"(M-\d{8}-\d{2})", self.ok("adhoc", "长时间占机器", "--id", "manual-claude", "--lock", "gpu", "--hours", "0.5")).group(1)
        self.ok("adhoc", "note", t, "开始了")
        self.assertAlmostEqual(left(), 2, delta=0.1)
        self.ok("lock", "gpu", "--agent", "manual-claude", "--task", t, "--hours", "12")
        self.ok("adhoc", "note", t, "还在跑")
        self.assertAlmostEqual(left(), 12, delta=0.1)
        self.ok("adhoc", "note", t, "快完了", "--hours", "1")
        self.assertAlmostEqual(left(), 1, delta=0.1)

    def test_status_folds_finished_and_reminds_to_archive(self):
        done = [self.new("第 %d 件" % i) for i in range(3)]
        live = self.new("还在做的")
        for t in done:
            self.ok("adhoc", "done", t)
        board = self.ok("status").split("## 各 Agent 进度")[1]
        self.assertIn("manual-codex | 另有 3 条临时任务已结束", board)
        self.assertIn(live, board)
        self.assertNotIn("manual-codex | %s" % done[0], board)
        self.assertNotIn("adhoc archive", board)
        for t in done:
            self.age(t, 8)
        old, collab.ADHOC_ARCHIVE_HINT = collab.ADHOC_ARCHIVE_HINT, 3
        try:
            buf = collab.io.StringIO()
            with collab.redirect_stdout(buf):
                collab.cmd_status(self.c, None)
        finally:
            collab.ADHOC_ARCHIVE_HINT = old
        self.assertIn("有 3 条临时任务结束超过 3 天", buf.getvalue())

    def test_init_does_not_copy_archive(self):
        (self.c / "archive").mkdir()
        (self.c / "archive" / "TASKS-adhoc-202601.md").write_text("x", encoding="utf-8")
        other = Path(self.tmp.name) / "third"
        other.mkdir()
        self.ok("init", str(other))
        self.assertFalse((other / ".collab" / "archive").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
