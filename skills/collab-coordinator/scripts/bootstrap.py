#!/usr/bin/env python3
"""bootstrap.py: 在目标项目里装好一套 .collab 多 Agent 工作台（只用 Python 标准库，3.7+）。

用法：
  python bootstrap.py <项目根目录> [--coordinator-id coordinator] [--where "本地 Claude Code"]
                      [--kit <kit 目录>] [--launchers <launchers.json>]

做的事（已有的东西不覆盖）：
  1. <项目>/.collab 不存在时，用 kit/.collab/scripts/collab.py init 装一套干净的 .collab；
     已存在就跳过，只报告。
  2. 项目根目录的 AGENTS.md、CLAUDE.md、GEMINI.md：没有就新建，有就在末尾追加一句
     「工作前读取并遵照 .collab/AGENTS.md」、手动提问登记和派子任务的规则（已含的不动；缺哪段补哪段）。
  3. .collab/launchers.json：给了 --launchers 就复制它；否则 kit 里有 launchers.json 用它，
     再没有就从 launchers.example.json 复制一份。已存在的不动。
  4. 新装的 .collab：把 COORDINATOR.md 顶部表格填上协调者 ID、位置和任期开始时间。
"""
import argparse
import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

SNIPPET_MARK = ".collab/AGENTS.md"
ADHOC_MARK = "collab.py adhoc"
DELEGATE_MARK = "collab.py delegate"
COORD_MARK = "collab.py coord"


def now_str():
    t = dt.datetime.now().astimezone()
    s = t.strftime("%Y-%m-%d %H:%M %z")
    return s[:-2] + ":" + s[-2:]


def main():
    here = Path(__file__).resolve().parent
    default_kit = here / "kit" if (here / "kit" / ".collab").exists() else here.parent / "kit"
    ap = argparse.ArgumentParser(description="在项目里装好 .collab 工作台")
    ap.add_argument("project", help="项目根目录")
    ap.add_argument("--kit", default=str(default_kit), help="含 .collab/ 和 root-snippets/ 的 kit 目录")
    ap.add_argument("--coordinator-id", default="coordinator", help="协调者的 Agent ID")
    ap.add_argument("--where", default="", help="协调者在哪运行，例如「claude.ai 云端项目」「本地 Codex」")
    ap.add_argument("--launchers", help="要复制成 .collab/launchers.json 的文件")
    args = ap.parse_args()

    kit = Path(args.kit).resolve()
    src = kit / ".collab"
    if not (src / "AGENTS.md").exists():
        sys.exit("kit 目录不对：%s 下没有 .collab/AGENTS.md" % kit)
    proj = Path(args.project).resolve()
    proj.mkdir(parents=True, exist_ok=True)
    dst = proj / ".collab"
    report = []

    fresh = False
    if (dst / "AGENTS.md").exists():
        report.append("已有 .collab，未改动：%s" % dst)
    else:
        r = subprocess.run([sys.executable, str(src / "scripts" / "collab.py"), "--collab", str(src),
                            "init", str(proj)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, encoding="utf-8")
        if r.returncode != 0:
            sys.exit("init 失败：\n" + r.stdout)
        fresh = True
        report.append("已装好 .collab：%s" % dst)

    # 通用 kit 放在 root-snippets/；个人 kit 的 template/ 直接把三个 md 放在根上
    snippets = kit / "root-snippets" if (kit / "root-snippets").is_dir() else kit
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        sn = snippets / name
        if not sn.exists():
            continue
        target = proj / name
        text = sn.read_text(encoding="utf-8")
        if not target.exists():
            target.write_text(text, encoding="utf-8")
            report.append("新建 %s" % name)
        else:
            old = target.read_text(encoding="utf-8", errors="replace")
            lack = [m for m in (ADHOC_MARK, DELEGATE_MARK, COORD_MARK) if m not in old]
            if SNIPPET_MARK in old and not lack:
                report.append("%s 已含规则指引，未改动" % name)
            elif SNIPPET_MARK in old:
                # 老项目只缺手动提问登记（3.4.0）、派子任务（3.11.0）或当协调者（3.12.0）那一段，只补缺的段落
                extra = "\n\n".join(p.strip() for p in text.split("\n\n") if any(m in p for m in lack))
                if extra:
                    with target.open("a", encoding="utf-8") as f:
                        f.write(("\n" if old.endswith("\n") else "\n\n") + extra + "\n")
                    report.append("在 %s 末尾补了规则：%s" % (name, "、".join(lack)))
                else:
                    report.append("%s 已含规则指引，未改动" % name)
            else:
                with target.open("a", encoding="utf-8") as f:
                    f.write(("\n" if old.endswith("\n") else "\n\n") + text)
                report.append("在 %s 末尾追加了规则指引" % name)

    lj = dst / "launchers.json"
    if lj.exists():
        report.append("launchers.json 已存在，未改动")
    else:
        cand = [Path(args.launchers)] if args.launchers else []
        cand += [src / "launchers.json", src / "launchers.example.json"]
        for c in cand:
            if c.exists():
                shutil.copyfile(str(c), str(lj))
                report.append("launchers.json 复制自 %s" % c)
                break

    if fresh:
        co = dst / "COORDINATOR.md"
        t = co.read_text(encoding="utf-8")
        t = t.replace("`<协调者ID>`", "`%s`" % args.coordinator_id)
        if args.where:
            t = t.replace("<例如：claude.ai 项目里的云端 Claude / 本地 Codex / 用户本人>", args.where)
        t = t.replace("<YYYY-MM-DD HH:mm +时区>", now_str())
        co.write_text(t, encoding="utf-8")
        report.append("COORDINATOR.md 已填协调者 `%s`" % args.coordinator_id)

    print("\n".join("- " + x for x in report))
    print("\n下一步：协调者填 .collab/PROJECT.md（目标、共同约束、Agent 名册），"
          "跑 `python .collab/scripts/collab.py launch <任务> <ID> --platform <平台> --dry-run` 核对各平台路径，"
          "再用 `python .collab/scripts/collab.py status` 看板。")


if __name__ == "__main__":
    main()
