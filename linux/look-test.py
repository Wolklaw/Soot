#!/usr/bin/env python3
"""Tests that Soot follows SparkOS's look settings on Linux.

    python3 linux/look-test.py --css-only
    python3 linux/look-test.py [--soot /usr/bin/soot]
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PORT = 2828

CHROME_PALETTE = {
    "--wn-bg", "--wn-panel", "--wn-panel-2", "--wn-hover",
    "--wn-line", "--wn-line-2", "--wn-text", "--wn-muted", "--wn-dim",
    "--wn-accent", "--wn-on-accent", "--wn-pink", "--ch-a", "--ch-b",
}
CHROME_ALLOWED = CHROME_PALETTE | {"--wn-accent-hover", "--wn-accent-active"}

HUB_PALETTE = {
    "--bg", "--panel", "--panel-2", "--hover",
    "--line", "--line-2", "--text", "--muted", "--dim",
    "--accent", "--on-accent", "--pink", "--gold", "--ch-a", "--ch-b",
}
HUB_ALLOWED = HUB_PALETTE | {"--accent-hover"}

CSS_FILES = [
    ("config/chrome/userChrome.css", CHROME_PALETTE, CHROME_ALLOWED),
    ("config/chrome/userContent.css", CHROME_PALETTE, CHROME_ALLOWED),
    ("app/content/hub.css", HUB_PALETTE, HUB_ALLOWED),
    ("app/content/glitch-kit.css", set(), set()),
]

HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def strip_comments(text):
    def repl(m):
        return "".join("\n" if c == "\n" else " " for c in m.group(0))
    return re.sub(r"/\*.*?\*/", repl, text, flags=re.S)


def check_css():
    errors = []
    for rel, required, allowed in CSS_FILES:
        path = os.path.join(ROOT, rel)
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        text = strip_comments(raw)
        seen_palette = {}

        i = 0
        n = len(text)
        block_stack = []
        seg_start = 0

        def line_no(pos):
            return text.count("\n", 0, pos) + 1

        def scan_non_root(chunk, offset):
            for m in HEX_RE.finditer(chunk):
                ln = line_no(offset + m.start())
                line = raw.splitlines()[ln - 1].strip()
                errors.append(f"{rel}:{ln}: hard-coded colour {m.group(0)} in: {line}")

        def scan_root_body(body, offset):
            pos = 0
            for decl in body.split(";"):
                d_start = offset + pos
                pos += len(decl) + 1
                stripped = decl.strip()
                if not stripped:
                    continue
                if ":" in stripped:
                    prop = stripped.split(":", 1)[0].strip()
                else:
                    prop = ""
                if prop in allowed:
                    seen_palette[prop] = seen_palette.get(prop, 0) + 1
                    continue
                for m in HEX_RE.finditer(decl):
                    ln = line_no(d_start + m.start())
                    line = raw.splitlines()[ln - 1].strip()
                    errors.append(f"{rel}:{ln}: hard-coded colour {m.group(0)} in: {line}")

        while i < n:
            ch = text[i]
            if ch == "{":
                header = text[seg_start:i].strip()
                if ";" in header:
                    header = header.rsplit(";", 1)[-1].strip()
                if header.startswith("@"):
                    kind = "at"
                elif header == ":root":
                    kind = "root"
                else:
                    kind = "other"
                block_stack.append((kind, i + 1))
                seg_start = i + 1
            elif ch == "}":
                kind, body_start = block_stack.pop()
                if kind == "root":
                    scan_root_body(text[body_start:i], body_start)
                elif kind == "other":
                    scan_non_root(text[seg_start:i], seg_start)
                seg_start = i + 1
            i += 1

        missing = sorted(required - set(seen_palette))
        if missing:
            errors.append(f"{rel}: missing palette variables in :root: {', '.join(missing)}")
        dups = sorted(k for k, v in seen_palette.items() if v > 1)
        if dups:
            errors.append(f"{rel}: palette variables declared more than once: {', '.join(dups)}")

    if errors:
        for e in errors:
            print("FAIL", e)
        raise SystemExit(f"css-only check FAILED ({len(errors)} issue(s))")
    print("ok   css-only: all colours come from palette variables")


class Marionette:
    def __init__(self, port, timeout):
        deadline = time.time() + timeout
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                break
            except OSError:
                if time.time() > deadline:
                    raise SystemExit("look test: the engine never opened its Marionette port")
                time.sleep(0.5)
        self.sock.settimeout(120)
        self.buf = b""
        self.id = 0
        self.read()

    def read(self):
        while b":" not in self.buf:
            self.buf += self._recv()
        length, _, rest = self.buf.partition(b":")
        need = int(length)
        while len(rest) < need:
            rest += self._recv()
        self.buf = rest[need:]
        return json.loads(rest[:need])

    def _recv(self):
        data = self.sock.recv(65536)
        if not data:
            raise SystemExit("look test: the engine closed the connection")
        return data

    def call(self, name, params=None):
        self.id += 1
        body = json.dumps([0, self.id, name, params or {}])
        self.sock.sendall(("%d:%s" % (len(body.encode()), body)).encode())
        _, _, error, result = self.read()
        if error:
            raise SystemExit("look test: %s failed: %s" % (name, json.dumps(error)[:600]))
        return result

    def chrome_eval(self, script, args=None):
        self.call("Marionette:SetContext", {"value": "chrome"})
        res = self.call("WebDriver:ExecuteAsyncScript", {
            "script": script,
            "args": args or [],
            "sandbox": "system",
            "newSandbox": True,
            "scriptTimeout": 30000,
        })
        return res["value"] if isinstance(res, dict) and "value" in res else res


def write_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


LOOK_STATE_JS = r"""
const done = arguments[arguments.length - 1];
const mod = ChromeUtils.importESModule("resource://soot/boot.sys.mjs");
if (!mod.Look) {
  done({ error: "Look export missing" });
} else {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  done({
    applied: [...mod.Look.applied],
    current: mod.Look.current,
    themePref: Services.prefs.getStringPref("soot.look.theme", ""),
    calmPref: Services.prefs.getBoolPref("soot.look.calm", false),
    motionPref: Services.prefs.getBoolPref("soot.look.motion", false),
    calmAttr: win ? win.document.documentElement.hasAttribute("soot-look-calm") : null,
  });
}
"""


def wait_for(m, pred, timeout=3.5, label="condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = m.chrome_eval(LOOK_STATE_JS)
        if last.get("error"):
            raise AssertionError(f"{label}: {last['error']}")
        if pred(last):
            return last
        time.sleep(0.2)
    raise AssertionError(f"{label}: timed out (last={last})")


def run_browser_tests(soot_bin):
    work = tempfile.mkdtemp(prefix="soot-look-")
    home = os.path.join(work, "home")
    xdg = os.path.join(work, "xdg")
    os.makedirs(home)
    os.makedirs(xdg)
    # Intentionally do NOT create xdg/spark yet so we test folder creation after startup.
    spark_dir = os.path.join(xdg, "spark")
    cfg_path = os.path.join(spark_dir, "appearance.json")

    env = dict(
        os.environ,
        SOOT_PROFILE=os.path.join(work, "profile"),
        HOME=home,
        XDG_CONFIG_HOME=xdg,
        XDG_RUNTIME_DIR=home,
        MOZ_REMOTE_ALLOW_SYSTEM_ACCESS="1",
    )
    log = open(os.path.join(work, "engine.log"), "w+")
    proc = subprocess.Popen(
        [soot_bin, "--headless", "--no-remote", "-marionette", "-remote-allow-system-access"],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    failed = []

    def check(name, fn):
        try:
            fn()
            print(f"ok   {name}")
        except Exception as e:
            print(f"FAIL {name}: {e}")
            failed.append(name)

    try:
        m = Marionette(PORT, timeout=90)
        m.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})

        # 1. No file (and spark/ dir does not exist yet)
        def test_initial():
            s = m.chrome_eval(LOOK_STATE_JS)
            if s.get("error"):
                raise AssertionError(s["error"])
            assert s["applied"] == [], f"expected [], got {s['applied']}"
            assert s["calmPref"] is False, f"expected calmPref False, got {s['calmPref']}"
            assert s["motionPref"] is False, f"expected motionPref False, got {s['motionPref']}"
            assert s["calmAttr"] is False, f"expected calmAttr False, got {s['calmAttr']}"

        check("initial_no_file", test_initial)

        # 2. Folder appears after start + atomic rename write {"theme":"light"}
        def test_light_atomic():
            write_atomic(cfg_path, json.dumps({"theme": "light"}))
            s = wait_for(m, lambda x: x["applied"] == ["light"], timeout=3.5, label="light")
            assert s["themePref"] == "light", s
            assert s["calmPref"] is False, s

        check("folder_created_and_light_atomic", test_light_atomic)

        # 3. Half-written JSON keeps last good look
        def test_invalid_json_keeps_last():
            write_atomic(cfg_path, '{"theme":')
            time.sleep(2.2)
            s = m.chrome_eval(LOOK_STATE_JS)
            assert s["applied"] == ["light"], f"expected ['light'], got {s['applied']}"

        check("invalid_json_keeps_last", test_invalid_json_keeps_last)

        # 4. Light + glitch off + animations off
        def test_light_calm_motion():
            write_atomic(cfg_path, json.dumps({"theme": "light", "glitch": False, "animations": False}))
            s = wait_for(m, lambda x: x["applied"] == ["light", "calm", "motion"], timeout=3.5, label="light+calm+motion")
            assert s["calmPref"] is True, s
            assert s["motionPref"] is True, s
            assert s["calmAttr"] is True, s

        check("light_calm_motion", test_light_calm_motion)

        # 5. High contrast light (always calm)
        def test_hc_light():
            write_atomic(cfg_path, json.dumps({"high_contrast": True, "theme": "light"}))
            s = wait_for(m, lambda x: x["applied"] == ["hc-light", "calm"], timeout=3.5, label="hc-light")
            assert s["calmPref"] is True, s
            assert s["motionPref"] is False, s
            assert s["calmAttr"] is True, s

        check("hc_light", test_hc_light)

        # 6. High contrast dark (always calm)
        def test_hc_dark():
            write_atomic(cfg_path, json.dumps({"high_contrast": True, "theme": "dark"}))
            s = wait_for(m, lambda x: x["applied"] == ["hc-dark", "calm"], timeout=3.5, label="hc-dark")
            assert s["calmPref"] is True, s

        check("hc_dark", test_hc_dark)

        # 7. Delete file -> back to defaults []
        def test_delete_file():
            os.remove(cfg_path)
            s = wait_for(m, lambda x: x["applied"] == [], timeout=3.5, label="deleted")
            assert s["themePref"] == "dark", s
            assert s["calmPref"] is False, s
            assert s["motionPref"] is False, s
            assert s["calmAttr"] is False, s

        check("delete_resets_default", test_delete_file)

        try:
            m.call("Marionette:Quit", {"flags": ["eForceQuit"]})
        except (SystemExit, OSError):
            pass
    finally:
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.seek(0)
        tail = log.read()[-3000:]
        log.close()

    if failed:
        print("\nengine log (tail):\n" + tail)
        raise SystemExit("look test FAILED: " + ", ".join(failed))
    shutil.rmtree(work, ignore_errors=True)
    print("\nlook test passed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--css-only", action="store_true", help="only check CSS files for hard-coded colours")
    ap.add_argument("--soot", default=shutil.which("soot") or "/usr/bin/soot")
    opts = ap.parse_args()

    check_css()
    if opts.css_only:
        return
    run_browser_tests(opts.soot)


if __name__ == "__main__":
    main()
