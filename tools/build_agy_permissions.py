"""生成 kit 模板里的 .collab/agy-permissions.json（通用版，不含本机路径）。

用法：python tools/build_agy_permissions.py [输出文件]（默认 .collab/agy-permissions.json，
同时写一份到 skills/collab-coordinator/kit/.collab/）。

规则来自 D:\\ds 实测过的 v4 白名单（YDG：「只读的都应该放行」「默认所有 agent 都是可以读的」）：
- allow：只读的文件/搜索命令（可接过滤管道、用 ; 串联）、只读 git、collab.py 的只读子命令。
- deny：读写 secrets、读 ~/.gemini ~/.ssh、写 checks / scripts / launchers.json / 白名单本身；
  命令里带凭证类字样或 PowerShell 非文件驱动器的一律拒；git 配置注入、写文件、调外部程序的拒。
- 不放行 curl 等联网命令，要的项目自己加。

agy 规则里的相对路径按工作区根目录算（官方文档），所以 secrets、.collab/... 写相对路径就行；
~ 不展开，模板里写 ~/.gemini 这类，collab.py init 安装时换成本机用户目录的绝对路径。
agy 在 Windows 上 command 规则默认整行精确匹配（1.5.8+），所以白名单用 regex: 写整行。
"""
import json
import sys
from pathlib import Path

# 参数：普通字符不许 ; | & 重定向 反引号 $ 括号 花括号 引号 换行；可以有单引号串（字面量）和不含 $ ` 的双引号串（里面可有 | ;）
ARG = r"""([^;|&<>`$(){}'"\r\n]|"[^"$`\r\n]*"|'[^'\r\n]*')*"""
# Where-Object 的脚本块只许「属性 比较运算符 字面量」，用 -and/-or 连接：不能调方法（不许括号）、不能跑命令
LIT = r"""('[^'\r\n]*'|"[^"$`\r\n]*"|[\w.\\:/*-]+)"""
COND = r"((-not\s+|!)?[$]_[.]\w+([.]\w+)*(\s+-[cin]?(not)?(match|like|eq|ne|gt|lt|ge|le|contains|in)\s+%s)?)" % LIT
WHERE_SB = r"Where-Object\s*[{]\s*%s(\s+-(and|or)\s+%s)*\s*[}]" % (COND, COND)
FMT = ("Select-Object", "Where-Object", "Sort-Object", "Format-Table", "Format-List", "Measure-Object", "Select-String")
PIPES = r"(\s*[|]\s*((%s)(\s%s)?|%s))*" % ("|".join(FMT), ARG, WHERE_SB)


def cmd(name, args=None):
    """一条只读命令：命令名、参数，后面可以接过滤管道。"""
    return r"(%s)(%s)?%s" % (name, args or r"\s" + ARG, PIPES)


TOK = r"""("[^"$`\r\n]*"|'[^'\r\n]*'|[^\s;|&<>`$(){}'"]+)"""          # 一个参数（路径、提交号……）
GIT_PRE = r"git(\.exe)?(\s+(-C\s+%s|--no-pager|-P|--no-optional-locks))*" % TOK
GIT_SUB = "|".join([
    r"(status|log|diff|show|rev-parse|ls-files|ls-tree|blame|grep|describe|shortlog)(\s%s)?" % ARG,
    r"branch(\s+(-a|-r|-v|-vv|--all|--remotes|--list|--verbose|--show-current|--no-color|--color))*",
    r"remote(\s+(-v|--verbose))?",
    r"config(\s+(--get|--get-all|--get-regexp|--list|-l|--show-origin|--show-scope|--global|--local|--system|--name-only|-z|--null))+(\s+[\w.*-]+)?",
    r"cat-file\s+-[pts]\s+%s" % TOK,
    r"stash\s+list",
])
GIT = r"%s\s+(%s)%s" % (GIT_PRE, GIT_SUB, PIPES)

SEG = "(%s)" % "|".join([
    cmd("Get-ChildItem|gci|ls|dir"),
    cmd("Get-Content|gc|cat|type"),
    cmd("Select-String|sls"),
    cmd("Test-Path"),
    cmd("Get-Item|gi"),
    cmd("Get-ItemProperty|gp"),
    cmd("Get-FileHash"),
    cmd("Resolve-Path|rvpa"),
    cmd("Split-Path"),
    cmd("Join-Path"),
    cmd("Get-Location|pwd|gl", r"\s*"),
    GIT,
])
# collab.py 的只读子命令（verify 只跑协调者写的验收合约，合约目录不许 agy 写）
COLLAB_ARG = r"""( [^;|&<>`$(){}\r\n]*)?"""
COLLAB = (r"(python|python3|py)(\.exe)? [.]collab[/\\]scripts[/\\]collab[.]py "
          r"(status|access|runs%s|related%s|deps%s|verify (T-[0-9]+|M-[0-9]+-[0-9]+)(-S[0-9]+)?|version( --check( [^ ;|&<>`$]+)?)?|discuss (show|list)( DSC-[0-9]+| --all)?|"
          r"ask (list|show)( (Q|OBJ|DSC)-[A-Za-z0-9-]+| --all)?)\s*"
          % (COLLAB_ARG, COLLAB_ARG, COLLAB_ARG))
# 3.11.0：agy 当负责人时派子任务、等结果、验收收尾。权限由 collab.py 卡住：不能高于 agy 自己这次运行的权限；续跑、追加、插话、中止只放行子任务编号
SUBID = r"(T-[0-9]+|M-[0-9]+-[0-9]+)-S[0-9]+"
DELEGATE = (r"(python|python3|py)(\.exe)? [.]collab[/\\]scripts[/\\]collab[.]py "
            r"(delegate(\s%s)?|(followup|steer|retry|abort) %s([\w-]*)(\s%s)?|(adhoc (new|note|done|list|handover)|coord( (status|check))?|task (new|set))(\s%s)?)\s*" % (ARG, SUBID, ARG, ARG))

PERMS = {
    "permissions": {
        "allow": [
            "command(regex:(?i)\\s*%s(\\s*;\\s*%s)*\\s*)" % (SEG, SEG),
            "command(regex:%s)" % COLLAB,
            "command(regex:%s)" % DELEGATE,
        ],
        "deny": [
            "read_file(secrets)",
            "write_file(secrets)",
            "read_file(~/.gemini)",
            "read_file(~/.ssh)",
            "write_file(.collab/checks)",
            "write_file(.collab/agy-permissions.json)",
            "write_file(.collab/launchers.json)",
            "write_file(.collab/scripts)",
            "write_file(.collab/runs)",
            "write_file(.collab/TASKS-sub.md)",
            "write_file(.collab/COORDINATOR-LOG.md)",
            # 敏感目录、凭证类字样，或 PowerShell 的非文件驱动器（环境变量、注册表、证书……）：一律拒，allow 再宽也不行
            r"command(regex:(?i).*(secrets|[.]gemini|[.]ssh|credential|oauth|token).*)",
            r"command(regex:(?i).*(^|[ '\x22,])(env|variable|function|alias|cert|hklm|hkcu|registry|wsman)::?.*)",
            # git：配置注入（-c 可以把 pager / diff 程序换成任意命令）、写文件、调外部程序
            # （这条区分大小写：-C <路径> 是合法的，-c 才是配置注入）
            r"command(regex:.*\b[Gg][Ii][Tt](\.[Ee][Xx][Ee])?\s(.*\s)?(-c|--config-env|--exec-path)[\s=].*)",
            r"command(regex:(?i).*\bgit\b.*(--output|--ext-diff|--open-files-in-pager|\s-O|--exec|difftool|mergetool|--textconv).*)",
        ],
    }
}


def main():
    root = Path(__file__).resolve().parent.parent
    outs = [Path(sys.argv[1])] if len(sys.argv) > 1 else [
        root / ".collab" / "agy-permissions.json",
        root / "skills" / "collab-coordinator" / "kit" / ".collab" / "agy-permissions.json"]
    text = json.dumps(PERMS, ensure_ascii=False, indent=2) + "\n"
    for o in outs:
        o.write_text(text, encoding="utf-8", newline="\n")
        print("写入", o)


if __name__ == "__main__":
    main()
