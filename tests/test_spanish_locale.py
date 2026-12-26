from pathlib import Path
import re


def _object_body(src: str, idx: int) -> str:
    """Return the text between the braces of the object starting at/after idx."""
    start = src.index("{", idx)
    depth = 0
    quote = None
    escaped = False
    for i in range(start, len(src)):
        ch = src[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1:i]
    raise AssertionError("Unterminated object in static/i18n.js")


REPO = Path(__file__).resolve().parent.parent


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_spanish_locale_block_exists():
    src = read(REPO / "static" / "i18n.js")
    assert "\n es: {" in src
    assert "_label: 'Español'" in src
    assert "_speech: 'es-ES'" in src


def test_spanish_locale_includes_representative_translations():
    src = read(REPO / "static" / "i18n.js")
    expected = [
        "settings_title: 'Configuración'",
        "login_title: 'Iniciar sesión'",
        "approval_heading: 'Se requiere aprobación'",
        "tab_tasks: 'Tareas'",
        "tab_skills: 'Habilidades'",
        "tab_memory: 'Memoria'",
    ]
    for entry in expected:
        assert entry in src


def test_spanish_locale_covers_english_keys():
    src = read(REPO / "static" / "i18n.js")
    locales_start = src.index("const LOCALES = {")
    locales = _object_body(src, locales_start)

    def _block(locale: str) -> str:
        match = re.search(rf"\n {locale}: \{{", locales)
        assert match, f"{locale} locale block not found"
        return _object_body(locales, match.start())

    key_pattern = re.compile(r"^  ([a-zA-Z0-9_]+):", re.MULTILINE)
    en_keys = set(key_pattern.findall(_block("en")))
    es_keys = set(key_pattern.findall(_block("es")))
    assert en_keys and es_keys

    missing = sorted(en_keys - es_keys)
    assert not missing, (
        f"Spanish locale missing {len(missing)} keys: {missing[:20]}"
    )
