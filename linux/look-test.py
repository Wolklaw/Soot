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


DECL_RE = re.compile(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6}|transparent)\s*!important")

# Surfaces text sits on, and what must contrast with them (WCAG 1.4.3 text, 1.4.11 UI borders).
SURFACE_VARS = ["--wn-bg", "--wn-panel", "--wn-panel-2", "--wn-hover"]
TEXT_VARS = ["--wn-text", "--wn-muted", "--wn-dim", "--wn-accent", "--wn-pink", "--gold"]
BORDER_VARS = ["--wn-line-2"]


def _luminance(hex_colour):
    h = hex_colour.lstrip("#")
    chans = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        chans.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * chans[0] + 0.7152 * chans[1] + 0.0722 * chans[2]


def _contrast(a, b):
    la, lb = sorted([_luminance(a), _luminance(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def check_sheets():
    """The look sheets are the output of linux/look_sheets.py (palettes.py), and they pass contrast."""
    sys.path.insert(0, os.path.join(ROOT, "linux"))
    import look_sheets
    errors = []
    for name, text in look_sheets.render().items():
        path = os.path.join(ROOT, "app", "content", "look", name)
        try:
            with open(path, encoding="utf-8") as f:
                disk = f.read()
        except OSError:
            errors.append(f"app/content/look/{name}: missing")
            continue
        if disk != text:
            errors.append(f"app/content/look/{name}: differs from linux/look_sheets.py output "
                          f"(run: python3 linux/look_sheets.py)")
            continue
        vals = {m.group(1): m.group(2) for m in DECL_RE.finditer(disk)}
        for var in SURFACE_VARS + TEXT_VARS + BORDER_VARS:
            if var not in vals:
                errors.append(f"{name}: {var} not set")
        if any(v not in vals for v in SURFACE_VARS + TEXT_VARS + BORDER_VARS):
            continue
        for surf in SURFACE_VARS:
            for tv in TEXT_VARS:
                r = _contrast(vals[tv], vals[surf])
                if r < 4.5:
                    errors.append(f"{name}: {tv} {vals[tv]} on {surf} {vals[surf]} is {r:.2f}:1 (needs 4.5)")
            for bv in BORDER_VARS:
                r = _contrast(vals[bv], vals[surf])
                if r < 3.0:
                    errors.append(f"{name}: {bv} {vals[bv]} on {surf} {vals[surf]} is {r:.2f}:1 (needs 3)")
        for acc in ("--wn-accent", "--wn-accent-hover"):
            r = _contrast(vals["--wn-on-accent"], vals[acc])
            if r < 4.5:
                errors.append(f"{name}: --wn-on-accent {vals['--wn-on-accent']} on {acc} "
                              f"{vals[acc]} is {r:.2f}:1 (needs 4.5)")
        pal = {"dark.css": look_sheets.P.DARK, "light.css": look_sheets.P.LIGHT,
               "hc-dark.css": look_sheets.P.DARK_HC, "hc-light.css": look_sheets.P.LIGHT_HC}[name]
        if vals["--wn-on-accent"] != pal["ON_ACCENT"].lower():
            errors.append(f"{name}: --wn-on-accent must be palettes.py ON_ACCENT {pal['ON_ACCENT']}")
    if errors:
        for e in errors:
            print("FAIL", e)
        raise SystemExit(f"sheet check FAILED ({len(errors)} issue(s))")
    print("ok   sheets: match linux/palettes.py and pass contrast (text 4.5:1, borders 3:1)")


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
    glitchPref: Services.prefs.getBoolPref("soot.look.glitch", true),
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

        # 3b. a folder Soot cannot read (not missing) keeps the last good look
        def test_unreadable_keeps_last():
            os.chmod(spark_dir, 0)
            try:
                time.sleep(2.5)
                wait_for(m, lambda x: x["applied"] == ["light"], timeout=1.0, label="unreadable-keeps")
            finally:
                os.chmod(spark_dir, 0o755)

        check("unreadable_keeps_last", test_unreadable_keeps_last)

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

        # 6b. SparkOS Dark with glitch on still registers dark.css (from palettes.py DARK)
        def test_dark_registered():
            write_atomic(cfg_path, json.dumps({"theme": "dark"}))
            wait_for(m, lambda x: x["applied"] == ["dark"], timeout=3.5, label="dark")
            accent = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
done(win.getComputedStyle(win.document.documentElement).getPropertyValue("--wn-accent-hover").trim());
""")
            assert accent == "#8cf5e2", f"expected palettes.py DARK accent hover #8cf5e2, got {accent}"

        check("dark_registered", test_dark_registered)

        # 6c. soot.look.* are published on the default branch, never saved as the person's own values
        def test_look_prefs_default_branch():
            write_atomic(cfg_path, json.dumps({"theme": "light", "glitch": False}))
            wait_for(m, lambda x: x["applied"] == ["light", "calm"], timeout=3.5, label="light-calm-prefs")
            user_set = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
done(["theme", "glitch", "calm", "motion"].map(n => Services.prefs.prefHasUserValue("soot.look." + n)));
""")
            assert user_set == [False, False, False, False], f"soot.look.* saved as user values: {user_set}"

        check("look_prefs_default_branch", test_look_prefs_default_branch)

        # 7. Delete file -> back to defaults []
        def test_delete_file():
            os.remove(cfg_path)
            s = wait_for(m, lambda x: x["applied"] == [], timeout=3.5, label="deleted")
            assert s["themePref"] == "dark", s
            assert s["calmPref"] is False, s
            assert s["motionPref"] is False, s
            assert s["calmAttr"] is False, s

        check("delete_resets_default", test_delete_file)

        # ---- Task 3 live style tests ----

        # 8. Light: chrome --wn-bg, new tab about:vault --bg, new window --wn-bg
        def test_light_styles():
            write_atomic(cfg_path, json.dumps({"theme": "light"}))
            wait_for(m, lambda x: x["applied"] == ["light"], timeout=3.5, label="light-styles")
            res = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
(async () => {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  const chromeBg = win.getComputedStyle(win.document.documentElement).getPropertyValue("--wn-bg").trim();

  // Open about:vault in a new tab and wait for load
  const tab = win.gBrowser.addTrustedTab("about:vault");
  win.gBrowser.selectedTab = tab;
  await new Promise(resolve => {
    const b = tab.linkedBrowser;
    const check = () => {
      if (b.contentDocument && b.contentDocument.readyState === "complete" && b.currentURI.spec.startsWith("about:vault")) {
        resolve();
        return true;
      }
      return false;
    };
    if (check()) return;
    b.addEventListener("load", () => { if (check()) {} }, { capture: true, once: true });
    const timer = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
    const poll = () => { if (!check()) timer.setTimeout(poll, 50); };
    timer.setTimeout(poll, 50);
  });
  const vaultDoc = tab.linkedBrowser.contentDocument;
  const vaultBg = vaultDoc.defaultView.getComputedStyle(vaultDoc.documentElement).getPropertyValue("--bg").trim();

  // Open a new browser window after the look changed
  const newWin = win.OpenBrowserWindow();
  await new Promise(resolve => {
    const obs = subject => {
      if (subject !== newWin) return;
      Services.obs.removeObserver(obs, "browser-delayed-startup-finished");
      resolve();
    };
    Services.obs.addObserver(obs, "browser-delayed-startup-finished");
  });
  const newWinBg = newWin.getComputedStyle(newWin.document.documentElement).getPropertyValue("--wn-bg").trim();
  newWin.close();

  done({ chromeBg, vaultBg, newWinBg });
})();
""")
            assert res["chromeBg"] == "#f3f5f7", f"chrome --wn-bg: {res}"
            assert res["vaultBg"] == "#f3f5f7", f"about:vault --bg: {res}"
            assert res["newWinBg"] == "#f3f5f7", f"new window --wn-bg: {res}"

        check("light_chrome_vault_newwindow", test_light_styles)

        # 9. Calm: --ch-a transparent in chrome and about:vault, urlbar box-shadow none on focus, no tab-switch animation
        def test_calm_styles():
            write_atomic(cfg_path, json.dumps({"theme": "light", "glitch": False}))
            wait_for(m, lambda x: x["applied"] == ["light", "calm"], timeout=3.5, label="calm-styles")
            res = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
(async () => {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  const chromeChA = win.getComputedStyle(win.document.documentElement).getPropertyValue("--ch-a").trim();

  // Ensure an about:vault tab is open and check its --ch-a
  let vaultTab = Array.from(win.gBrowser.tabs).find(t => t.linkedBrowser.currentURI.spec.startsWith("about:vault"));
  if (!vaultTab) {
    vaultTab = win.gBrowser.addTrustedTab("about:vault");
  }
  const vaultDoc = vaultTab.linkedBrowser.contentDocument;
  const vaultChA = vaultDoc.defaultView.getComputedStyle(vaultDoc.documentElement).getPropertyValue("--ch-a").trim();

  // Focus URL bar and check .urlbar-background box-shadow
  const urlbar = win.document.getElementById("urlbar");
  const hadFocused = urlbar.hasAttribute("focused");
  urlbar.setAttribute("focused", "true");
  const urlbarBg = urlbar.querySelector(".urlbar-background");
  const urlbarShadow = win.getComputedStyle(urlbarBg).boxShadow;
  if (!hadFocused) urlbar.removeAttribute("focused");

  // Switch tabs and check selected tab label animations
  const otherTab = win.gBrowser.tabs.find(t => t !== vaultTab) || win.gBrowser.addTrustedTab("about:blank");
  win.gBrowser.selectedTab = otherTab;
  win.gBrowser.selectedTab = vaultTab;
  const label = vaultTab.querySelector(".tab-label");
  const animName = win.getComputedStyle(label).animationName;
  const anims = label.getAnimations().map(a => a.animationName);

  done({ chromeChA, vaultChA, urlbarShadow, animName, anims });
})();
""")
            assert res["chromeChA"] == "transparent", f"chrome --ch-a: {res}"
            assert res["vaultChA"] == "transparent", f"about:vault --ch-a: {res}"
            assert res["urlbarShadow"] == "none", f"urlbar box-shadow: {res}"
            assert res["animName"] == "none", f"expected animationName 'none', got: {res}"
            assert res["anims"] == [], f"expected no animations on tab switch, got: {res}"

        check("calm_no_slip_no_anim", test_calm_styles)

        # 10. No leak: website defining --bg and --ch-a is untouched in Light + calm
        def test_no_leak_website():
            # Light + calm is already active from test_calm_styles
            data_url = "data:text/html,<style>:root{--bg:%23ff0000;--ch-a:%2300ff00}</style><body style='background:var(--bg)'>x"
            m.call("Marionette:SetContext", {"value": "content"})
            m.call("WebDriver:Navigate", {"url": data_url})
            res = m.call("WebDriver:ExecuteScript", {
                "script": """
                  const cs = getComputedStyle(document.documentElement);
                  const bg = getComputedStyle(document.body).backgroundColor;
                  return { bg, chA: cs.getPropertyValue('--ch-a').trim() };
                """,
                "args": [],
            })
            val = res["value"] if isinstance(res, dict) and "value" in res else res
            assert val["bg"] == "rgb(255, 0, 0)", f"website body bg leaked: {val}"
            assert val["chA"] == "#00ff00", f"website --ch-a leaked: {val}"

        check("no_leak_website", test_no_leak_website)

        # 11. High contrast Light and High contrast Dark
        def test_hc_styles():
            write_atomic(cfg_path, json.dumps({"high_contrast": True, "theme": "light"}))
            wait_for(m, lambda x: x["applied"] == ["hc-light", "calm"], timeout=3.5, label="hc-light-styles")
            light_vals = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const cs = win.getComputedStyle(win.document.documentElement);
done({
  bg: cs.getPropertyValue("--wn-bg").trim(),
  text: cs.getPropertyValue("--wn-text").trim(),
  accent: cs.getPropertyValue("--wn-accent").trim(),
});
""")
            assert light_vals["text"] == "#000000", f"hc-light text: {light_vals}"
            assert light_vals["bg"] == "#ffffff", f"hc-light bg: {light_vals}"
            assert light_vals["accent"] == "#004d42", f"hc-light accent: {light_vals}"

            write_atomic(cfg_path, json.dumps({"high_contrast": True, "theme": "dark"}))
            wait_for(m, lambda x: x["applied"] == ["hc-dark", "calm"], timeout=3.5, label="hc-dark-styles")
            dark_vals = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const cs = win.getComputedStyle(win.document.documentElement);
done({
  bg: cs.getPropertyValue("--wn-bg").trim(),
  text: cs.getPropertyValue("--wn-text").trim(),
  accent: cs.getPropertyValue("--wn-accent").trim(),
});
""")
            assert dark_vals["text"] == "#ffffff", f"hc-dark text: {dark_vals}"
            assert dark_vals["bg"] == "#000000", f"hc-dark bg: {dark_vals}"
            assert dark_vals["accent"] == "#7ff7e3", f"hc-dark accent: {dark_vals}"

        check("hc_light_and_dark_styles", test_hc_styles)

        # 12. Person turned EFFECTS off (soot.effects.ui = false): stays off with no file AND with glitch:true
        def test_effects_off_preserved():
            if os.path.exists(cfg_path):
                os.remove(cfg_path)
            wait_for(m, lambda x: x["applied"] == [], timeout=3.5, label="effects-no-file")
            anims_no_file = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
Services.prefs.setBoolPref("soot.effects.ui", false);
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tabs = win.gBrowser.tabs;
const t0 = tabs[0], t1 = tabs[1] || win.gBrowser.addTrustedTab("about:blank");
win.gBrowser.selectedTab = t0;
win.gBrowser.selectedTab = t1;
const label1 = t1.querySelector(".tab-label");
done({
  hasFx: win.document.documentElement.hasAttribute("soot-fx"),
  animName: win.getComputedStyle(label1).animationName,
  anims: label1.getAnimations().map(a => a.animationName),
});
""")
            assert anims_no_file["hasFx"] is False, anims_no_file
            assert anims_no_file["animName"] == "none", anims_no_file
            assert anims_no_file["anims"] == [], anims_no_file

            write_atomic(cfg_path, json.dumps({"glitch": True}))
            time.sleep(1.5)
            anims_glitch_on = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tabs = win.gBrowser.tabs;
const t0 = tabs[0], t1 = tabs[1];
win.gBrowser.selectedTab = t1;
win.gBrowser.selectedTab = t0;
const label0 = t0.querySelector(".tab-label");
const res = {
  pref: Services.prefs.getBoolPref("soot.effects.ui", true),
  hasFx: win.document.documentElement.hasAttribute("soot-fx"),
  animName: win.getComputedStyle(label0).animationName,
  anims: label0.getAnimations().map(a => a.animationName),
};
Services.prefs.setBoolPref("soot.effects.ui", true);
done(res);
""")
            assert anims_glitch_on["pref"] is False, anims_glitch_on
            assert anims_glitch_on["hasFx"] is False, anims_glitch_on
            assert anims_glitch_on["animName"] == "none", anims_glitch_on
            assert anims_glitch_on["anims"] == [], anims_glitch_on

        check("effects_off_preserved", test_effects_off_preserved)

        # 13. about:effects shows the SparkOS glitch-off note live when calm, hides it when glitch is back on
        def test_effects_page_note():
            write_atomic(cfg_path, json.dumps({"glitch": False}))
            wait_for(m, lambda x: x["applied"] == ["dark", "calm"], timeout=3.5, label="effects-note-calm")
            s = m.chrome_eval("const done = arguments[arguments.length - 1];\n"
                              "done({ glitch: Services.prefs.getBoolPref('soot.look.glitch', true) });")
            assert s["glitch"] is False, f"expected soot.look.glitch false: {s}"
            shown = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
(async () => {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  const tab = win.gBrowser.addTrustedTab("about:effects");
  win.gBrowser.selectedTab = tab;
  await new Promise(resolve => {
    const b = tab.linkedBrowser;
    const check = () => {
      if (b.contentDocument && b.contentDocument.readyState === "complete"
          && b.currentURI.spec.startsWith("about:effects")
          && b.contentDocument.getElementById("fx-look-note")) {
        resolve();
        return true;
      }
      return false;
    };
    if (check()) return;
    const timer = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
    const poll = () => { if (!check()) timer.setTimeout(poll, 50); };
    timer.setTimeout(poll, 50);
  });
  const note = tab.linkedBrowser.contentDocument.getElementById("fx-look-note");
  done({ hidden: note.hidden, text: note.textContent });
})();
""")
            assert shown["hidden"] is False, f"expected fx-look-note visible: {shown}"
            assert "SparkOS's Glitch switch is off" in shown["text"], shown

            write_atomic(cfg_path, json.dumps({"glitch": True}))
            wait_for(m, lambda x: x["applied"] == ["dark"], timeout=3.5, label="effects-note-on")
            hidden_now = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = Array.from(win.gBrowser.tabs).find(t => t.linkedBrowser.currentURI.spec.startsWith("about:effects"));
const note = tab.linkedBrowser.contentDocument.getElementById("fx-look-note");
done({ hidden: note.hidden });
""")
            assert hidden_now["hidden"] is True, f"expected fx-look-note hidden after glitch=true: {hidden_now}"

            # high contrast turns slip off too, but the glitch switch is on: no note, the person's switches stand
            write_atomic(cfg_path, json.dumps({"high_contrast": True, "glitch": True}))
            wait_for(m, lambda x: x["applied"] == ["hc-dark", "calm"], timeout=3.5, label="hc-glitch-on")
            hc_note = m.chrome_eval(r"""
const done = arguments[arguments.length - 1];
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tab = Array.from(win.gBrowser.tabs).find(t => t.linkedBrowser.currentURI.spec.startsWith("about:effects"));
const note = tab.linkedBrowser.contentDocument.getElementById("fx-look-note");
done({ hidden: note.hidden });
""")
            assert hc_note["hidden"] is True, f"expected note hidden with high contrast and glitch on: {hc_note}"

        check("effects_page_spark_note_live", test_effects_page_note)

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
    check_sheets()
    if opts.css_only:
        return
    run_browser_tests(opts.soot)


if __name__ == "__main__":
    main()
