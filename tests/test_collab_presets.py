"""collab.py 3.10.0 自测：成组配置（presets / --preset）。只用标准库。

运行：python tests/test_collab_presets.py
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".collab" / "scripts" / "collab.py"
spec = importlib.util.spec_from_file_location("collab", SCRIPT)
collab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collab)

ARGS = ["-c", "print('ok')", {"if": ["model"], "args": ["-m", "{model}"]}, {"if": ["effort"], "args": ["-e", "{effort}"]}]
CFG = {
    "presets": {"_说明": "x", "strong": {"codex": {"model": "big", "effort": "max"}, "agy": {"model": "carbon-high"}}},
    "accounts": {"team": ["codex-b", "codex"]},
    "platforms": {
        "codex": {"exe": [sys.executable], "args": ARGS, "default_effort": "xhigh"},
        "codex-b": {"extends": "codex"},
        "agy": {"exe": [sys.executable], "args": ARGS, "default_model": "neon-xhigh"},
        "oc": {"exe": [sys.executable], "args": ARGS, "effort_requires_model": True, "default_model": "own", "default_effort": "max"},
        "other": {"exe": [sys.executable], "args": ARGS},
    },
}


class Presets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "proj"
        root.mkdir()
        self.run_cli("init", str(root), collab=REPO / ".collab")
        self.c = root / ".collab"
        self.write(CFG)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, cfg):
        (self.c / "launchers.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def run_cli(self, *args, collab=None, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), "--collab", str(collab or self.c)] + list(args), capture_output=True,
                           text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def plan(self, platform, **kw):
        ns = dict(task="T-X", agent="a", platform=platform, model=None, effort=None, ephemeral=False, write=False,
                  root=None, dry_run=True, timeout=None)
        ns.update(kw)
        p = collab.prepare(self.c, argparse.Namespace(**ns), prompt_override="hi", steer=False)
        return p["model"], p["effort"], p

    def test_order(self):
        self.assertEqual(self.plan("codex")[:2], ("", "xhigh"))
        self.assertEqual(self.plan("agy")[:2], ("neon-xhigh", ""))
        self.assertEqual(self.plan("codex", preset="strong")[:2], ("big", "max"))
        self.assertEqual(self.plan("agy", preset="strong")[:2], ("carbon-high", ""))
        self.assertEqual(self.plan("codex", preset="strong", effort="low")[:2], ("big", "low"))
        self.assertEqual(self.plan("codex", preset="strong", model="m")[:2], ("m", "max"))
        self.assertIn("强度=max（成组配置 strong）", self.plan("codex", preset="strong")[2]["used"])

    def test_accounts_and_missing(self):
        self.assertEqual(self.plan("codex-b", preset="strong")[:2], ("big", "max"))
        self.assertEqual(self.plan("team", preset="strong")[:2], ("big", "max"))
        cfg = collab.load_launchers(self.c)[0]
        self.assertEqual(collab.preset_values(cfg, "strong", "team"), {"model": "big", "effort": "max"})
        m, e, p = self.plan("other", preset="strong")
        self.assertEqual((m, e), ("", ""))
        self.assertTrue(any("没有平台 other" in n for n in p["notes"]))
        with self.assertRaises(SystemExit) as x:
            self.plan("codex", preset="nope")
        self.assertIn("有：strong", str(x.exception))

    def test_effort_follows_model(self):
        self.assertEqual(self.plan("oc")[:2], ("own", "max"))
        self.assertEqual(self.plan("oc", effort="low")[:2], ("own", "low"))
        self.assertEqual(self.plan("oc", model="m")[:2], ("m", ""))
        self.assertEqual(self.plan("oc", model="m", effort="high")[:2], ("m", "high"))
        self.assertEqual(self.plan("oc", preset="strong")[:2], ("own", "max"))

    def test_bad_key(self):
        self.write(dict(CFG, presets={"strong": {"codex": {"modle": "big"}}}))
        with self.assertRaises(SystemExit) as x:
            self.plan("codex", preset="strong")
        self.assertIn("modle", str(x.exception))

    def test_retry(self):
        prev = {"task": "T-X", "agent": "a", "platform": "codex", "model": "old", "effort": "low"}
        base = dict(platform=None, model=None, effort=None, speed=None, readonly=False, timeout=None, idle_timeout=None,
                    background=False, verify=False, wait_lock=0, session=None, dry_run=True, failover=False)
        ns = collab.rerun_args(prev, argparse.Namespace(**base))
        self.assertEqual((ns.model, ns.effort), ("old", "low"))
        ns = collab.rerun_args(prev, argparse.Namespace(preset="strong", **base))
        p = collab.prepare(self.c, ns, prompt_override="hi", steer=False)
        self.assertEqual((p["model"], p["effort"]), ("big", "max"))

    def test_discuss_new(self):
        out = self.run_cli("discuss", "new", "议题", "--members", "x@codex,y@agy,z@other", "--preset", "strong", "--effort", "x=high")
        self.assertIn("没有平台 other", out)
        d = json.loads((self.c / "discuss" / "DSC-001" / "state.json").read_text(encoding="utf-8"))
        got = {m["agent"]: (m.get("model"), m.get("effort")) for m in d["members"]}
        self.assertEqual(got, {"x": ("big", "high"), "y": ("carbon-high", None), "z": (None, None)})
        self.assertEqual(d["summarizer"]["model"], "big")
        self.assertIn("presets 里没有 nope", self.run_cli(
            "discuss", "new", "议题", "--members", "x@codex,y@agy", "--preset", "nope", ok=False))
        self.assertFalse((self.c / "discuss" / "DSC-002").exists())

    def test_list(self):
        out = self.run_cli("presets")
        self.assertIn("- agy：neon-xhigh", out)
        self.assertIn("## --preset strong", out)
        self.assertIn("- codex：big、强度 max", out)


if __name__ == "__main__":
    unittest.main()
