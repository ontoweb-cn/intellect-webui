#!/usr/bin/env python3
"""Fill missing i18n keys in all non-English locales with English fallback values.

Reads static/i18n.js, compares each locale against English, and injects any
keys that exist in English but are missing from the target locale.  The English
text is used directly so the UI never shows raw key names (the runtime `t()`
fallback already does this, but explicit entries make key-count parity visible
and prevent "missing key" warnings in locale parity tests).

Usage:
  python3 scripts/patch_i18n_parity.py          # dry-run: print missing counts
  python3 scripts/patch_i18n_parity.py --write  # write patched i18n.js
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
I18N = REPO / "static" / "i18n.js"

# Three metadata keys that every locale defines and that we skip in comparisons.
META_KEYS = {"_lang", "_label", "_speech"}


def parse_locale_keys(src: str, locale: str) -> tuple[str, dict[str, str], int, int]:
    """Return (raw_block, {key: raw_value}, block_start_line, block_end_line).

    The raw_value includes the original quoting so we can re-emit it verbatim.
    """
    # Find the locale object start:  "xx: {"
    pat = re.compile(rf"^(\s*){re.escape(locale)}:\s*\{{", re.MULTILINE)
    m = pat.search(src)
    if not m:
        raise SystemExit(f"Locale {locale!r} not found in i18n.js")

    block_start = m.start()
    indent = m.group(1)
    brace_count = 0
    i = m.end()
    while i < len(src):
        c = src[i]
        if c == "{":
            brace_count += 1
        elif c == "}":
            if brace_count == 0:
                block_end = i + 1  # include the closing brace
                break
            brace_count -= 1
        i += 1
    else:
        raise SystemExit(f"Unbalanced braces in locale {locale!r}")

    block = src[block_start:block_end]
    lines = src[:block_start].count("\n") + 1, src[:block_end].count("\n") + 1

    # Extract key-value pairs.  Matches:  key_name: value,
    # where value can be: 'string', (n) => `...`, or a nested object.
    keys: dict[str, str] = {}
    body = block[block.index("{") + 1 : block.rindex("}")]

    # Remove the closing } of the locale so we can find the last key.
    # Parse key by key using a state-machine-ish regex.
    key_pat = re.compile(
        r"^\s*([a-zA-Z_][a-zA-Z0-9_]*(?:_[a-zA-Z0-9_]+)*)\s*:\s*",
        re.MULTILINE,
    )
    pos = 0
    body_len = len(body)
    while pos < body_len:
        km = key_pat.search(body, pos)
        if not km:
            break
        key = km.group(1)
        val_start = km.end()
        # Determine value extent: string literal, function, or nested object
        if val_start >= body_len:
            break
        c = body[val_start]
        if c == "'" or c == '"':
            # String literal — find closing quote (handle escapes)
            quote = c
            vp = val_start + 1
            while vp < body_len:
                if body[vp] == "\\":
                    vp += 2
                    continue
                if body[vp] == quote:
                    vp += 1
                    break
                vp += 1
            # After closing quote, expect , or newline
            val_end = vp
            # Skip trailing comma
            while val_end < body_len and body[val_end] in (" ", ","):
                val_end += 1
            if val_end < body_len and body[val_end] == "\n":
                val_end += 1
        elif c == "(":
            # Arrow function — find the matching backtick or brace
            depth = 1
            vp = val_start + 1
            in_template = False
            while vp < body_len:
                ch = body[vp]
                if ch == "`":
                    in_template = not in_template
                elif not in_template:
                    if ch in ("(", "[", "{"):
                        depth += 1
                    elif ch in (")", "]", "}"):
                        depth -= 1
                        if depth == 0:
                            vp += 1
                            break
                vp += 1
            val_end = vp
            while val_end < body_len and body[val_end] in (" ", ",", "\n"):
                val_end += 1
        elif c == "{":
            # Nested object — match braces
            depth = 1
            vp = val_start + 1
            while vp < body_len:
                ch = body[vp]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        vp += 1
                        break
                vp += 1
            val_end = vp
            while val_end < body_len and body[val_end] in (" ", ",", "\n"):
                val_end += 1
        else:
            # Unknown — skip to next comma or newline
            vp = val_start
            while vp < body_len and body[vp] not in (",", "\n"):
                vp += 1
            val_end = vp + 1

        val = body[val_start:val_end].strip().rstrip(",").strip()
        keys[key] = val
        pos = val_end

    return block, keys, lines[0], lines[1]


def js_quote(value: str) -> str:
    """Single-quote a JS string value."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def main() -> None:
    parser = argparse.ArgumentParser(description="Patch i18n parity")
    parser.add_argument("--write", action="store_true", help="Write changes to i18n.js")
    args = parser.parse_args()

    src = I18N.read_text(encoding="utf-8")

    # Parse English first as reference
    _, en_keys, _, _ = parse_locale_keys(src, "en")
    en_set = set(en_keys) - META_KEYS
    print(f"English keys: {len(en_set)}")

    # All non-English locales
    locales = ["it", "ja", "ru", "es", "de", "zh", "zh-Hant", "pt", "ko", "fr", "tr"]

    total_missing = 0
    for locale in locales:
        block, loc_keys, start_ln, end_ln = parse_locale_keys(src, locale)
        loc_set = set(loc_keys) - META_KEYS
        missing = en_set - loc_set
        extra = loc_set - en_set

        if missing:
            print(f"\n{locale}: {len(missing)} missing, {len(extra)} extra")
            # Show first 10 missing keys as a sample
            for k in sorted(missing)[:10]:
                print(f"  - {k}")
            if len(missing) > 10:
                print(f"  ... and {len(missing) - 10} more")
        else:
            print(f"\n{locale}: COMPLETE ({len(loc_set)} keys)")

        total_missing += len(missing)

    print(f"\n---\nTotal missing across all locales: {total_missing}")

    if not args.write:
        print("\nDry run — use --write to patch i18n.js")
        return

    # ---- Write mode: inject missing keys into each locale ----
    print("\nWriting patches...")
    lines = src.split("\n")  # keep original line endings

    for locale in locales:
        block, loc_keys, start_ln, end_ln = parse_locale_keys(src, locale)
        loc_set = set(loc_keys) - META_KEYS
        missing = sorted(en_set - loc_set)

        if not missing:
            print(f"  {locale}: already complete, skipping")
            continue

        # Build the insertion block.  We insert just before the closing "  }"
        # of the locale object.  Each new key gets English text.
        new_entries: list[str] = []
        for key in missing:
            en_val = en_keys.get(key, "")
            if not en_val:
                # Fallback: just the key name
                en_val = js_quote(key)
            new_entries.append(f"    {key}: {en_val},")

        block_lines = block.split("\n")
        # Find the closing brace line (the last line of the block)
        closing_idx = len(block_lines) - 1
        while closing_idx >= 0 and "}" not in block_lines[closing_idx]:
            closing_idx -= 1

        # Insert new entries before the closing brace
        for entry in reversed(new_entries):
            block_lines.insert(closing_idx, entry)

        new_block = "\n".join(block_lines)

        # Replace the old block in the source
        src = src.replace(block, new_block, 1)
        print(f"  {locale}: +{len(missing)} keys")

    I18N.write_text(src, encoding="utf-8")
    print(f"\nWritten {I18N}")

    # Verify
    src2 = I18N.read_text(encoding="utf-8")
    _, en_keys2, _, _ = parse_locale_keys(src2, "en")
    en_set2 = set(en_keys2) - META_KEYS
    print(f"Post-write English keys: {len(en_set2)}")
    for locale in locales:
        _, loc_keys2, _, _ = parse_locale_keys(src2, locale)
        loc_set2 = set(loc_keys2) - META_KEYS
        missing2 = en_set2 - loc_set2
        status = "COMPLETE" if not missing2 else f"{len(missing2)} missing"
        print(f"  {locale}: {status}")


if __name__ == "__main__":
    main()
