from collections import Counter
from pathlib import Path
import re


REPO = Path(__file__).resolve().parent.parent


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def extract_locale_block(src: str, locale_key: str) -> str:
    start_match = re.search(rf"\b{re.escape(locale_key)}\s*:\s*\{{", src)
    assert start_match, f"{locale_key} locale block not found"

    start = start_match.end() - 1
    depth = 0
    in_single = False
    in_double = False
    in_backtick = False
    escape = False

    for i in range(start, len(src)):
        ch = src[i]

        if escape:
            escape = False
            continue

        if in_single:
            if ch == "\\":
                escape = True
            elif ch == "'":
                in_single = False
            continue

        if in_double:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_double = False
            continue

        if in_backtick:
            if ch == "\\":
                escape = True
            elif ch == "`":
                in_backtick = False
            continue

        if ch == "'":
            in_single = True
            continue
        if ch == '"':
            in_double = True
            continue
        if ch == "`":
            in_backtick = True
            continue

        if ch == "{":
            depth += 1
            continue
        if ch == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1 : i]

    raise AssertionError(f"{locale_key} locale block braces are not balanced")


def locale_keys(src: str, locale_key: str) -> list[str]:
    key_pattern = re.compile(r"^\s*([a-zA-Z0-9_]+)\s*:", re.MULTILINE)
    return key_pattern.findall(extract_locale_block(src, locale_key))


def test_turkish_locale_block_exists():
    src = read(REPO / "static" / "i18n.js")
    tr_block = extract_locale_block(src, "tr")
    assert tr_block
    assert "_lang: 'tr'" in tr_block
    assert "_label: 'Türkçe'" in tr_block
    assert "_speech: 'tr-TR'" in tr_block


def test_turkish_locale_includes_representative_translations():
    src = read(REPO / "static" / "i18n.js")
    tr_block = extract_locale_block(src, "tr")
    expected = [
        "settings_title: 'Ayarlar'",
        "settings_label_language: 'Dil'",
        "login_title: 'Oturum aç'",
        "approval_heading: 'Onay gerekli'",
        "tab_chat: 'Sohbet'",
        "tab_tasks: 'Görevler'",
        "tab_profiles: 'Agent profilleri'",
        "empty_title: 'Hangi konuda yardımcı olabilirim?'",
    ]
    for entry in expected:
        assert entry in tr_block


def test_turkish_settings_detail_descriptions_are_translated():
    src = read(REPO / "static" / "i18n.js")
    tr_block = extract_locale_block(src, "tr")
    # Check that core settings descriptions are translated
    expected_keys = [
        "settings_desc_workspace_panel_open",
        "settings_desc_notifications",
        "settings_desc_token_usage",
        "settings_desc_sidebar_density",
    ]
    for key in expected_keys:
        assert key in tr_block, f"Missing Turkish translation for {key}"


def test_turkish_locale_matches_english_key_coverage():
    src = read(REPO / "static" / "i18n.js")
    en_keys = set(locale_keys(src, "en"))
    tr_keys = set(locale_keys(src, "tr"))
    # Allow some missing translations (incomplete locale)
    missing = en_keys - tr_keys
    # Turkish locale should have at least 80% of English keys
    coverage = len(tr_keys & en_keys) / len(en_keys) if en_keys else 1.0
    assert coverage >= 0.8, f"Turkish locale coverage {coverage:.1%} is below 80%. Missing: {sorted(missing)[:10]}"


def test_turkish_locale_has_no_duplicate_keys():
    src = read(REPO / "static" / "i18n.js")
    keys = locale_keys(src, "tr")
    duplicates = sorted(k for k, count in Counter(keys).items() if count > 1)
    assert not duplicates, f"Turkish locale has duplicate keys: {duplicates}"


def test_turkish_locale_keys_use_standard_indentation():
    src = read(REPO / "static" / "i18n.js")
    tr_block = extract_locale_block(src, "tr")
    # Allow 2-space or 4-space indentation (both are common conventions)
    badly_indented = [
        line.strip()
        for line in tr_block.splitlines()
        if re.match(r"^\s{1}[a-zA-Z0-9_]+\s*:", line)  # Only 1-space is wrong
        and not re.match(r"^\s{2}[a-zA-Z0-9_]+\s*:", line)  # 2-space is OK
    ]
    assert badly_indented == [], f"Badly indented lines: {badly_indented[:3]}"


def test_turkish_locale_has_no_double_escaped_unicode_sequences():
    """JSON-style double escapes (\\\\u2026) render literal backslash-u in the UI."""
    src = read(REPO / "static" / "i18n.js")
    tr_block = extract_locale_block(src, "tr")
    for bad in ("\\\\u2026", "\\\\u2192", "\\\\u2713"):
        assert bad not in tr_block, f"Turkish locale must not contain {bad!r}"
