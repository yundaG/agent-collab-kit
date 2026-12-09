#!/usr/bin/env python3
"""collab.py: .collab 多 Agent 工作台的小工具（只用 Python 标准库，3.8+）。

用法（在项目根目录执行，或任意目录用 --collab 指定 .collab 路径）：
  python .collab/scripts/collab.py status                 看板：任务、验收、运行、进度、停滞、收件箱、锁
  python .collab/scripts/collab.py prompt T-001 codex     生成可粘贴的开工指令到 dispatch/
  python .collab/scripts/collab.py launch T-001 codex --platform codex [--model X] [--effort low]
         [--write | --readonly] [--background] [--verify] [--worktree] [--wait-lock 30] [--dry-run]
                                                          按 launchers.json 拉起非交互会话，记入运行账本
  python .collab/scripts/collab.py runs [--task T-001] [--since 24h] [--last 20]   看运行账本
         [--session <会话ID>|auto] [--speed fast] [--idle-timeout 1800] [--failover]
  python .collab/scripts/collab.py retry <运行ID> [--session <会话ID>] [--force]    超时/网络中断后续跑
                                                          （额度用完到重置前、已续跑过、同任务正在跑、人工中止过时拒绝）
  python .collab/scripts/collab.py abort <运行ID> [--reason 方向不对]   人工中止：杀进程树、释放锁、记账、通知，挡住自动续跑
  python .collab/scripts/collab.py version [--check D:/ds]  打印版本和哈希，核对其他副本是否一致
  python .collab/scripts/collab.py verify T-001 [--run <运行ID>]                    跑验收合约 checks/T-001.json
  python .collab/scripts/collab.py lock test-env --agent codex --task T-001 --hours 2 --note "跑基线"
  python .collab/scripts/collab.py unlock test-env --agent codex
  python .collab/scripts/collab.py init D:/other-project  把一套干净的 .collab 装到别的项目
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

STALE_HOURS = 4
ACTIVE_STATES = ("进行中", "阻塞")
LOCK_MARGIN_MIN = 15          # 工作区锁的有效期 = 超时 + 这么多分钟
DEFAULT_TIMEOUT = 3600
KIT_VERSION = "3.1.2"       # 改 collab.py 行为时加版本号；version --check 用它和哈希核对各副本
# Windows：后台监督进程是 DETACHED_PROCESS（没有控制台），它再拉起的控制台程序（agy、codex、git 等）
# 会各自弹出新的控制台窗口。所有子进程都加 CREATE_NO_WINDOW 静默运行（3.1.1）。
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}
ABORT_EXIT = 130              # 人工中止时 launch / retry 的退出码
QUOTA_BLOCK_HOURS = 5         # 额度用完但没给重置时间的账号，这么久内不自动选它
OUT_TAIL = 2000               # 证据里保留的输出尾部字符数

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


# ---------- 时间 ----------

def now():
    return dt.datetime.now().astimezone()


def fmt(t):
    s = t.strftime("%Y-%m-%d %H:%M %z")
    return s[:-2] + ":" + s[-2:]


def iso(t):
    return t.isoformat(timespec="seconds")


def from_iso(s):
    try:
        return dt.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})(?::\d{2})?\s*(?:([+-])(\d{2}):?(\d{2}))?")


def parse_time(s):
    m = TIME_RE.search(s or "")
    if not m:
        return None
    d, hm, sign, oh, om = m.groups()
    t = dt.datetime.strptime(d + " " + hm, "%Y-%m-%d %H:%M")
    if sign:
        off = dt.timedelta(hours=int(oh), minutes=int(om))
        tz = dt.timezone(off if sign == "+" else -off)
    else:
        tz = now().tzinfo
    return t.replace(tzinfo=tz)


def age_text(t):
    if not t:
        return "未知"
    h = (now() - t).total_seconds() / 3600
    return "%.1f 小时前" % h if h >= 1 else "%d 分钟前" % max(0, int(h * 60))


def parse_since(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mhd])", (s or "").strip())
    if not m:
        sys.exit("--since 写成 30m、24h、7d 这样")
    n, u = float(m.group(1)), m.group(2)
    return now() - dt.timedelta(minutes=n) if u == "m" else now() - dt.timedelta(hours=n if u == "h" else n * 24)


# ---------- 读文件 ----------

def read(p):
    try:
        return Path(p).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def md_table(text):
    """返回文本里第一张 Markdown 表格的行，每行是 {表头: 值}。"""
    rows, header = [], None
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            if header is not None and rows:
                break
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            header = cells
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(dict(zip(header, cells + [""] * (len(header) - len(cells)))))
    return rows


def first_state(text):
    return re.split(r"[，,。；;\s(（]", (text or "").strip(), maxsplit=1)[0]


FIELD_RE = re.compile(r"^\s*[-*]\s*\**\s*(状态|更新时间|持有者|任务|到期|开始|要做什么|运行ID)\s*\**\s*[：:]?\s*(.*)$")


def fields(block):
    out = {}
    for line in block.splitlines():
        m = FIELD_RE.match(line)
        if m and m.group(1) not in out:
            out[m.group(1)] = m.group(2).strip()
    return out


# 任务 ID：正式编号 T-<数字>，或临时编号 <AgentID>-YYYYMMDD-HHMM[SS]；遇到括号、空格、标点即截断
TASK_ID_RE = re.compile(r"(T-[0-9]+|[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*?-[0-9]{8}-[0-9]{4}(?:[0-9]{2})?)(?![A-Za-z0-9])")


def progress_sections(text):
    parts = re.split(r"^## +", text, flags=re.M)[1:]
    for part in parts:
        title, _, body = part.partition("\n")
        title = title.strip()
        if title.startswith("日志") or title.startswith("<"):
            continue
        m = TASK_ID_RE.match(title)
        task_id = m.group(1) if m else (title.split()[0] if title else "")
        yield task_id, title, fields(body)


def find_collab(arg):
    if arg:
        return Path(arg).resolve()
    here = Path(__file__).resolve().parent.parent
    if (here / "AGENTS.md").exists():
        return here
    for d in [Path.cwd()] + list(Path.cwd().parents):
        if (d / ".collab" / "AGENTS.md").exists():
            return d / ".collab"
    sys.exit("找不到 .collab 目录，请用 --collab 指定")


def write_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def tail(s, n=OUT_TAIL):
    s = s or ""
    return s if len(s) <= n else "…" + s[-n:]


# ---------- 运行账本：.collab/runs/YYYY-MM-DD.jsonl ----------
# 一次运行先写一行 status=running，结束再写一行同 run_id 的终态；读的时候按 run_id 合并，后写的字段覆盖先写的。
# 写失败只告警，不影响任务本身。

def runs_dir(c):
    return c / "runs"


def new_run_id(task, agent):
    return "%s-%s-%s-%s" % (task, agent, now().strftime("%Y%m%d-%H%M%S"), os.urandom(2).hex())


def ledger_append(c, row):
    row = dict(row)
    row.setdefault("ts", iso(now()))
    try:
        d = runs_dir(c)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / (now().strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print("警告：运行账本写入失败（不影响任务）：%s" % e, file=sys.stderr)


def ledger_runs(c, since=None):
    """返回按 run_id 合并后的运行记录列表（按开始时间排序）。"""
    merged = {}
    for f in sorted(runs_dir(c).glob("*.jsonl")) if runs_dir(c).exists() else []:
        for line in read(f).splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            rid = row.get("run_id")
            if not rid:
                continue
            merged.setdefault(rid, {}).update(row)
    out = list(merged.values())
    if since:
        out = [r for r in out if (from_iso(r.get("start") or r.get("ts")) or now()) >= since]
    out.sort(key=lambda r: r.get("start") or r.get("ts") or "")
    return out


def find_run(c, run_id):
    for r in ledger_runs(c):
        if r.get("run_id") == run_id:
            return r
    sys.exit("运行账本里没有 %s（用 runs 子命令查看）" % run_id)


OUTCOME_TEXT = {"running": "运行中", "ok": "正常结束", "failed": "非零退出", "timeout": "超时（未完成，待检查）",
                "launch_failed": "没拉起来", "interrupted": "被中断", "quota": "额度/限流用完（已停止，不自动重试）",
                "stalled": "疑似卡死（长时间无输出，已停止，待检查）", "aborted": "已人工中止（不自动续跑）"}
QUOTA_EXIT = 75               # 额度/限流用完时 launch / retry 的退出码（EX_TEMPFAIL），方便调用方区分


# ---------- 错误分类：没正常结束时看日志尾部，分出额度/限流、登录、网络 ----------
# 只看尾部，避免把 Agent 正文里讨论「限流」的文字当成错误；结果连同命中的那一行写进账本，协调者可复核。

ERROR_TAIL_LINES = 60
ERROR_CLASSES = (  # 按顺序匹配，先中先得
    ("quota", r"usage[_ ]limit|usage_not_included|insufficient_quota|quota[_ ]exceeded|exceeded (your|the) quota"
              r"|credit_balance_exhausted|out of credits|spend cap|rate[_ -]?limit|too many requests"
              r"|(status|http|code)[\s:=_\"]*429\b|at capacity|resource[_ ]exhausted|额度(已)?用(完|尽)|超出额度|限流"),
    ("auth", r"(status|http|code)[\s:=_\"]*401\b|unauthori[sz]ed|not logged in|please (log|sign) ?in"
             r"|log ?in (again|required|expired)|token (has )?expired|refresh[_ ]token|reauthenticate|invalid api key"
             r"|authentication failed|登录失效|未登录"),
    ("network", r"stream disconnected|error sending request|connection (reset|refused|closed|aborted)|timed out"
                r"|ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|dns error|network (is )?unreachable"
                r"|(status|http|code)[\s:=_\"]*50[0234]\b|internal server error|bad gateway|service unavailable"
                r"|gateway timeout|网络(错误|异常|不可达|连接失败)"),
)
ERROR_CLASS_TEXT = {"quota": "额度/限流用完", "auth": "登录失效", "network": "网络错误", "timeout": "超时",
                    "stalled": "长时间无输出", "unknown": "未识别的错误"}


def _parse_duration(text):
    """「2 days 3 hours 5 minutes」「1h30m」「45 seconds」→ 秒数；认不出返回 None。"""
    units = {"d": 86400, "day": 86400, "h": 3600, "hr": 3600, "hour": 3600, "m": 60, "min": 60, "minute": 60,
             "s": 1, "sec": 1, "second": 1}
    total, hit = 0, False
    for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", text, re.I):
        u = u.lower()
        u = u if u in units else u.rstrip("s")
        if u in units:
            total += float(n) * units[u]
            hit = True
    return int(total) if hit else None


def _parse_clock(text):
    """「Dec 3rd, 2026 3:45 PM」「3:45 PM」「2026-12-03 15:45」→ 本地时间；只有钟点时取下一次到点。"""
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.strip().rstrip(".")).replace(" at ", " ")
    s = re.sub(r"\s+", " ", s)
    t = parse_time(s)
    if t:
        return t
    for f in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%b %d %Y %I:%M %p", "%B %d %Y %I:%M %p"):
        try:
            return dt.datetime.strptime(s, f).replace(tzinfo=now().tzinfo)
        except ValueError:
            pass
    for f in ("%I:%M %p", "%I %p", "%H:%M"):
        try:
            hm = dt.datetime.strptime(s, f)
        except ValueError:
            continue
        t = now().replace(hour=hm.hour, minute=hm.minute, second=0, microsecond=0)
        return t if t > now() else t + dt.timedelta(days=1)
    return None


def parse_reset(text):
    """从错误文字里找额度重置时间。返回 (ISO 时间或空串, 原文提示或空串)。"""
    m = re.search(r"resets?_in_seconds\"?\s*[:=]\s*(\d+)", text, re.I) or \
        re.search(r"retry[-_ ]after\"?\s*[:=]?\s*(\d+)\b", text, re.I)
    if m:
        return iso(now() + dt.timedelta(seconds=int(m.group(1)))), m.group(0)
    m = re.search(r"resets?_at\"?\s*[:=]\s*(\d{9,11})\b", text, re.I)
    if m:
        return iso(dt.datetime.fromtimestamp(int(m.group(1))).astimezone()), m.group(0)
    m = re.search(r"try again in ([^.\n]+)", text, re.I)
    if m:
        secs = _parse_duration(m.group(1))
        return (iso(now() + dt.timedelta(seconds=secs)) if secs is not None else ""), m.group(0).strip()
    m = re.search(r"(?:try again|resets?|available again) (?:at|on) ([^\n]+?)(?:\.\s|\.$|$|\s*\()", text, re.I | re.M)
    if m:
        t = _parse_clock(m.group(1))
        return (iso(t) if t else ""), m.group(0).strip()
    return "", ""


def classify_error(outcome, log_text):
    """没正常结束的运行按日志尾部归类。返回 {} 或 {error_class, error_line, reset_at, reset_hint}。"""
    if outcome in ("ok", "launch_failed", "interrupted", "aborted"):
        return {}
    lines = [l for l in (log_text or "").splitlines() if l.strip()][-ERROR_TAIL_LINES:]
    for cls, pat in ERROR_CLASSES:
        rx = re.compile(pat, re.I)
        hits = [l for l in lines if rx.search(l)]
        if hits:
            out = {"error_class": cls, "error_line": hits[-1].strip()[:300]}
            if cls == "quota":
                at, hint = parse_reset("\n".join(lines))
                out.update(reset_at=at, reset_hint=hint[:200])
            return out
    return {"error_class": outcome if outcome in ("timeout", "stalled") else "unknown", "error_line": ""}


# ---------- 空闲检测：按「多久没有新输出」判断卡死，而不是只看总时长 ----------
# 日志文件的修改时间就是最后一次输出的时间，后台运行不用另写心跳。
# 只对边跑边输出进度的平台（如 codex exec）配 idle_timeout_seconds；claude -p 这类跑完才一次性输出的平台不要配。

IDLE_BUSY_S = 120             # 不到这么久没输出：在推进
IDLE_THINK_S = 600            # 不到这么久：可能在长思考或跑不出声的长命令；再久就是空闲预警
LOOP_REPEAT = 4               # 最近连续这么多条命令完全相同，算疑似循环


def idle_seconds(r):
    """运行距最后一次输出多少秒（看日志修改时间）；取不到返回 None。"""
    p = r.get("log")
    if not p:
        return None
    try:
        return max(0.0, time.time() - os.path.getmtime(p))
    except OSError:
        return None


def mins(sec):
    return "%d 分钟" % (sec // 60) if sec >= 60 else "%d 秒" % sec


def read_tail(path, n=200000):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - n))
            return fh.read().decode("utf-8", errors="replace")
    except (OSError, TypeError):
        return ""


def loop_hint(log_text, pattern, n=LOOP_REPEAT):
    """按平台的 loop_regex 从日志里取命令，最后 n 条完全相同时返回这条命令，否则空串。"""
    if not pattern or not log_text:
        return ""
    try:
        cmds = [m.group(1).strip() for m in re.finditer(pattern, log_text)]
    except (re.error, IndexError):
        return ""
    last = cmds[-n:]
    return last[0] if len(last) == n and last[0] and len(set(last)) == 1 else ""


def idle_verdict(sec, idle_limit):
    """把空闲秒数翻成一句话：(结论, 是否该提醒协调者)。"""
    if sec < IDLE_BUSY_S:
        return "在推进", False
    if sec < IDLE_THINK_S:
        return "可能在长思考或跑长命令", False
    limit = "，满 %s 无输出会自动停止" % mins(idle_limit) if idle_limit else "，没配无输出上限，只会在总超时停止"
    return "空闲预警%s" % limit, True


def platform_spec(c, name):
    """取 launchers 里某个平台的配置；读不到返回 {}，不退出（看板用）。"""
    try:
        cfg, _ = load_launchers(c)
    except SystemExit:
        return {}
    return (cfg.get("platforms") or {}).get(name) or {}


# ---------- 状态看板 ----------

def latest_verdict(c, task):
    p = c / "results" / task / "verify" / "latest.json"
    if not p.exists():
        return None
    try:
        return json.loads(read(p))
    except ValueError:
        return None


def cmd_status(c, args):
    print("# 协作看板  %s\n" % fmt(now()))
    coord = {r.get("项目", ""): r.get("内容", "") for r in md_table(read(c / "COORDINATOR.md"))}
    print("当前协调者：%s（%s）\n" % (coord.get("当前协调者 ID", "?"), coord.get("平台与位置", "?")))

    tasks = md_table(read(c / "TASKS.md"))
    owner_of = {}
    verdicts = {}
    print("## 任务总表")
    if not tasks:
        print("（空）")
    alias = {}
    for r in tasks:
        tid = r.get("任务 ID", "")
        owner_of[tid] = r.get("负责人", "").strip("` ")
        alias[tid] = tid
        # 行内提到的临时编号（如 codex-20261202-103830）视为该任务的别名
        for a in re.findall(r"[A-Za-z][\w.]*(?:-[\w.]+)*-\d{8}-\d{4,6}", " ".join(r.values())):
            alias.setdefault(a, tid)
        v = latest_verdict(c, tid)
        verdicts[tid] = v
        vtext = ""
        if v:
            vtext = " | 验收 %s（%s）" % (v.get("verdict"), fmt(from_iso(v.get("time")) or now()))
        elif (c / "checks" / (tid + ".json")).exists():
            vtext = " | 验收合约已定，未跑"
        print("- %s %s | 负责人 %s | %s | 最近更新 %s%s" % (
            tid, r.get("标题", ""), r.get("负责人", ""), r.get("状态", ""), r.get("最近更新", ""), vtext))

    warnings = []
    runs = ledger_runs(c)
    print("\n## 运行（runs/ 账本）")
    running = [r for r in runs if r.get("status") == "running"]
    for r in running:
        start = from_iso(r.get("start"))
        limit = (r.get("timeout") or DEFAULT_TIMEOUT) + LOCK_MARGIN_MIN * 60
        flag = ""
        if start and (now() - start).total_seconds() > limit:
            flag = "  [疑似中断：超过超时仍无终态]"
            warnings.append("运行 %s 超过超时仍没有终态，后台监督进程可能被杀，去看日志 %s" % (r["run_id"], r.get("log", "")))
        else:
            idle = idle_seconds(r)
            loop = loop_hint(read_tail(r.get("log")), platform_spec(c, r.get("platform", "")).get("loop_regex"))
            if loop:
                flag = "  [疑似循环：连续 %d 次同一命令 %s]" % (LOOP_REPEAT, loop[:80])
                warnings.append("运行 %s 疑似循环：最近连续 %d 次执行同一命令 `%s`，看日志 %s 判断要不要停"
                                % (r["run_id"], LOOP_REPEAT, loop[:120], r.get("log", "")))
            elif idle is not None:
                text, warn = idle_verdict(idle, r.get("idle_timeout") or 0)
                flag = " | 最后输出 %s前（%s）" % (mins(idle), text)
                if warn:
                    warnings.append("运行 %s 已 %s 没有新输出：看日志 %s 和 progress/%s.md" % (
                        r["run_id"], mins(idle), r.get("log", ""), r.get("agent", "?")))
        print("- 运行中 %s | %s | %s%s" % (r["run_id"], r.get("platform", ""), age_text(start), flag))
    recent = [r for r in runs if r.get("status") != "running" and r.get("kind") == "launch"][-5:]
    for r in recent:
        print("- %s %s | %s | 退出码 %s | %s%s" % (
            OUTCOME_TEXT.get(r.get("outcome"), r.get("outcome", "?")), r["run_id"], r.get("platform", r.get("kind", "")),
            "-" if r.get("exit_code") is None else r.get("exit_code"), age_text(from_iso(r.get("end") or r.get("ts"))),
            "" if not r.get("verdict") else " | 验收 %s" % r["verdict"]))
        if r.get("outcome") in ("timeout", "stalled") and not any(
                x.get("retry_of") == r["run_id"] for x in runs):
            warnings.append("运行 %s %s：先看 progress/%s.md 再决定 `retry %s`" % (
                r["run_id"], "超时" if r.get("outcome") == "timeout" else "长时间无输出被停",
                r.get("agent", "?"), r["run_id"]))
        if r.get("outcome") == "quota" and not any(x.get("retry_of") == r["run_id"] for x in runs):
            warnings.append("运行 %s：%s 额度/限流用完，重置时间 %s；到点前不要续跑，急的话换平台" % (
                r["run_id"], r.get("platform", "?"), reset_text(r)))
    if not running and not recent:
        print("（无）")
    try:
        cfg, _ = load_launchers(c)
    except SystemExit:
        cfg = {}
    if cfg.get("accounts"):
        print("\n## 账号额度")
        for g, members in cfg["accounts"].items():
            print("- %s：%s" % (g, "；".join("%s %s" % (m, quota_block(runs, m) or "可用") for m in members)))

    print("\n## 各 Agent 进度")
    latest_update = {}
    for f in sorted((c / "progress").glob("*.md")):
        if f.name.lower() == "readme.md":
            continue
        agent = f.stem
        for tid, title, fl in progress_sections(read(f)):
            st = first_state(fl.get("状态", ""))
            t = parse_time(fl.get("更新时间", ""))
            real = alias.get(tid)
            if real and t:
                latest_update[real] = max(latest_update.get(real, t), t)
            flag = ""
            if st in ACTIVE_STATES and t and (now() - t).total_seconds() > STALE_HOURS * 3600:
                flag = "  [疑似停滞]"
                warnings.append("%s 的 %s 已 %.1f 小时未更新" % (agent, tid, (now() - t).total_seconds() / 3600))
            print("- %s | %s | %s | %s%s" % (agent, title[:40], st or "?", age_text(t), flag))
            if st in ACTIVE_STATES and tasks:
                if not real:
                    warnings.append("%s 的 %s 不在 TASKS.md，需协调者登记" % (agent, tid))
                elif owner_of[real] and owner_of[real] != agent:
                    warnings.append("%s 的 %s（属 %s）仍是「%s」，但负责人已是 %s，应标「已移交」" % (agent, tid, real, st, owner_of[real]))
    for tid, v in verdicts.items():
        vt = from_iso((v or {}).get("time"))
        if vt and tid in latest_update and latest_update[tid] > vt:
            warnings.append("%s 验收之后进度又有更新，建议重跑 `verify %s`" % (tid, tid))

    print("\n## 收件箱（未处理）")
    any_mail = False
    for box in sorted(p for p in (c / "inbox").iterdir() if p.is_dir()) if (c / "inbox").exists() else []:
        msgs = sorted(m.name for m in box.glob("*.md") if m.name.lower() != "readme.md")
        if msgs:
            any_mail = True
            print("- %s：%d 条  %s" % (box.name, len(msgs), "，".join(msgs[:5])))
    if not any_mail:
        print("（无）")

    print("\n## 资源锁")
    any_lock = False
    for f in sorted((c / "locks").glob("*.md")) if (c / "locks").exists() else []:
        if f.name.lower() == "readme.md":
            continue
        fl = fields(read(f))
        if first_state(fl.get("状态", "")) == "已释放":
            continue
        any_lock = True
        exp = parse_time(fl.get("到期", ""))
        flag = "  [已过期]" if exp and exp < now() else ""
        print("- %s | %s | %s | 到期 %s%s" % (f.stem, fl.get("持有者", "?"), fl.get("任务", "?"), fl.get("到期", "?"), flag))
    if not any_lock:
        print("（无）")

    print("\n## 提醒")
    print("\n".join("- " + w for w in warnings) if warnings else "（无）")


# ---------- 开工指令 ----------

class _Keep(dict):
    """模板里有不认识的 {占位符} 时原样保留，避免旧模板或新模板缺字段时报错。"""
    def __missing__(self, k):
        return "{" + k + "}"


def build_prompt(c, task, agent, root, write=True, workdir=None, suffix=""):
    """按 TASKS.md 和 templates/DISPATCH.md 生成开工指令，写入 dispatch/（write=False 时不写），返回 (文本, 文件路径)。"""
    rows = {r.get("任务 ID", ""): r for r in md_table(read(c / "TASKS.md"))}
    r = rows.get(task)
    if not r:
        sys.exit("TASKS.md 里没有任务 %s" % task)
    tpl = read(c / "templates" / "DISPATCH.md")
    checks = c / "checks" / (task + ".json")
    if workdir and str(workdir) != str(root):
        wnote = "改代码在独立 worktree `%s` 里做（分支见运行记录），`.collab` 记账仍写主目录 `%s/.collab`。" % (workdir, root)
    else:
        wnote = ""
    cnote = ("本任务有验收合约 `.collab/checks/%s.json`，交付后由脚本执行；不要修改它和其中列为受保护的文件。" % task
             if checks.exists() else "")
    text = tpl.format_map(_Keep(
        agent=agent, root=root, task_id=task, workdir=workdir or root,
        title=r.get("标题", ""), goal=r.get("目标与交付物", ""), scope=r.get("范围与资源", ""),
        comms=r.get("对外渠道发送人", "") or "无", notes=r.get("备注", "") or "无",
        workdir_note=wnote, checks_note=cnote))
    text = re.sub(r"\n{3,}", "\n\n", text)
    out = c / "dispatch" / ("%s-%s%s.md" % (task, agent, suffix))
    if write:
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
    return text, out


def cmd_prompt(c, args):
    text, out = build_prompt(c, args.task, args.agent, args.root or str(c.parent))
    print(text)
    print("\n（已写入 %s，可整段复制给客户端会话）" % out)


# ---------- launchers.json ----------

PLACEHOLDER_RE = re.compile(r"\{(prompt|model|effort|speed|root|task|agent|workdir|collab|session|run_id)\}")


def load_launchers(c):
    for name in ("launchers.json", "launchers.example.json"):
        p = c / name
        if p.exists():
            try:
                return json.loads(read(p)), p
            except ValueError as e:
                sys.exit("%s 不是合法 JSON：%s" % (p, e))
    sys.exit("找不到 %s 或 %s" % (c / "launchers.json", c / "launchers.example.json"))


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def resolve_exe(candidates):
    """依次尝试候选路径，返回 (路径, 是否找到)。

    候选写法：普通路径（可含 %VAR% / ~）；含 * 的通配（取版本号最大的）；
    appx:<包名>:<包内相对路径>（Windows Store 应用，用 Get-AppxPackage 取安装目录，WindowsApps 不能通配）。
    """
    if isinstance(candidates, str):
        candidates = [candidates]
    for cand in candidates:
        if cand.startswith("appx:"):
            _, pkg, rel = cand.split(":", 2)
            try:
                loc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "(Get-AppxPackage %s).InstallLocation" % pkg],
                    capture_output=True, text=True, timeout=30, **NO_WINDOW).stdout.strip().splitlines()
            except (OSError, subprocess.SubprocessError):
                loc = []
            if loc:
                p = os.path.join(loc[-1].strip(), rel)
                if os.path.isfile(p):
                    return p, True
            continue
        p = os.path.expanduser(os.path.expandvars(cand))
        if any(ch in p for ch in "*?["):
            hits = sorted(glob.glob(p), key=natural_key)
            if hits:
                return hits[-1], True
        elif os.path.isfile(p) or shutil.which(p):
            return p, True
    first = candidates[0] if candidates else ""
    return os.path.expanduser(os.path.expandvars(first)), False


def expand_args(items, values):
    """items 是字符串或 {"if": [...], "unless": [...], "args": [...]}；条件按 values 里哪些键有值判断。"""
    out = []
    for it in items:
        if isinstance(it, dict):
            need = it.get("if", [])
            avoid = it.get("unless", [])
            if all(values.get(k) for k in need) and not any(values.get(k) for k in avoid):
                out.extend(expand_args(it.get("args", []), values))
            continue
        out.append(PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1)) or "", it))
    return out


def uses_key(items, key):
    return any(isinstance(it, dict) and (key in it.get("if", []) or key in it.get("unless", [])
                                         or uses_key(it.get("args", []), key))
               for it in items)


def mentions(items, placeholder):
    for it in items:
        if isinstance(it, dict):
            if mentions(it.get("args", []), placeholder):
                return True
        elif "{%s}" % placeholder in it:
            return True
    return False


def show_cmd(argv, prompt):
    short = prompt if len(prompt) <= 60 else prompt[:60].replace("\n", " ") + "…（共 %d 字）" % len(prompt)
    shown = [short if a == prompt else a for a in argv]
    return subprocess.list2cmdline(shown)


def cli_version(exe, spec):
    """尽力取平台 CLI 版本，失败返回空串。"""
    vargs = spec.get("version_args", ["--version"])
    if not vargs:
        return ""
    try:
        r = subprocess.run([exe] + vargs, capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", **NO_WINDOW)
        out = (r.stdout or r.stderr or "").strip().splitlines()
        return out[0][:120] if out else ""
    except (OSError, subprocess.SubprocessError):
        return ""


# ---------- 锁（手动锁和工作区锁共用） ----------

def lock_path(c, res):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", res):
        sys.exit("资源名只用小写字母、数字、点、短横线、下划线")
    return c / "locks" / (res + ".md")


def acquire_lock(c, res, agent, task, hours, note="", steal=False, run_id=""):
    """拿锁或续期。返回 (成功, 说明)。"""
    p = lock_path(c, res)
    start = now()
    body = read(c / "templates" / "LOCK.md") or "# 锁：<资源名>\n\n- 状态：持有\n- 持有者：<Agent ID>\n- 任务：<任务ID>\n- 开始：<>\n- 到期：<>\n- 要做什么：<一句话>\n"
    content = (body.replace("<资源名>", res)
               .replace("<Agent ID>", agent)
               .replace("<任务ID>", task)
               .replace("<一句话>", note or ""))
    content = re.sub(r"(开始：).*", lambda m: m.group(1) + fmt(start), content)
    content = re.sub(r"(到期：).*", lambda m: m.group(1) + fmt(start + dt.timedelta(hours=hours)), content)
    if run_id:
        content = content.rstrip("\n") + "\n- 运行ID：%s\n" % run_id
    if p.exists():
        fl = fields(read(p))
        holder = fl.get("持有者", "")
        exp = parse_time(fl.get("到期", ""))
        released = first_state(fl.get("状态", "")) == "已释放"
        expired = bool(exp and exp < now())
        if not (released or holder == agent or (steal and expired)):
            return False, "锁 %s 被 %s 持有（任务 %s，到期 %s）。%s" % (
                res, holder, fl.get("任务", "?"), fl.get("到期", "?"),
                "已过期，可加 --steal 接管（先通知持有者和协调者）" if expired else "请等待或写信给持有者")
        p.write_text(content, encoding="utf-8")
        return True, "已%s锁 %s" % ("续期" if holder == agent else "接管", p)
    p.parent.mkdir(exist_ok=True)
    try:
        with open(p, "x", encoding="utf-8") as fh:
            fh.write(content)
    except FileExistsError:
        return False, "锁 %s 刚被别人拿走，请重新查看" % res
    return True, "已拿锁 %s，到期 %s" % (p, fmt(start + dt.timedelta(hours=hours)))


def release_lock(c, res, agent, force=False):
    p = lock_path(c, res)
    if not p.exists():
        return False, "没有这个锁"
    holder = fields(read(p)).get("持有者", "")
    if holder != agent and not force:
        return False, "锁由 %s 持有，不是你；确需释放请加 --force 并通知对方" % holder
    try:
        p.unlink()
        return True, "已释放（删除）%s" % p
    except OSError:
        text = re.sub(r"(状态：).*", r"\g<1>已释放 " + fmt(now()), read(p))
        p.write_text(text, encoding="utf-8")
        return True, "无法删除，已标记为已释放：%s" % p


def cmd_lock(c, args):
    ok, msg = acquire_lock(c, args.resource, args.agent, args.task, args.hours, args.note, args.steal)
    if not ok:
        sys.exit(msg)
    print(msg)


def cmd_unlock(c, args):
    ok, msg = release_lock(c, args.resource, args.agent, args.force)
    if not ok:
        sys.exit(msg)
    print(msg)


def workspace_lock_name(path):
    p = str(Path(path).resolve())
    slug = re.sub(r"[^a-z0-9]+", "-", Path(p).name.lower()).strip("-")[:30] or "root"
    return "workspace-%s-%s" % (slug, hashlib.sha1(p.lower().encode("utf-8")).hexdigest()[:6])


# ---------- git / worktree ----------

def git(cwd, *a):
    try:
        r = subprocess.run(["git"] + list(a), cwd=str(cwd), capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace", **NO_WINDOW)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, "", str(e)


def git_top(path):
    rc, out, _ = git(path, "rev-parse", "--show-toplevel")
    return out if rc == 0 and out else None


def make_worktree(root, task, agent):
    top = git_top(root)
    if not top:
        sys.exit("--worktree 需要项目根目录是 git 仓库：%s 不是" % root)
    rc, head, _ = git(top, "rev-parse", "HEAD")
    if rc != 0:
        sys.exit("仓库还没有提交，开不了 worktree")
    branch = "collab/%s-%s" % (task, agent)
    wt = Path(top).parent / (Path(top).name + "-worktrees") / ("%s-%s" % (task, agent))
    if wt.exists():
        print("沿用已有 worktree %s" % wt)
        return str(wt), branch
    rc, _, _ = git(top, "rev-parse", "--verify", "--quiet", branch)
    a = ["worktree", "add", str(wt), branch] if rc == 0 else ["worktree", "add", "-b", branch, str(wt), "HEAD"]
    rc, out, err = git(top, *a)
    if rc != 0:
        sys.exit("git worktree 失败：%s" % (err or out))
    print("已建 worktree %s（分支 %s，基于 %s）" % (wt, branch, head[:10]))
    return str(wt), branch


# ---------- 验收合约：.collab/checks/<任务ID>.json ----------
# 合约只由协调者写，执行 Agent 不得改；结果只认脚本跑出来的，Agent 的自述不算。

def load_checks(c, task):
    p = c / "checks" / (task + ".json")
    if not p.exists():
        return None, p
    try:
        return json.loads(read(p)), p
    except ValueError as e:
        sys.exit("%s 不是合法 JSON：%s" % (p, e))


def file_hash(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def protected_files(base, contract, contract_path):
    """受保护文件 = 合约本身 + protect 列表（路径前缀，可以是文件或目录）。返回 {相对路径或绝对路径: 实际路径}。"""
    out = {}
    if contract_path and Path(contract_path).exists():
        out[".collab/checks/" + Path(contract_path).name] = Path(contract_path)
    for rel in (contract or {}).get("protect", []):
        p = Path(base) / rel
        if p.is_file():
            out[rel] = p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts:
                    out[f.relative_to(base).as_posix()] = f
    return out


def snapshot_protected(c, run_id, workdir, task):
    contract, cpath = load_checks(c, task)
    if not contract:
        return None
    snap = {}
    for k, p in protected_files(workdir, contract, cpath).items():
        try:
            snap[k] = file_hash(p)
        except OSError:
            pass
    sp = runs_dir(c) / "snapshots" / (run_id + ".json")
    try:
        write_json(sp, {"run_id": run_id, "time": iso(now()), "workdir": str(workdir), "files": snap})
    except OSError as e:
        print("警告：受保护文件快照写入失败：%s" % e, file=sys.stderr)
        return None
    return str(sp)


def run_command_check(chk, base):
    cmd = chk.get("cmd")
    if isinstance(cmd, str):
        return "fail", "cmd 必须是数组（argv），不接受 shell 字符串"
    cmd = list(cmd or []) + list(chk.get("args", []))
    if not cmd:
        return "fail", "缺 cmd"
    cwd = Path(base) / chk.get("cwd", ".")
    try:
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=chk.get("timeout", 600), encoding="utf-8", errors="replace", **NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "fail", "超时 %s 秒" % chk.get("timeout", 600)
    except OSError as e:
        return "fail", "启动失败：%s" % e
    want = chk.get("expect_exit", 0)
    detail = "退出码 %s（期望 %s）\n%s" % (r.returncode, want, tail((r.stdout or "") + (r.stderr or "")))
    if r.returncode != want:
        return "fail", detail
    pat = chk.get("stdout_matches")
    if pat and not re.search(pat, r.stdout or "", re.M):
        return "fail", "输出不含 /%s/\n%s" % (pat, detail)
    return "pass", detail


def run_http_check(chk):
    url, want = chk.get("url"), chk.get("expect_status", 200)
    deadline = time.time() + chk.get("timeout", 30)
    last = ""
    while True:
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                code = resp.status
        except urllib.error.HTTPError as e:
            code = e.code
        except (urllib.error.URLError, OSError, ValueError) as e:
            code, last = None, str(e)
        if code == want:
            return "pass", "HTTP %s" % code
        last = "HTTP %s" % code if code else last
        if time.time() >= deadline:
            return "fail", "%s（期望 %s）" % (last, want)
        time.sleep(chk.get("interval", 2))


def run_file_check(chk, base):
    p = Path(base) / chk.get("path", "")
    want_exists = chk.get("exists", True)
    if p.exists() != want_exists:
        return "fail", "%s %s" % (p, "不存在" if want_exists else "不该存在但存在")
    pat = chk.get("matches")
    if pat and want_exists:
        if not re.search(pat, read(p), re.M):
            return "fail", "%s 内容不含 /%s/" % (p, pat)
    return "pass", str(p)


def changed_files(workdir, base_commit):
    top = git_top(workdir)
    if not top:
        return None, "不是 git 仓库，无法比较改动"
    rc, out, err = git(top, "diff", "--name-only", base_commit or "HEAD")
    if rc != 0:
        return None, err or out
    rc2, untracked, _ = git(top, "ls-files", "--others", "--exclude-standard")
    files = sorted(set(out.splitlines()) | set(untracked.splitlines() if rc2 == 0 else []))
    return [f for f in files if f], "基于 %s" % (base_commit or "HEAD")[:10]


def prefix_hit(path, prefixes):
    for pre in prefixes:
        pre = pre.strip("/")
        if path == pre or path.startswith(pre + "/"):
            return pre
    return None


def run_diff_check(chk, workdir, base_commit):
    files, how = changed_files(workdir, base_commit)
    if files is None:
        return "skip", how
    if not chk.get("include_collab"):
        files = [f for f in files if not prefix_hit(f, [".collab"])]  # 记账文件不算改动
    bad = [f for f in files if prefix_hit(f, chk.get("forbid", []))]
    if bad:
        return "fail", "改了禁改路径：%s" % "、".join(bad[:10])
    if chk.get("max_files") is not None and len(files) > chk["max_files"]:
        return "fail", "改了 %d 个文件，超过上限 %d" % (len(files), chk["max_files"])
    req = chk.get("require", [])
    if req and not any(prefix_hit(f, req) for f in files):
        return "fail", "必改路径 %s 下没有改动" % "、".join(req)
    return "pass", "%s，改动 %d 个文件" % (how, len(files))


def verify_task(c, task, run=None, no_baseline=False, quiet=False):
    """跑合约，写 results/<任务>/verify/，返回结果字典。"""
    contract, cpath = load_checks(c, task)
    root = c.parent
    workdir = Path((run or {}).get("workdir") or root)
    res = {"task": task, "time": iso(now()), "run_id": (run or {}).get("run_id", ""), "workdir": str(workdir),
           "contract": str(cpath), "checks": []}
    if not contract:
        res.update(verdict="unverified", reason="没有验收合约 %s" % cpath)
    else:
        for i, chk in enumerate(contract.get("checks", []), 1):
            typ = chk.get("type", "command")
            cid = chk.get("id", "%s-%d" % (typ, i))
            base = workdir if chk.get("in", "workdir") == "workdir" else root
            if typ == "command":
                st, detail = run_command_check(chk, base)
            elif typ == "http":
                st, detail = run_http_check(chk)
            elif typ == "file":
                st, detail = run_file_check(chk, base)
            elif typ == "diff_policy":
                st, detail = run_diff_check(chk, workdir, (run or {}).get("base_commit"))
            else:
                st, detail = "skip", "不认识的检查类型 %s" % typ
            res["checks"].append({"id": cid, "type": typ, "required": chk.get("required", True),
                                  "status": st, "detail": detail})
        # 受保护文件：和 launch 时的快照比
        snap_path = (run or {}).get("snapshot")
        if snap_path and not no_baseline and Path(snap_path).exists():
            snap = json.loads(read(snap_path)).get("files", {})
            now_files = protected_files(workdir, contract, cpath)
            changed = [k for k, h in snap.items()
                       if k not in now_files or file_hash(now_files[k]) != h]
            added = [k for k in now_files if k not in snap]
            st = "fail" if changed or added else "pass"
            detail = ("被改或删除：%s；新增：%s" % ("、".join(changed) or "无", "、".join(added) or "无")
                      if st == "fail" else "%d 个受保护文件未变" % len(snap))
            res["checks"].append({"id": "protected", "type": "protect", "required": True, "status": st, "detail": detail})
        elif contract.get("protect"):
            res["checks"].append({"id": "protected", "type": "protect", "required": False, "status": "skip",
                                  "detail": "没有 launch 时的快照可比（%s）" % ("--no-baseline" if no_baseline else "未指定运行或运行没有快照")})
        req = [x for x in res["checks"] if x["required"]]
        if any(x["status"] == "fail" for x in req):
            res["verdict"] = "refuted"
        elif req and all(x["status"] == "pass" for x in req):
            res["verdict"] = "verified"
        else:
            res["verdict"] = "unverified"
            res["reason"] = "必需检查有跳过或没有必需检查"
    outd = c / "results" / task / "verify"
    try:
        write_json(outd / ("%s.json" % now().strftime("%Y%m%d-%H%M%S")), res)
        write_json(outd / "latest.json", res)
    except OSError as e:
        print("警告：验收结果写入失败：%s" % e, file=sys.stderr)
    ledger_append(c, {"run_id": new_run_id("verify", task), "kind": "verify",
                      "task": task, "status": "done", "outcome": res["verdict"], "verdict": res["verdict"],
                      "of_run": res["run_id"], "start": res["time"], "end": iso(now())})
    if not quiet:
        print("验收 %s：%s" % (task, res["verdict"]) + ("（%s）" % res["reason"] if res.get("reason") else ""))
        for x in res["checks"]:
            print("- [%s] %s%s：%s" % (x["status"], x["id"], "" if x["required"] else "（可选）",
                                      x["detail"].splitlines()[0] if x["detail"] else ""))
        print("详情：%s" % (outd / "latest.json"))
    return res


def cmd_verify(c, args):
    run = find_run(c, args.run) if args.run else None
    if not run:
        launches = [r for r in ledger_runs(c) if r.get("task") == args.task and r.get("kind") == "launch"
                    and r.get("outcome") not in ("launch_failed",)]
        run = launches[-1] if launches else None
        if run:
            print("对照最近一次运行 %s" % run["run_id"])
    res = verify_task(c, args.task, run, no_baseline=args.no_baseline)
    sys.exit(0 if res["verdict"] == "verified" else (1 if res["verdict"] == "refuted" else 2))


# ---------- launch ----------

# ---------- 平台、多账号 ----------
# 一个账号就是一个平台：同一 CLI 的第二个账号写成 {"extends": "codex", "env": {"CODEX_HOME": "..."}}，
# 只覆盖不同的字段（env 合并）。顶层 "accounts" 把同一 CLI 的几个账号编成一组：
#   --platform <组名> 选组里第一个额度没用完的账号；--failover（托管模式）额度用完时自动换下一个账号续跑。

def platform_cfg(cfg, name, _seen=()):
    """取平台配置并展开 extends；没有这个平台返回 None。"""
    spec = (cfg.get("platforms") or {}).get(name)
    if not isinstance(spec, dict):
        return None
    base = spec.get("extends")
    if not base:
        return dict(spec)
    if base in _seen or base == name:
        sys.exit("launchers 里平台 %s 的 extends 绕成了环" % name)
    parent = platform_cfg(cfg, base, _seen + (name,))
    if parent is None:
        sys.exit("launchers 里平台 %s extends 的 %s 不存在" % (name, base))
    merged = dict(parent)
    merged.update({k: v for k, v in spec.items() if k != "extends"})
    merged["env"] = dict(parent.get("env") or {}, **(spec.get("env") or {}))
    return merged


def account_group(cfg, platform):
    """返回 (组名, 成员列表)；平台不在任何组里时返回 ("", [platform])。"""
    for g, members in (cfg.get("accounts") or {}).items():
        if platform in members:
            return g, list(members)
    return "", [platform]


def quota_block(runs, platform):
    """这个账号（平台）最近一次运行是否额度用完、还没到重置时间。返回 None 或一句说明。"""
    done = [r for r in runs if r.get("kind") == "launch" and r.get("platform") == platform and r.get("status") == "done"]
    if not done or done[-1].get("outcome") != "quota":
        return None
    r = done[-1]
    at = from_iso(r.get("reset_at"))
    if at:
        return "额度用完，%s 重置" % fmt(at) if now() < at else None
    end = from_iso(r.get("end"))
    if end and (now() - end).total_seconds() < QUOTA_BLOCK_HOURS * 3600:
        return "额度用完，没给重置时间（%s 小时内不自动选）" % QUOTA_BLOCK_HOURS
    return None


def pick_account(c, cfg, members, exclude=()):
    """按顺序选第一个额度没用完的账号；都不可用返回 ("", 说明列表)。"""
    runs = ledger_runs(c)
    why = []
    for m in members:
        if m in exclude:
            continue
        if platform_cfg(cfg, m) is None:
            why.append("%s：launchers 里没有这个平台" % m)
            continue
        b = quota_block(runs, m)
        if b:
            why.append("%s：%s" % (m, b))
            continue
        return m, why
    return "", why


def next_account(c, plan):
    """托管模式下额度用完时，组里下一个可用账号（从当前账号后面开始轮）；没有返回空串。"""
    try:
        cfg, _ = load_launchers(c)
    except SystemExit:
        return ""
    g = plan.get("account_group") or account_group(cfg, plan["platform"])[0]
    members = list((cfg.get("accounts") or {}).get(g) or [])
    if plan["platform"] not in members:
        return ""
    i = members.index(plan["platform"])
    order = members[i + 1:] + members[:i]
    m, _ = pick_account(c, cfg, order, exclude=set(plan.get("failover_tried") or []) | {plan["platform"]})
    return m


def expand_env(env):
    return {k: os.path.expanduser(os.path.expandvars(str(v))) for k, v in (env or {}).items()}


def kill_tree(pid):
    """杀掉进程及其子进程（平台 CLI 会再起 shell、测试等子进程）。"""
    if not pid:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30, **NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    import signal
    try:
        os.killpg(int(pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            os.kill(int(pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass


def abort_marker(c, run_id):
    return runs_dir(c) / "aborts" / (run_id + ".json")


# ---------- codex exec --json：结构化事件翻成人能读的日志，同时取会话 ID、错误原文和 token 用量 ----------

def codex_event_lines(evt, st):
    """把一条 codex exec --json 事件翻成日志行（格式和 codex 的文字输出接近，session_regex / loop_regex 照样能用）。"""
    t = evt.get("type")
    if t == "thread.started":
        return ["session id: %s" % evt.get("thread_id", "")]
    if t == "turn.completed":
        u = evt.get("usage") or {}
        st["usage"] = {k: int(v) for k, v in u.items() if isinstance(v, (int, float))}
        return ["tokens used: input=%s cached=%s output=%s reasoning=%s" % (
            u.get("input_tokens", 0), u.get("cached_input_tokens", 0), u.get("output_tokens", 0),
            u.get("reasoning_output_tokens", 0))]
    if t == "turn.failed":
        msg = (evt.get("error") or {}).get("message") or evt.get("message") or ""
        st.setdefault("errors", []).append(msg)
        return ["ERROR: %s" % msg]
    if t == "error":
        st.setdefault("errors", []).append(evt.get("message", ""))
        return ["ERROR: %s" % evt.get("message", "")]
    if t not in ("item.started", "item.completed"):
        return []
    it = evt.get("item") or {}
    kind = it.get("type")
    if t == "item.started":
        if kind == "command_execution":
            return ["exec", str(it.get("command", ""))]
        if kind == "mcp_tool_call":
            return ["mcp: %s/%s started" % (it.get("server", ""), it.get("tool", ""))]
        if kind == "web_search":
            return ["web search: %s" % it.get("query", "")]
        if kind == "collab_tool_call":
            return ["collab: %s" % it.get("tool", "")]
        return []
    if kind == "agent_message":
        return ["codex", str(it.get("text", ""))]
    if kind == "reasoning":
        return [str(it.get("text", ""))] if it.get("text") else []
    if kind == "command_execution":
        status = it.get("status")
        head = " succeeded:" if status == "completed" else " exited %s:" % it.get("exit_code") if status == "failed" \
            else " %s:" % status
        out = [l for l in str(it.get("aggregated_output") or "").splitlines() if l.strip()][-20:]
        return [head] + out
    if kind == "file_change":
        return ["apply patch: %s" % ", ".join(str(ch.get("path", "")) for ch in it.get("changes") or [])]
    if kind == "mcp_tool_call":
        return ["mcp: %s/%s %s" % (it.get("server", ""), it.get("tool", ""), it.get("status", ""))]
    if kind == "error":
        return ["warning: %s" % it.get("message", "")]
    return []


EVENT_TRANSLATORS = {"codex-json": codex_event_lines}


def turn_usage(c, plan, reported):
    """codex exec resume 报的是整个会话的累计用量（实测 0.173），减去同会话上一次运行记下的累计值，得到这一轮的用量。"""
    if not plan.get("session"):
        return reported
    prev = None
    for r in ledger_runs(c):
        if r.get("run_id") != plan["run_id"] and r.get("session") == plan["session"] \
                and r.get("platform") == plan["platform"] and r.get("usage"):
            prev = r.get("session_usage") or r["usage"]
    if not prev or any((reported.get(k) or 0) < (prev.get(k) or 0) for k in ("input_tokens", "cached_input_tokens")):
        return reported
    return {k: (v or 0) - (prev.get(k) or 0) for k, v in reported.items()}


def cache_hit(usage):
    inp = (usage or {}).get("input_tokens") or 0
    return "%.1f%%" % (100.0 * (usage.get("cached_input_tokens") or 0) / inp) if inp else ""


def prepare(c, args, prompt_override=None, suffix="", retry_of=""):
    """拼好一次运行需要的全部信息；不运行、不拿锁。"""
    cfg, cfg_path = load_launchers(c)
    plats = cfg.get("platforms", {})
    pre_notes = []
    groups = cfg.get("accounts") or {}
    group = getattr(args, "account_group", None) or ""
    if args.platform not in plats and args.platform in groups:
        group = args.platform
        chosen, why = pick_account(c, cfg, groups[args.platform])
        if not chosen:
            msg = "账号组 %s 里没有可用账号：\n%s" % (args.platform, "\n".join("- " + w for w in why))
            if not args.dry_run:
                sys.exit(msg)
            pre_notes.append("警告：" + msg)
            chosen = groups[args.platform][0]
        else:
            pre_notes.append("账号组 %s：选 %s%s" % (args.platform, chosen, "（跳过：%s）" % "；".join(why) if why else ""))
        args.platform = chosen
    spec = platform_cfg(cfg, args.platform)
    if not spec:
        sys.exit("%s 里没有平台 %s（有：%s%s）" % (cfg_path.name, args.platform, "、".join(plats),
                                             "；账号组：%s" % "、".join(groups) if groups else ""))
    root = str(Path(args.root).resolve()) if args.root else str(c.parent)
    run_id = new_run_id(args.task, args.agent)
    workdir, branch = root, ""
    if getattr(args, "worktree", False) and not args.dry_run:
        workdir, branch = make_worktree(root, args.task, args.agent)
    if prompt_override is None:
        prompt, prompt_file = build_prompt(c, args.task, args.agent, root, write=not args.dry_run, workdir=workdir)
    else:
        prompt, prompt_file = prompt_override, c / "dispatch" / ("%s-%s%s.md" % (args.task, args.agent, suffix))
        if not args.dry_run:
            prompt_file.parent.mkdir(exist_ok=True)
            prompt_file.write_text(prompt, encoding="utf-8")
    model = args.model or spec.get("default_model") or ""
    effort = args.effort or spec.get("default_effort") or ""
    speed = getattr(args, "speed", None) or spec.get("default_speed") or ""
    notes = pre_notes
    if effort and spec.get("effort_requires_model") and not model:
        notes.append("警告：%s 的推理强度要和模型一起写，未指定 --model，已忽略 --effort %s" % (args.platform, effort))
        effort = ""
    readonly = bool(getattr(args, "readonly", False))
    writing = bool(args.write) or (spec.get("writes_by_default", True) and not readonly)
    session = getattr(args, "session", "") or ""
    if session == "auto":
        session = auto_session(c, args.task, args.agent, args.platform, notes, args.dry_run)
    values = {"prompt": prompt, "model": model, "effort": effort, "speed": speed, "root": root, "workdir": workdir,
              "collab": str(c), "task": args.task, "agent": args.agent, "run_id": run_id,
              "ephemeral": "1" if args.ephemeral else "", "write": "1" if args.write else "",
              "readonly": "1" if readonly else "", "session": session,
              "windows": "1" if os.name == "nt" else ""}
    items = spec.get("args", [])
    if args.ephemeral and not uses_key(items, "ephemeral"):
        notes.append("提示：%s 没有临时会话参数，--ephemeral 已忽略，会话照常保存" % args.platform)
    if args.write and not uses_key(items, "write"):
        notes.append("提示：%s 的配置不区分只读/可写，--write 只影响工作区锁，平台按配置里的固定权限运行" % args.platform)
    if readonly and args.write:
        sys.exit("--readonly 和 --write 不能同时用")
    if readonly and not uses_key(items, "readonly") and spec.get("writes_by_default", True):
        notes.append("提示：%s 的配置没有只读参数，--readonly 只表示不拿工作区锁，平台本身仍可能写文件，指令里要写明禁止写" % args.platform)
    if speed and session and spec.get("speed_fixed_per_session"):
        notes.append("提示：%s 的速度档在新建会话时就定了，续接会话时 --speed %s 不生效（沿用原会话的速度档）" % (args.platform, speed))
        speed = ""
        values["speed"] = ""
    if speed and not uses_key(items, "speed"):
        notes.append("提示：%s 的配置没有速度档参数（if: [\"speed\"]），--speed %s 已忽略" % (args.platform, speed))
    if session and not uses_key(items, "session"):
        notes.append("提示：%s 的配置没有续接参数（if: [\"session\"]），--session 已忽略，会新开会话" % args.platform)
    if workdir != root and not mentions(items, "workdir"):
        notes.append("警告：launchers.json 里 %s 的 args 没用 {workdir}，平台可能仍在主目录工作；工作目录（cwd）已设为 worktree" % args.platform)
    exe, found = resolve_exe(spec.get("exe", []))
    argv = [exe] + expand_args(items, values)
    used = ["%s=%s（launchers.json 默认）" % (k, v) for k, v, a in (
        ("模型", model, args.model), ("强度", effort, args.effort), ("速度", speed, getattr(args, "speed", None))) if v and not a]
    prompt_stdin = bool(spec.get("prompt_stdin"))
    if prompt_stdin and mentions(items, "prompt"):
        notes.append("警告：%s 配了 prompt_stdin 但 args 里还有 {prompt}，指令会传两遍；改成 \"-\"" % args.platform)
    timeout = args.timeout or spec.get("timeout_seconds") or DEFAULT_TIMEOUT
    it = getattr(args, "idle_timeout", None)
    idle_timeout = it if it is not None else (spec.get("idle_timeout_seconds") or 0)
    return {
        "run_id": run_id, "task": args.task, "agent": args.agent, "platform": args.platform,
        "model": model, "effort": effort, "speed": speed, "writing": writing, "write_flag": bool(args.write), "readonly": readonly, "root": root, "workdir": workdir,
        "branch": branch, "argv": argv, "exe": exe, "found": found, "spec": spec, "cfg_path": str(cfg_path),
        "prompt": prompt, "prompt_file": str(prompt_file), "timeout": timeout, "idle_timeout": idle_timeout,
        "notes": notes, "used": used,
        "verify": bool(getattr(args, "verify", False)), "retry_of": retry_of, "session": session,
        "background": bool(getattr(args, "background", False)), "wait_lock": getattr(args, "wait_lock", 0) or 0,
        "mkdirs": expand_args(spec.get("mkdirs", []), values),
        "session_regex": spec.get("session_regex", ""),
        "env": expand_env(spec.get("env")), "prompt_stdin": prompt_stdin, "events": spec.get("events", ""),
        "failover": bool(getattr(args, "failover", False)), "failover_tried": list(getattr(args, "failover_tried", None) or []),
        "account_group": group if args.platform in (groups.get(group) or []) else account_group(cfg, args.platform)[0],
    }


def auto_session(c, task, agent, platform, notes, dry):
    """--session auto：取账本里同任务、同 Agent、同平台最近一次取到会话 ID 的运行，接着用它的会话（省掉冷启动、复用缓存）。

    只认同一平台：不同平台（包括同一 CLI 的不同账号，如不同 CODEX_HOME）的会话互相续接不了。
    """
    runs = [r for r in ledger_runs(c) if r.get("kind") == "launch" and r.get("task") == task
            and r.get("agent") == agent and r.get("platform") == platform]
    busy = [r for r in runs if alive(r)]
    if busy:
        msg = "%s 的 %s 在 %s 上正在运行（%s），同一会话不能同时跑两轮；等它结束再 --session auto" % (
            agent, task, platform, busy[-1]["run_id"])
        if not dry:
            sys.exit(msg)
        notes.append("警告：" + msg)
    for r in reversed(runs):
        if r.get("session"):
            notes.append("--session auto：续接 %s 的会话 %s" % (r["run_id"], r["session"]))
            return r["session"]
    notes.append("--session auto：账本里没有 %s/%s 在 %s 上取到会话 ID 的运行，新开会话" % (task, agent, platform))
    return ""


def print_plan(plan, dry):
    print("配置：%s\n开工指令：%s%s" % (plan["cfg_path"], plan["prompt_file"], "（--dry-run，未写入）" if dry else ""))
    if not plan["cfg_path"].endswith("launchers.json"):
        print("提示：正在用示例配置，请复制为 launchers.json 并按本机路径修改")
    for n in plan["notes"]:
        print(n)
    if plan["used"]:
        print("未传参数，用配置默认：%s" % "，".join(plan["used"]))
    print("运行ID：%s" % plan["run_id"])
    print("工作目录：%s%s" % (plan["workdir"], "（worktree，分支 %s）" % plan["branch"] if plan["branch"] else ""))
    print("写入：%s" % ("是，会拿工作区锁" if plan["writing"] else "否（只读，不拿工作区锁）"))
    print("超时：总时长 %s 秒%s" % (plan["timeout"], "；连续 %s 秒无输出判为卡死并停止" % plan["idle_timeout"]
                                   if plan.get("idle_timeout") else "；不按无输出判卡死"))
    if plan.get("session"):
        print("续接会话：%s" % plan["session"])
    print("命令：%s" % show_cmd(plan["argv"], plan["prompt"]))
    if plan.get("prompt_stdin"):
        print("指令：经 stdin 传入（%d 字）" % len(plan["prompt"]))
    for k, v in sorted((plan.get("env") or {}).items()):
        print("环境变量：%s=%s" % (k, v))
    if plan.get("failover"):
        print("托管模式：额度用完会自动换同组的下一个账号续跑")
    if not plan["found"]:
        print("警告：没找到可执行文件，请检查 launchers.json 里 %s 的 exe" % plan["platform"])
    if plan["spec"].get("note"):
        print("注意：%s" % plan["spec"]["note"])


def start_row(c, plan, extra=None):
    row = {k: plan.get(k) for k in ("run_id", "task", "agent", "platform", "model", "effort", "writing", "write_flag", "readonly",
                                 "root", "workdir", "branch", "prompt_file", "timeout", "idle_timeout", "retry_of", "session",
                                 "speed", "failover", "events", "account_group",
                                 "background")}
    row.update(kind="launch", status="running", start=iso(now()), kit_version=KIT_VERSION)
    row.update(extra or {})
    ledger_append(c, row)
    return row


def take_workspace_lock(c, plan):
    if not plan["writing"]:
        return ""
    res = workspace_lock_name(plan["workdir"])
    hours = (plan["timeout"] + LOCK_MARGIN_MIN * 60) / 3600.0
    deadline = time.time() + plan["wait_lock"] * 60
    while True:
        ok, msg = acquire_lock(c, res, plan["agent"], plan["task"], hours,
                               "launch 自动拿的工作区锁：%s" % plan["workdir"], run_id=plan["run_id"])
        if ok:
            print(msg)
            return res
        if time.time() >= deadline:
            return "!" + msg
        print("等工作区锁：%s" % msg)
        time.sleep(15)


def find_session(plan, log_text):
    pat = plan.get("session_regex")
    if not pat or not log_text:
        return ""
    m = None
    for m in re.finditer(pat, log_text):
        pass
    return m.group(1) if m and m.groups() else ""


def reset_text(row):
    at = from_iso(row.get("reset_at"))
    if at:
        return "%s（原文：%s）" % (fmt(at), row.get("reset_hint")) if row.get("reset_hint") else fmt(at)
    return ("未能解析，原文：%s" % row["reset_hint"]) if row.get("reset_hint") else "错误信息里没有给出"


KILLED_OUTCOMES = ("aborted", "timeout", "stalled")   # 这几种结果是 collab.py 杀掉了平台进程


def kill_note(c, platform):
    """launchers 里平台的 kill_note：杀掉 CLI 进程后还要提醒的话（例如 opencode 的后台会话不会跟着停）。取不到返回空串。"""
    try:
        cfg, _ = load_launchers(c)
        return str((platform_cfg(cfg, platform) or {}).get("kill_note") or "")
    except (SystemExit, Exception):
        return ""


def write_notice(c, plan, row, box="coordinator"):
    """运行结束时投一封信（后台运行总会写给协调者；额度用完时协调者和用户各一封）。"""
    outcome = row.get("outcome", "?")
    label = {"ok": "完成", "failed": "失败", "timeout": "超时", "launch_failed": "没拉起来",
             "interrupted": "中断", "quota": "额度用完", "stalled": "疑似卡死", "aborted": "已中止"}.get(outcome, outcome)
    name = "%s-collab-%s-%s-%s.md" % (now().strftime("%Y%m%d-%H%M%S"), plan["task"], plan["agent"], label)
    eclass = row.get("error_class")
    nxt = {
        "quota": "%s 的额度/限流用完，托管模式下已自动换到账号 %s 续跑（新开会话，发「继续」或整段重发），不用处理；"
                 "%s 的重置时间：%s。" % (plan["platform"], row.get("failover_to"), plan["platform"], reset_text(row)),
    }.get(outcome) if row.get("failover_to") else None
    nxt = nxt or {
        "aborted": "运行被人工中止（原因：%s）。人工中止优先：不要自动续跑，等用户或协调者决定下一步；确认要接着做再 "
                   "`collab.py retry %s --force`。" % (row.get("abort_reason") or "未写", plan["run_id"]),
        "quota": "%s 的额度/限流用完，已停止，不会自动重试，也不要反复 retry（只会继续撞限额）。重置时间：%s。"
                 "到点后再 `collab.py retry %s`（脚本会挡住重置前的续跑），急的话换平台 `retry %s --platform <其他平台>`。"
                 % (plan["platform"], reset_text(row), plan["run_id"], plan["run_id"]),
    }.get(outcome) or {
        "auth": "看起来是 %s 登录失效，retry 没用。先在本机重新登录该平台，再 `collab.py retry %s`。" % (plan["platform"], plan["run_id"]),
        "network": "看起来是网络错误，可以续跑：先看 progress/%s.md，有进度就 `collab.py retry %s`（发「继续」），没进度会整段重发。"
                   % (plan["agent"], plan["run_id"]),
    }.get(eclass) or {
        "ok": "看 progress/%s.md 的交付段落%s，再决定验收。" % (plan["agent"], "和验收结果" if row.get("verdict") else ""),
        "failed": "看日志尾部和 progress/%s.md，判断是任务本身失败还是平台问题。" % plan["agent"],
        "timeout": "超时不等于失败，会话可能还做了一半。先看 progress/%s.md：有进度就 `collab.py retry %s` 续跑（发「继续」），没进度才重发整段指令。" % (plan["agent"], plan["run_id"]),
        "launch_failed": "平台没拉起来（路径、登录或参数问题），任务没开始，修好后重新 launch。",
        "interrupted": "监督进程被中断，先看日志和进度再决定。",
        "stalled": "连续 %s 秒没有任何输出，已按疑似卡死停止。可能真卡住了，也可能在跑很久不出声的命令。先看日志末尾和 progress/%s.md："
                   "有进度就 `collab.py retry %s` 续跑（发「继续」）；如果是长命令被误停，retry 时加 `--idle-timeout <更大的秒数>`。"
                   % (plan.get("idle_timeout") or "?", plan["agent"], plan["run_id"]),
    }.get(outcome, "看日志。")
    if outcome in KILLED_OUTCOMES:
        kn = kill_note(c, plan.get("platform"))
        if kn:
            nxt += "注意：" + kn
    body = "\n".join([
        "# %s %s %s" % (plan["task"], plan["agent"], label),
        "",
        "> 由 collab.py 在后台运行结束时自动写入，不是 Agent 或用户写的。",
        "",
        "- 发件人：collab.py",
        "- 收件人：%s" % box,
        "- 时间：%s" % fmt(now()),
        "- 任务：%s" % plan["task"],
        "- 运行ID：%s" % plan["run_id"],
        "- 平台：%s" % plan["platform"],
        "- 结果：%s，退出码 %s，用时 %s 秒" % (OUTCOME_TEXT.get(outcome, outcome), "-" if row.get("exit_code") is None else row["exit_code"], row.get("duration_s", "-")),
    ] + ([
        "- 错误类型：%s%s" % (ERROR_CLASS_TEXT.get(eclass, eclass), "（命中：%s）" % row["error_line"] if row.get("error_line") else ""),
    ] if eclass else []) + ([
        "- 疑似循环：最后连续 %d 次执行同一命令 `%s`" % (LOOP_REPEAT, row["loop_cmd"][:200]),
    ] if row.get("loop_cmd") else []) + ([
        "- 额度重置时间：%s" % reset_text(row),
    ] if outcome == "quota" else []) + [
        "- 验收：%s" % (row.get("verdict") or "未跑"),
    ] + ([
        "- token：输入 %s（缓存命中 %s）、输出 %s" % (row["usage"].get("input_tokens"), row.get("cache_hit") or "-",
                                            row["usage"].get("output_tokens")),
    ] if row.get("usage") else []) + [
        "- 会话：%s" % (row.get("session") or "未取到（需要续接时用平台自己的会话列表查）"),
        "- 日志：%s" % row.get("log", ""),
        "- 需要对方做什么：%s" % nxt,
        "",
        "日志末尾：",
        "",
        "```",
        tail(row.get("_tail", ""), 1500),
        "```",
        "",
    ])
    try:
        d = c / "inbox" / box
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(body, encoding="utf-8")
        return str(d / name)
    except OSError as e:
        print("警告：完成通知写入失败：%s" % e, file=sys.stderr)
        return ""


def finish(c, plan, outcome, rc, started, log_path, lock_res, notify, state=None):
    end = now()
    log_text = read(log_path) if log_path else ""
    row = {"run_id": plan["run_id"], "status": "done", "outcome": outcome, "exit_code": rc,
           "end": iso(end), "duration_s": int((end - started).total_seconds()), "log": str(log_path or "")}
    if (state or {}).get("usage"):
        row["usage"] = turn_usage(c, plan, state["usage"])
        row["cache_hit"] = cache_hit(row["usage"])
        if row["usage"] != state["usage"]:
            row["session_usage"] = state["usage"]
    if (state or {}).get("events_log"):
        row["events_log"] = state["events_log"]
    if outcome == "aborted":
        try:
            row["abort_reason"] = json.loads(read(abort_marker(c, plan["run_id"]))).get("reason", "")
        except ValueError:
            row["abort_reason"] = ""
    sess = find_session(plan, log_text)
    if sess:
        row["session"] = sess
    row.update(classify_error(outcome, log_text))
    if outcome != "ok":
        loop = loop_hint(log_text[-200000:], plan.get("spec", {}).get("loop_regex"))
        if loop:
            row["loop_cmd"] = loop[:300]
    if row.get("error_class") == "quota":
        row["outcome"] = "quota"
        if plan.get("failover"):
            nxt = next_account(c, plan)
            if nxt:
                row["failover_to"] = nxt
    if lock_res:
        ok, msg = release_lock(c, lock_res, plan["agent"])
        print(msg)
    if plan["verify"] and outcome == "ok":
        run = dict(find_run(c, plan["run_id"]))
        res = verify_task(c, plan["task"], run, quiet=not sys.stdout.isatty() and plan["background"])
        row["verdict"] = res["verdict"]
    ledger_append(c, row)
    if row.get("error_class"):
        print("错误类型：%s%s" % (ERROR_CLASS_TEXT.get(row["error_class"], row["error_class"]),
                               "（命中：%s）" % row["error_line"] if row.get("error_line") else ""))
    quota = row["outcome"] == "quota"
    if quota and row.get("failover_to"):
        print("\n%s 额度/限流用完（重置时间：%s），托管模式：换到账号 %s 续跑。" % (plan["platform"], reset_text(row), row["failover_to"]))
    elif quota:
        print("\n%s 额度/限流用完，已停止，不自动重试。重置时间：%s。%s" % (
            plan["platform"], reset_text(row), "同组没有其他可用账号。" if plan.get("failover") else ""))
    if row["outcome"] == "aborted":
        print("\n已人工中止%s。" % ("（原因：%s）" % row["abort_reason"] if row.get("abort_reason") else ""))
    if row.get("usage"):
        print("token：输入 %s（缓存命中 %s），输出 %s" % (row["usage"].get("input_tokens"), row.get("cache_hit") or "-",
                                                 row["usage"].get("output_tokens")))
    if notify or quota or row["outcome"] == "aborted":
        row["_tail"] = log_text
        boxes = ("coordinator", "user") if quota and not row.get("failover_to") else ("coordinator",)
        for box in boxes:
            p = write_notice(c, plan, row, box)
            if p:
                print("已通知%s：%s" % ("协调者" if box == "coordinator" else "用户", p))
        row.pop("_tail", None)
    return row


def exit_code(row):
    if row.get("outcome") == "quota":
        return QUOTA_EXIT
    if row.get("outcome") == "aborted":
        return ABORT_EXIT
    return row.get("exit_code") if isinstance(row.get("exit_code"), int) else 1


def run_streaming(argv, cwd, timeout, log_path, echo, idle_timeout=0, stdin_text=None, env=None, events="",
                  abort_path=None, on_start=None, state=None):
    """运行并把输出写进日志（echo 时同时打印）。返回 (结果, 退出码)。

    idle_timeout > 0：连续这么多秒没有任何输出就停掉，结果 stalled（疑似卡死）。
    stdin_text：指令经 stdin 传入（避开 Windows 命令行 32767 字符上限和引号问题）。
    events：输出是 JSONL 事件时的翻译器名（如 codex-json），原始事件另存 <日志>.jsonl。
    abort_path：这个文件出现就杀掉进程树，结果 aborted（collab.py abort 写它）。"""
    state = state if state is not None else {}
    translate = EVENT_TRANSLATORS.get(events)
    raw = open(str(log_path)[:-4] + ".jsonl", "ab") if translate else None
    if raw:
        state["events_log"] = raw.name
    with open(log_path, "ab") as log:
        try:
            kw = {"start_new_session": True} if os.name != "nt" else dict(NO_WINDOW)
            proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env=dict(os.environ, **env) if env else None, **kw)
        except OSError as e:
            log.write(("启动失败：%s\n" % e).encode("utf-8"))
            if raw:
                raw.close()
            return "launch_failed", None
        if on_start:
            on_start(proc.pid)
        deadline = time.time() + timeout if timeout else None
        last_out = [time.time()]
        import threading

        def feed():
            try:
                proc.stdin.write(stdin_text.encode("utf-8"))
                proc.stdin.close()
            except OSError:
                pass

        def emit(data):
            log.write(data)
            log.flush()
            if echo:
                try:
                    sys.stdout.write(data.decode("utf-8", errors="replace"))
                    sys.stdout.flush()
                except Exception:
                    pass

        def pump():
            for chunk in iter(lambda: proc.stdout.readline(), b""):
                last_out[0] = time.time()
                if translate:
                    try:
                        evt = json.loads(chunk.decode("utf-8", errors="replace"))
                    except ValueError:
                        evt = None
                    if isinstance(evt, dict):
                        raw.write(chunk)
                        raw.flush()
                        lines = translate(evt, state)
                        if lines:
                            emit(("\n".join(lines) + "\n").encode("utf-8"))
                        continue
                emit(chunk)

        if stdin_text is not None:
            threading.Thread(target=feed, daemon=True).start()
        t = threading.Thread(target=pump, daemon=True)
        t.start()

        def stop(outcome, note=""):
            kill_tree(proc.pid)
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
            t.join(5)
            if note:
                log.write(("\n[collab.py] %s\n" % note).encode("utf-8"))
            if raw:
                raw.close()
            return outcome, None

        try:
            while proc.poll() is None:
                if abort_path and os.path.exists(abort_path):
                    return stop("aborted", "收到人工中止，已停止")
                if deadline and time.time() > deadline:
                    return stop("timeout")
                if idle_timeout and time.time() - last_out[0] > idle_timeout:
                    return stop("stalled", "连续 %d 秒没有输出，按疑似卡死停止" % idle_timeout)
                time.sleep(0.5)
        except KeyboardInterrupt:
            return stop("interrupted")
        t.join(10)
        if raw:
            raw.close()
        return ("ok" if proc.returncode == 0 else "failed"), proc.returncode


def execute(c, plan, notify, echo=True):
    """在当前进程里跑完一次运行：拿锁、记账、运行、收尾。返回终态行。"""
    log_dir = runs_dir(c) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / (plan["run_id"] + ".log")
    started = now()
    if not plan["found"]:
        start_row(c, plan, {"log": str(log_path)})
        log_path.write_text("没找到可执行文件：%s\n" % plan["exe"], encoding="utf-8")
        return finish(c, plan, "launch_failed", None, started, log_path, "", notify)
    lock_res = take_workspace_lock(c, plan)
    if lock_res.startswith("!"):
        start_row(c, plan, {"log": str(log_path)})
        log_path.write_text(lock_res[1:] + "\n", encoding="utf-8")
        print(lock_res[1:])
        return finish(c, plan, "launch_failed", None, started, log_path, "", notify)
    for d in plan["mkdirs"]:
        Path(d).mkdir(parents=True, exist_ok=True)
    base = ""
    if git_top(plan["workdir"]):
        rc, base, _ = git(plan["workdir"], "rev-parse", "HEAD")
        base = base if rc == 0 else ""
    snap = snapshot_protected(c, plan["run_id"], plan["workdir"], plan["task"])
    ver = cli_version(plan["exe"], plan["spec"])
    start_row(c, plan, {"log": str(log_path), "base_commit": base, "snapshot": snap or "", "cli_version": ver,
                        "lock": lock_res, "pid": os.getpid()})
    idle = plan.get("idle_timeout") or 0
    print("开始运行（超时 %s 秒%s，日志 %s）……\n" % (plan["timeout"], "，无输出 %s 秒判卡死" % idle if idle else "", log_path))
    state = {}
    outcome, rc = run_streaming(
        plan["argv"], plan["workdir"], plan["timeout"], log_path, echo, idle,
        stdin_text=plan["prompt"] if plan.get("prompt_stdin") else None, env=plan.get("env"), events=plan.get("events", ""),
        abort_path=str(abort_marker(c, plan["run_id"])), state=state,
        on_start=lambda pid: ledger_append(c, {"run_id": plan["run_id"], "child_pid": pid}))
    if outcome == "stalled":
        print("\n连续 %s 秒没有输出，按疑似卡死停止。先看日志末尾和进度文件；长命令被误停的话 retry 时加大 --idle-timeout。" % idle)
    elif outcome == "timeout":
        print("\n超时 %s 秒，已停止。超时不等于失败：会话可能已部分执行，先看它的进度文件，再决定 retry。" % plan["timeout"])
    elif outcome == "launch_failed":
        print("\n没拉起来，见日志 %s" % log_path)
    elif outcome != "aborted":
        print("\n退出码 %s" % rc)
    return finish(c, plan, outcome, rc, started, log_path, lock_res, notify, state)


def follow_failover(c, row, plan):
    """托管模式：额度用完且组里还有可用账号时，自动在下一个账号上续跑（可能连环换）。返回最终那次的终态行。"""
    while row and row.get("failover_to"):
        tried = list(plan.get("failover_tried") or []) + [plan["platform"]]
        ns = argparse.Namespace(run_id=row["run_id"], platform=row["failover_to"], full=False, force=False,
                                model=None, effort=None, speed=None, readonly=False, timeout=None, idle_timeout=None,
                                background=False, notify=True, verify=plan.get("verify", False), wait_lock=5,
                                session=None, dry_run=False, failover=True, failover_tried=tried,
                                account_group=plan.get("account_group"))
        print("\n===== 托管模式：在 %s 上续跑 %s =====" % (row["failover_to"], row["run_id"]))
        res = retry_run(c, ns)
        if not res:
            return row
        row, plan = res
    return row


def spawn_background(c, plan):
    """把运行交给一个脱离当前终端的监督进程，立即返回。"""
    pdir = runs_dir(c) / "plans"
    pdir.mkdir(parents=True, exist_ok=True)
    plan_path = pdir / (plan["run_id"] + ".json")
    write_json(plan_path, plan)
    sup_log = runs_dir(c) / "logs" / (plan["run_id"] + ".supervisor.log")
    sup_log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve()), "--collab", str(c), "_supervise", str(plan_path)]
    kw = {"cwd": plan["root"], "stdin": subprocess.DEVNULL, "close_fds": True}
    out = open(sup_log, "ab")
    kw["stdout"] = out
    kw["stderr"] = subprocess.STDOUT
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            proc = subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kw)  # + CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            proc = subprocess.Popen(cmd, creationflags=flags, **kw)
    else:
        proc = subprocess.Popen(cmd, start_new_session=True, **kw)
    out.close()
    print("已转入后台，监督进程 PID %s。结束后会写 inbox/coordinator/ 并记入 runs/ 账本；现在可以结束本轮，不要轮询。" % proc.pid)
    print("查看：python .collab/scripts/collab.py runs --last 5")


def cmd_supervise(c, args):
    plan = json.loads(read(args.plan))
    plan["background"] = True
    follow_failover(c, execute(c, plan, notify=True, echo=False), plan)


def cmd_launch(c, args):
    plan = prepare(c, args)
    print_plan(plan, args.dry_run)
    spec = plan["spec"]
    if not spec.get("auto", True):
        print("\n%s 不能自动拉起：%s" % (args.platform, spec.get("note", "")))
        if args.dry_run:
            print("去掉 --dry-run（或用 prompt 子命令）会生成 %s，再整段粘贴到 %s 的会话里。" % (plan["prompt_file"], args.platform))
        else:
            print("请把 %s 的内容整段粘贴到 %s 的会话里（等同 prompt 子命令）。" % (plan["prompt_file"], args.platform))
        return
    if args.dry_run:
        print("（--dry-run，未运行）")
        return
    if args.background:
        spawn_background(c, plan)
        return
    row = follow_failover(c, execute(c, plan, notify=args.notify), plan)
    sys.exit(exit_code(row))


# ---------- runs / retry ----------

def cmd_runs(c, args):
    rows = ledger_runs(c, parse_since(args.since) if args.since else None)
    if args.task:
        rows = [r for r in rows if r.get("task") == args.task]
    rows = rows[-args.last:]
    if not rows:
        print("（账本里没有记录）")
        return
    for r in rows:
        start = from_iso(r.get("start") or r.get("ts"))
        if r.get("kind") == "verify":
            print("- %s | verify | %s | %s | 对照 %s" % (r["run_id"], r.get("verdict"), fmt(start) if start else "?",
                                                       r.get("of_run") or "无"))
            continue
        print("- %s | %s | %s | %s | %s/%s | 退出码 %s | %s 秒 | %s%s%s" % (
            r["run_id"], r.get("kind", ""), OUTCOME_TEXT.get(r.get("outcome"), r.get("outcome") or r.get("status", "")),
            fmt(start) if start else "?", r.get("platform", ""), r.get("model") or "默认",
            "-" if r.get("exit_code") is None else r.get("exit_code"), r.get("duration_s", "-"), r.get("cli_version", ""),
            " | 验收 %s" % r["verdict"] if r.get("verdict") else "",
            " | 续自 %s" % r["retry_of"] if r.get("retry_of") else "")
              + (" | %s" % ERROR_CLASS_TEXT.get(r["error_class"], r["error_class"]) if r.get("error_class") else "")
              + (" | 重置 %s" % reset_text(r) if r.get("outcome") == "quota" else "")
              + (" | 换到 %s" % r["failover_to"] if r.get("failover_to") else "")
              + (" | 中止原因 %s" % r["abort_reason"] if r.get("abort_reason") else "")
              + (" | token 输入 %s 缓存 %s 输出 %s" % (r["usage"].get("input_tokens"), r.get("cache_hit") or "-",
                                                r["usage"].get("output_tokens")) if r.get("usage") else ""))


CONTINUE_PROMPT = """你的 Agent ID 是 `{agent}`。工作目录是 `{workdir}`。

这是任务 {task} 的续跑：上一次运行 {prev}（{outcome}）没有正常结束，但你已经在 `.collab/progress/{agent}.md` 留下了 {when} 的进度。

先读 `.collab/AGENTS.md` 和你自己进度文件里 {task} 的最新段落，从断点继续，不要重做已完成的步骤，也不要改动别人已经做完的部分。原任务要求见 `{prompt_file}`。继续按规则更新进度、在文件末尾日志追加一行，交付或需要决定时给 `.collab/inbox/coordinator/` 留言。"""


def alive(r):
    """账本里「运行中」且没超过 超时+余量 的运行算活着；超过的多半是监督进程被杀，不再挡路。"""
    if r.get("status") != "running":
        return False
    start = from_iso(r.get("start"))
    limit = (r.get("timeout") or DEFAULT_TIMEOUT) + LOCK_MARGIN_MIN * 60
    return not start or (now() - start).total_seconds() <= limit


def retry_blockers(c, prev, platform):
    """查账本，返回不该续跑的理由列表：额度未重置、登录失效、已续跑过、同任务同 Agent 正在跑或已有更新的运行。"""
    why = []
    if prev.get("outcome") == "aborted":
        why.append("这次运行是人工中止的（%s）。人工中止优先，不自动续跑；确认要接着做再加 --force" % (prev.get("abort_reason") or "没写原因"))
    if prev.get("outcome") == "quota" and platform == prev.get("platform"):
        at = from_iso(prev.get("reset_at"))
        if not at:
            why.append("上次是 %s 额度/限流用完，错误里没给重置时间（%s）。确认额度已恢复后加 --force，或用 --platform 换平台"
                       % (platform, prev.get("error_line") or "见日志"))
        elif now() < at:
            why.append("上次是 %s 额度/限流用完，%s 才重置，现在续跑只会再撞限额。到点再 retry，或用 --platform 换平台"
                       % (platform, fmt(at)))
    if prev.get("error_class") == "auth":
        why.append("上次看起来是登录失效（%s），先在本机重新登录 %s，再加 --force 续跑" % (prev.get("error_line"), prev.get("platform")))
    runs = ledger_runs(c)  # 按开始时间排序，同一秒内保持写入顺序
    pidx = next((i for i, r in enumerate(runs) if r.get("run_id") == prev["run_id"]), -1)
    for i, r in enumerate(runs):
        if r.get("kind") != "launch" or r.get("run_id") == prev["run_id"]:
            continue
        if r.get("retry_of") == prev["run_id"]:
            why.append("这次运行已经续跑过：%s（%s）。同一次运行只续一次；要接着续，对最新那次 retry"
                       % (r["run_id"], OUTCOME_TEXT.get(r.get("outcome") or r.get("status"), r.get("status"))))
        elif r.get("task") == prev.get("task") and r.get("agent") == prev.get("agent"):
            if alive(r):
                why.append("%s 的 %s 正在运行：%s，两边会同时干同一件事" % (prev.get("agent"), prev.get("task"), r["run_id"]))
            elif i > pidx:
                why.append("这次运行之后 %s 已经有新运行 %s（%s），这次已过时；要续跑对新的那次 retry"
                           % (prev.get("task"), r["run_id"], OUTCOME_TEXT.get(r.get("outcome"), r.get("outcome"))))
    return why


def claim_retry(c, run_id, new_run_id, force):
    """原子地认领「续跑 run_id」：两个 retry 同时开跑时只有一个能拿到。"""
    p = runs_dir(c) / "claims" / (run_id + ".retry")
    p.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"retry_of": run_id, "run_id": new_run_id, "time": iso(now())}, ensure_ascii=False)
    try:
        with open(p, "w" if force else "x", encoding="utf-8") as fh:
            fh.write(body)
        return True, ""
    except FileExistsError:
        return False, read(p)


def cmd_retry(c, args):
    res = retry_run(c, args)
    if res:
        sys.exit(exit_code(res[0]))


def retry_run(c, args):
    """续跑一次运行；前台跑完返回 (终态行, plan)，dry-run / 后台返回 None。"""
    prev = find_run(c, args.run_id)
    if prev.get("kind") != "launch":
        sys.exit("%s 不是 launch 运行" % args.run_id)
    if prev.get("status") == "running":
        sys.exit("%s 还在运行（或监督进程已死但没写终态）；确认它已停止后再 retry" % args.run_id)
    blockers = retry_blockers(c, prev, args.platform or prev["platform"])
    if blockers:
        text = "\n".join("- " + b for b in blockers)
        if not args.force:
            sys.exit("不续跑 %s：\n%s\n（确认要续跑就加 --force）" % (args.run_id, text))
        print("按 --force 续跑，忽略：\n%s" % text)
    start = from_iso(prev.get("start"))
    agent, task = prev["agent"], prev["task"]
    same_platform = (args.platform or prev["platform"]) == prev.get("platform")
    if not same_platform and prev.get("session") and not args.session:
        print("换平台续跑：%s 的会话 %s 在 %s 上续接不了，新开会话" % (prev.get("platform"), prev["session"], args.platform))
    latest = None
    for tid, title, fl in progress_sections(read(c / "progress" / (agent + ".md"))):
        t = parse_time(fl.get("更新时间", ""))
        if tid == task and t and start and t >= start - dt.timedelta(minutes=1):
            latest = t if not latest or t > latest else latest
    ns = argparse.Namespace(task=task, agent=agent, platform=args.platform or prev["platform"],
                            model=args.model or prev.get("model") or None, effort=args.effort or prev.get("effort") or None,
                            ephemeral=False, write=bool(prev.get("write_flag")) and not args.readonly,
                            readonly=args.readonly or bool(prev.get("readonly")), timeout=args.timeout or prev.get("timeout"),
                            root=prev.get("root"), dry_run=args.dry_run, background=args.background,
                            verify=args.verify, worktree=False, wait_lock=args.wait_lock,
                            idle_timeout=args.idle_timeout if args.idle_timeout is not None else prev.get("idle_timeout"),
                            speed=args.speed or prev.get("speed") or None,
                            failover=bool(args.failover or prev.get("failover")),
                            failover_tried=list(getattr(args, "failover_tried", None) or []),
                            account_group=getattr(args, "account_group", None) or prev.get("account_group"),
                            session=args.session or (prev.get("session") if same_platform else "") or "")
    if latest and not args.full:
        print("对方在上次运行后有进度（%s），发「继续」而不是整段重发。" % fmt(latest))
        prompt = CONTINUE_PROMPT.format(agent=agent, workdir=prev.get("workdir") or prev.get("root"), task=task,
                                        prev=args.run_id, outcome=OUTCOME_TEXT.get(prev.get("outcome"), prev.get("outcome")),
                                        when=fmt(latest), prompt_file=prev.get("prompt_file", ""))
        plan = prepare(c, ns, prompt_override=prompt, suffix="-continue", retry_of=args.run_id)
    else:
        print("上次运行后没有找到 %s 的新进度，%s整段重发原指令。" % (task, "按 --full " if args.full else ""))
        ns.session = args.session or ""
        plan = prepare(c, ns, retry_of=args.run_id)
    if prev.get("workdir") and prev.get("workdir") != plan["workdir"]:
        plan["workdir"] = prev["workdir"]
        plan["branch"] = prev.get("branch", "")
    print_plan(plan, args.dry_run)
    if args.dry_run:
        print("（--dry-run，未运行）")
        return None
    ok, held = claim_retry(c, args.run_id, plan["run_id"], args.force)
    if not ok:
        sys.exit("%s 刚被另一个 retry 认领（%s），不重复续跑；确认那次没在跑再加 --force" % (args.run_id, held.strip()))
    if args.background:
        spawn_background(c, plan)
        return None
    row = execute(c, plan, notify=args.notify)
    return follow_failover(c, row, plan), plan


# ---------- abort ----------

def cmd_abort(c, args):
    """人工中止：写中止标记，正在跑的监督进程看到后杀掉平台进程树并照常收尾（释放锁、记账、通知）。
    监督进程已经不在时，由这里直接杀进程树、释放锁、写终态。"""
    r = find_run(c, args.run_id)
    if r.get("status") != "running":
        sys.exit("%s 不在运行（%s），不用中止" % (args.run_id, OUTCOME_TEXT.get(r.get("outcome"), r.get("outcome"))))
    m = abort_marker(c, args.run_id)
    m.parent.mkdir(parents=True, exist_ok=True)
    write_json(m, {"reason": args.reason or "", "time": iso(now())})
    print("已写中止标记，等监督进程停下……")
    deadline = time.time() + args.wait
    while time.time() < deadline:
        cur = find_run(c, args.run_id)
        if cur.get("status") != "running":
            print("已中止 %s：%s。平台进程已停，锁已释放，已通知协调者。" % (args.run_id, OUTCOME_TEXT.get(cur.get("outcome"), cur.get("outcome"))))
            kn = kill_note(c, r.get("platform"))
            if kn:
                print("注意：" + kn)
            return
        time.sleep(0.5)
    print("监督进程 %s 秒内没响应（可能已经不在），直接停平台进程 %s。" % (args.wait, r.get("child_pid") or "（没记到 PID）"))
    kill_tree(r.get("child_pid"))
    if r.get("lock"):
        ok, msg = release_lock(c, r["lock"], r.get("agent", ""), force=True)
        print(msg)
    row = {"run_id": args.run_id, "status": "done", "outcome": "aborted", "exit_code": None, "end": iso(now()),
           "abort_reason": args.reason or "", "error_line": ""}
    ledger_append(c, row)
    p = write_notice(c, dict(r), dict(r, **row), "coordinator")
    print("已记为人工中止%s" % ("，已通知协调者：%s" % p if p else ""))
    kn = kill_note(c, r.get("platform"))
    if kn:
        print("注意：" + kn)


# ---------- version ----------

def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def cmd_version(c, args):
    me = Path(__file__).resolve()
    mine = file_sha(me)
    print("collab.py %s  sha256 %s  %s" % (KIT_VERSION, mine[:16], me))
    bad = 0
    for target in args.check or []:
        t = Path(target).expanduser()
        if t.is_file():
            files = [t]
        else:
            files = []
            for dirpath, dirnames, filenames in os.walk(t):
                dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", "__pycache__", ".venv")]
                if "collab.py" in filenames:
                    files.append(Path(dirpath) / "collab.py")
        if not files:
            print("- %s：没找到 collab.py" % t)
            continue
        for f in files:
            if f.resolve() == me:
                continue
            sha = file_sha(f)
            m = re.search(r'^KIT_VERSION = "([^"]+)"', read(f), re.M)
            same = sha == mine
            bad += not same
            print("- %s %s  %s  %s" % ("一致" if same else "不一致", (m.group(1) if m else "（无版本号，3.1.0 以前）"), sha[:16], f))
    if bad:
        sys.exit("%d 份副本和本文件不一致" % bad)


# ---------- init ----------

KEEP_EMPTY = {"progress", "locks", "comms", "dispatch", "results", "inbox", "runs", "checks"}


def cmd_init(c, args):
    target = Path(args.target).resolve() / ".collab"
    if target.exists() and any(target.iterdir()):
        sys.exit("%s 已存在且非空，未改动" % target)

    def ignore(d, names):
        rel = Path(d).resolve().relative_to(c)
        top = rel.parts[0] if rel.parts else ""
        skip = {n for n in names if n == "__pycache__"}
        if not rel.parts:
            skip |= {n for n in names if n in ("launchers.json", "knowledge", "skills", "worktrees")}
        if top in KEEP_EMPTY:
            # 只带走 README 和 example，丢掉项目数据
            skip |= {n for n in names if (Path(d) / n).is_file() and n.lower() != "readme.md"
                     and not n.lower().startswith("example")}
            if top == "inbox":
                skip |= {n for n in names if (Path(d) / n).is_dir() and n not in ("coordinator", "user")}
            elif top in ("runs", "results", "progress", "dispatch", "comms", "locks", "checks"):
                skip |= {n for n in names if (Path(d) / n).is_dir()}
        return skip

    shutil.copytree(c, target, ignore=ignore)
    for core in ("PROJECT.md", "TASKS.md", "DECISIONS.md", "MEMORY.md", "COORDINATOR.md"):
        tpl = Path(__file__).resolve().parent / "blank" / core
        if tpl.exists():
            shutil.copyfile(tpl, target / core)
    for d in KEEP_EMPTY:
        (target / d).mkdir(parents=True, exist_ok=True)
    for box in ("coordinator", "user"):
        (target / "inbox" / box).mkdir(parents=True, exist_ok=True)
        (target / "inbox" / box / ".keep").write_text("", encoding="utf-8")
    print("已安装到 %s。下一步：填 PROJECT.md 和 COORDINATOR.md，把 launchers.example.json 复制为 launchers.json 按本机修改，并在项目根目录的 AGENTS.md / CLAUDE.md / GEMINI.md 加一句「工作前读取并遵照 .collab/AGENTS.md」。" % target)


# ---------- main ----------

def add_run_opts(p):
    p.add_argument("--model", help="模型；不给就用 launchers.json 的 default_model，再没有就不带模型参数，用平台默认")
    p.add_argument("--effort", help="推理强度；不给就用 launchers.json 的 default_effort，再没有就不带强度参数")
    p.add_argument("--readonly", action="store_true",
                   help="只读任务：不拿工作区锁；平台配置里有 if: [\"readonly\"] 的项时切到只读参数")
    p.add_argument("--timeout", type=float, help="总超时秒数（默认用配置里的 timeout_seconds，再没有是 3600）")
    p.add_argument("--idle-timeout", type=float,
                   help="连续这么多秒没有输出就判为卡死并停止（默认用配置里的 idle_timeout_seconds；0 表示不按无输出判断）")
    p.add_argument("--background", action="store_true",
                   help="后台运行：立即返回，结束时自动写 inbox/coordinator/ 并记账")
    p.add_argument("--notify", action="store_true", help="前台运行结束时也写 inbox/coordinator/ 通知（后台总会写）")
    p.add_argument("--verify", action="store_true", help="正常结束后自动跑 checks/<任务>.json 验收合约")
    p.add_argument("--wait-lock", type=float, default=0, help="工作区锁被占时最多等几分钟（默认不等，直接报出谁占着）")
    p.add_argument("--session", help="续接的会话 ID（平台配置里有 if: [\"session\"] 的项时生效）；"
                                     "写 auto 表示续接账本里同任务、同 Agent、同平台最近一次运行的会话")
    p.add_argument("--speed", help="速度档（平台配置里有 if: [\"speed\"] 的项时生效，如 codex 的 fast）；不给就用 default_speed")
    p.add_argument("--failover", action="store_true",
                   help="托管模式：额度用完时自动换 launchers 里同一账号组（accounts）的下一个可用账号续跑；默认额度用完就停下报告")
    p.add_argument("--dry-run", action="store_true", help="只打印命令，不运行")


def main():
    ap = argparse.ArgumentParser(description=".collab 多 Agent 工作台工具")
    ap.add_argument("--collab", help=".collab 目录路径（默认自动查找）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="看板")
    p = sub.add_parser("prompt", help="生成可粘贴的开工指令")
    p.add_argument("task")
    p.add_argument("agent")
    p.add_argument("--root", help="写进指令的项目根目录（默认 .collab 的上级目录）")
    p = sub.add_parser("launch", help="按 launchers.json 拉起非交互会话并记账（不能自动拉起的平台提示改用 prompt）")
    p.add_argument("task")
    p.add_argument("agent")
    p.add_argument("--platform", required=True,
                   help="launchers.json 里的平台名，如 codex、opencode、claude、antigravity；也可以写账号组名（accounts），选组里第一个可用账号")
    p.add_argument("--ephemeral", action="store_true",
                   help="临时会话（只用于探测测试）。默认持久化，会话能在客户端里看到和续接")
    p.add_argument("--write", action="store_true",
                   help="允许改文件（对应配置里 if: [\"write\"] 的项，如 Antigravity 从默认 --mode plan 切到 accept-edits），并拿工作区锁")
    p.add_argument("--worktree", action="store_true",
                   help="在 <仓库>-worktrees/<任务>-<ID> 开独立 git worktree（分支 collab/<任务>-<ID>）里运行，适合并行写")
    p.add_argument("--root", help="项目根目录（默认 .collab 的上级目录）")
    add_run_opts(p)
    p = sub.add_parser("runs", help="看运行账本")
    p.add_argument("--task")
    p.add_argument("--since", help="只看最近一段，如 30m、24h、7d")
    p.add_argument("--last", type=int, default=20)
    p = sub.add_parser("retry", help="超时或中断后续跑：有新进度就发「继续」，没有才整段重发")
    p.add_argument("run_id")
    p.add_argument("--platform", help="换平台续跑（默认同上次）")
    p.add_argument("--full", action="store_true", help="不管有没有进度都整段重发原指令")
    p.add_argument("--force", action="store_true",
                   help="跳过账本检查（额度未重置、登录失效、已续跑过、同任务正在跑），确认情况后才用")
    add_run_opts(p)
    p = sub.add_parser("verify", help="跑验收合约 checks/<任务>.json，结果 verified / refuted / unverified")
    p.add_argument("task")
    p.add_argument("--run", help="对照哪次运行（默认该任务最近一次 launch），用于受保护文件和 diff_policy 的基线")
    p.add_argument("--no-baseline", action="store_true", help="不比受保护文件快照（协调者自己改过合约后用）")
    p = sub.add_parser("lock", help="拿锁或续期")
    p.add_argument("resource")
    p.add_argument("--agent", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--hours", type=float, default=2)
    p.add_argument("--note", default="")
    p.add_argument("--steal", action="store_true", help="接管已过期的锁")
    p = sub.add_parser("unlock", help="释放锁")
    p.add_argument("resource")
    p.add_argument("--agent", required=True)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("abort", help="人工中止一次运行：杀进程树、释放锁、记账、通知协调者，之后不自动续跑")
    p.add_argument("run_id")
    p.add_argument("--reason", default="", help="为什么中止（写进账本和通知）")
    p.add_argument("--wait", type=float, default=15, help="等监督进程自己停下的秒数（默认 15），超时就直接杀进程")
    p = sub.add_parser("version", help="打印版本和哈希；--check 核对其他副本（文件或目录，目录会递归找 collab.py）")
    p.add_argument("--check", nargs="*", help="要核对的 collab.py 文件或目录")
    p = sub.add_parser("init", help="把干净的 .collab 装到别的项目")
    p.add_argument("target")
    p = sub.add_parser("_supervise", help=argparse.SUPPRESS)
    p.add_argument("plan")
    args = ap.parse_args()
    c = find_collab(args.collab)
    {"status": cmd_status, "prompt": cmd_prompt, "launch": cmd_launch, "runs": cmd_runs, "retry": cmd_retry,
     "verify": cmd_verify, "lock": cmd_lock, "unlock": cmd_unlock, "init": cmd_init, "abort": cmd_abort,
     "version": cmd_version,
     "_supervise": cmd_supervise}[args.cmd](c, args)


if __name__ == "__main__":
    main()
