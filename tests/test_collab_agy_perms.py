"""collab.py 3.8.1 自测：agy 默认放行只读命令（只用标准库）。

运行：python tests/test_collab_agy_perms.py
- 模板 .collab/agy-permissions.json 和 tools/build_agy_permissions.py 生成的一致，不含本机路径；
- 白名单放行只读命令、拒绝写和危险命令（按 agy 的整行匹配，用 Python re 近似 agy 的正则）；
- launchers.example.json 的 antigravity 带 --settings {collab}/agy-permissions.json；
- init 把文件带过去并把 ~/ 换成本机用户目录；launch 在文件缺失或还有 ~/ 规则时警告。
"""
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"
TEMPLATE = REPO / ".collab" / "agy-permissions.json"

spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

bspec = importlib.util.spec_from_file_location("build_agy", REPO / "tools" / "build_agy_permissions.py")
build = importlib.util.module_from_spec(bspec)
bspec.loader.exec_module(build)


def regexes(rules):
    return [re.compile(r[len("command(regex:"):-1]) for r in rules if r.startswith("command(regex:")]


PERMS = json.loads(TEMPLATE.read_text(encoding="utf-8"))["permissions"]
ALLOW, DENY = regexes(PERMS["allow"]), regexes(PERMS["deny"])


def verdict(line):
    if any(rx.fullmatch(line) for rx in DENY):
        return "deny"
    if any(rx.fullmatch(line) for rx in ALLOW):
        return "allow"
    return "ask"


class AgyPermsTest(unittest.TestCase):
    def test_template_matches_builder_and_is_generic(self):
        self.assertEqual(json.loads(TEMPLATE.read_text(encoding="utf-8")), build.PERMS)
        kit = REPO / "skills" / "collab-coordinator" / "kit" / ".collab" / "agy-permissions.json"
        self.assertEqual(kit.read_text(encoding="utf-8"), TEMPLATE.read_text(encoding="utf-8"))
        text = TEMPLATE.read_text(encoding="utf-8")
        for local in ("yunda", "D:/", "C:/", "www27", "D:/ds"):
            self.assertNotIn(local, text)
        self.assertNotIn("curl", text)

    def test_readonly_commands_allowed(self):
        for line in [
            "Get-ChildItem",
            "Get-ChildItem -Recurse -Filter *.md | Select-Object -First 20",
            "Get-ChildItem .collab -Recurse | Where-Object { $_.Name -like '*.md' -and $_.Length -gt 0 } | Sort-Object Name",
            "ls src; Get-Content README.md -TotalCount 40",
            "Get-Content .collab\\TASKS.md | Select-String '进行中'",
            "Select-String -Path *.py -Pattern 'def main'",
            "Test-Path .collab/locks",
            "pwd",
            "git status",
            "git log --oneline -20",
            "git -C sub diff HEAD~1 --stat",
            "git branch -a",
            "git config --get remote.origin.url",
            "python .collab/scripts/collab.py status",
            "python .collab\\scripts\\collab.py runs --since 24h",
            "py .collab/scripts/collab.py related T-001",
            "python .collab/scripts/collab.py discuss show DSC-002",
            "python .collab/scripts/collab.py version --check .collab",
            "python .collab/scripts/collab.py deps --ready",
            "python .collab/scripts/collab.py ask list",
            "python .collab/scripts/collab.py ask show OBJ-T-001-1",
            "python .collab/scripts/collab.py delegate T-003 --as agy --to claude \"写接口（a|b）\" --brief .collab/results/T-003/agy/b.md --scope src",
            "python .collab/scripts/collab.py delegate wait T-003-S1 --timeout 100",
            "python .collab/scripts/collab.py followup M-20260101-01-S1 '再改' --background",
            "python .collab/scripts/collab.py verify T-003-S1",
        ]:
            self.assertEqual(verdict(line), "allow", line)

    def test_writes_and_dangerous_commands_not_allowed(self):
        for line in [
            "Remove-Item foo.txt",
            "Set-Content a.txt 'x'",
            "Get-Content a.txt > b.txt",
            "Get-ChildItem | ForEach-Object { Remove-Item $_ }",
            "Get-ChildItem $(Remove-Item x)",
            "Get-ChildItem | Where-Object { $_.Delete() }",
            "git commit -m x",
            "git push",
            "git checkout main",
            "git branch -D foo",
            "curl.exe -sL https://example.com",
            "python .collab/scripts/collab.py launch T-001 a --platform codex",
            "python .collab/scripts/collab.py discuss say DSC-001 hi",
            "python .collab/scripts/collab.py ask answer Q-001 A",
            "python .collab/scripts/collab.py followup T-001 x",
            "python -c \"print(1)\"",
        ]:
            self.assertNotEqual(verdict(line), "allow", line)
        for line in [
            "Get-Content secrets/key.txt",
            "Get-ChildItem ~/.ssh",
            "Get-Content ~\\.gemini\\settings.json",
            "Get-ChildItem env:",
            "git -c core.pager=calc log",
            "git diff --output=x.patch",
            "git log --ext-diff",
        ]:
            self.assertEqual(verdict(line), "deny", line)

    def test_example_launcher_passes_settings(self):
        for p in (REPO / ".collab" / "launchers.example.json",
                  REPO / "skills" / "collab-coordinator" / "kit" / ".collab" / "launchers.example.json"):
            args = json.loads(p.read_text(encoding="utf-8"))["platforms"]["antigravity"]["args"]
            i = args.index("--settings")
            self.assertEqual(args[i + 1], "{collab}/agy-permissions.json")

    def test_init_copies_and_expands_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(REPO / ".collab"), "init", str(root)],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            p = root / ".collab" / "agy-permissions.json"
            d = json.loads(p.read_text(encoding="utf-8"))["permissions"]
            home = Path.home().as_posix()
            self.assertIn("read_file(%s/.gemini)" % home, d["deny"])
            self.assertIn("read_file(%s/.ssh)" % home, d["deny"])
            self.assertFalse([x for x in d["deny"] if "(~" in x])
            self.assertEqual(d["allow"], PERMS["allow"])
            self.assertEqual(collab.agy_settings_notes(["agy", "-p", "x", "--settings", str(p)]), [])
            self.assertFalse(collab.expand_home_rules(p))     # 再跑一次不变

    def test_launch_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "agy-permissions.json")
            notes = collab.agy_settings_notes(["agy", "--settings", missing, "--mode", "plan"])
            self.assertTrue(notes and "找不到" in notes[0], notes)
            notes = collab.agy_settings_notes(["agy", "--settings", str(TEMPLATE)])
            self.assertTrue(notes and "~/" in notes[0], notes)
            self.assertEqual(collab.agy_settings_notes(["codex", "exec", "-"]), [])


if __name__ == "__main__":
    unittest.main()
