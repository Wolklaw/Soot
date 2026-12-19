#!/usr/bin/env python3
"""Tests that Soot follows SparkOS's look settings on Linux.

    python3 linux/look-test.py --css-only
    python3 linux/look-test.py [--soot /usr/bin/soot]
"""
import argparse
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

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

        # Walk top-level / nested blocks to identify :root rule blocks.
        i = 0
        n = len(text)
        block_stack = []  # stack of ("root" | "at" | "other")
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
                # Take text after last ';' or '}' in header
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--css-only", action="store_true", help="only check CSS files for hard-coded colours")
    ap.add_argument("--soot", default="/usr/bin/soot")
    opts = ap.parse_args()

    check_css()
    if opts.css_only:
        return


if __name__ == "__main__":
    main()
