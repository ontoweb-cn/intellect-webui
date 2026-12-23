"""
Tests for issue #1014 — model-not-found error classification.

Covers:
  1. streaming.py: 404/model-not-found errors detected and classified as 'model_not_found'
  2. streaming.py: HTML tags stripped from provider error messages before classification
  3. static/messages.js: apperror handler has model_not_found branch
  4. static/i18n.js: model_not_found_label key present in all locales
  5. streaming.py: model_not_found checked after auth but before generic error
"""
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).parent.parent.resolve()


def _read(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


# ── 1. streaming.py: model-not-found error detection ─────────────────────────

class TestStreamingModelNotFoundDetection:
    """streaming.py must classify 404/model-not-found errors as model_not_found."""

    def _classify(self, err_str, exc=None):
        from api.streaming import _classify_provider_error

        return _classify_provider_error(err_str, exc)

    def test_model_not_found_type_defined_in_streaming(self):
        """'model_not_found' type must be emitted for 404 errors."""
        src = _read("api/streaming.py")
        assert "model_not_found" in src, (
            "model_not_found type not found in streaming.py — "
            "404 errors will not be surfaced with a helpful message"
        )

    def test_is_not_found_flag_defined(self):
        """A not-found detection branch must exist in streaming.py."""
        src = _read("api/streaming.py")
        assert "_is_not_found" in src, (
            "_is_not_found flag not found in streaming.py"
        )

    def test_not_found_detects_404(self):
        """404 errors must be classified as model_not_found."""
        assert self._classify("Error code: 404 - provider error")["type"] == "model_not_found"

    def test_not_found_detects_not_found_string(self):
        """'not found' must be part of the detection logic."""
        assert self._classify("The requested model was not found")["type"] == "model_not_found"

    def test_not_found_detects_does_not_exist(self):
        """'does not exist' must be part of the detection logic."""
        assert self._classify("This model does not exist")["type"] == "model_not_found"

    def test_not_found_detects_invalid_model(self):
        """'invalid model' must be part of the detection logic."""
        assert self._classify("invalid model id supplied")["type"] == "model_not_found"

    def test_not_found_hint_mentions_settings(self):
        """The model_not_found hint must mention Settings or intellect model."""
        result = self._classify("404 model not found")
        assert "Settings" in result["hint"] or "intellect model" in result["hint"], (
            "model_not_found hint must mention Settings or intellect model command"
        )

    def test_not_found_check_order_after_auth(self):
        """model_not_found must be checked after auth_mismatch (auth first)."""
        from api.streaming import _classify_provider_error

        result = _classify_provider_error(
            "401 Unauthorized: model not found due to invalid api key"
        )
        assert result["type"] == "auth_mismatch", (
            "auth_mismatch should be checked before model_not_found — "
            "auth errors must not be mistaken for not-found errors"
        )


# ── 2. streaming.py: HTML sanitization ───────────────────────────────────────

# TestStreamingHtmlSanitization removed (W-4): it pinned regex steps inside the
# deleted in-process exception handler.  Provider error text now arrives from the
# remote/gateway stream and is classified by _classify_provider_error above.


# ── 3. static/messages.js: apperror handler ──────────────────────────────────

class TestApperrorModelNotFound:
    """messages.js apperror handler must handle model_not_found type."""

    def test_model_not_found_type_handled(self):
        """apperror handler must check for type='model_not_found'."""
        src = _read("static/messages.js")
        assert "model_not_found" in src, (
            "model_not_found type not handled in messages.js apperror handler"
        )

    def test_model_not_found_label(self):
        """'Model not found' label must appear in the error handling."""
        src = _read("static/messages.js")
        assert "Model not found" in src, (
            "'Model not found' label not found in messages.js"
        )

    def test_is_model_not_found_variable(self):
        """isModelNotFound variable must be defined."""
        src = _read("static/messages.js")
        assert "isModelNotFound" in src, (
            "isModelNotFound variable not found in messages.js apperror handler"
        )


# ── 4. static/i18n.js: all locales ───────────────────────────────────────────

class TestI18nModelNotFound:
    """All locales must have model_not_found_label."""

    REQUIRED_KEY = "model_not_found_label"

    def _main_locale_block(self, src: str) -> str:
        """Return the primary LOCALES table (excluding appended REWIND_I18N)."""
        return src.split("const REWIND_I18N", 1)[0]

    def _locale_names(self, src: str) -> list:
        pattern = re.compile(
            r"^ (?:'(?P<quoted>[A-Za-z0-9-]+)'|(?P<plain>[A-Za-z0-9-]+))\s*:\s*\{",
            re.MULTILINE,
        )
        main = self._main_locale_block(src)
        names = []
        for match in pattern.finditer(main):
            names.append(match.group("quoted") or match.group("plain"))
        return names

    def _count_key(self, src: str, key: str) -> int:
        main = self._main_locale_block(src)
        return len(re.findall(r'^\s+' + re.escape(key) + r'\s*:', main, re.MULTILINE))

    def test_all_locales_have_model_not_found_label(self):
        """model_not_found_label must appear in all locales."""
        src = _read("static/i18n.js")
        locale_count = len(self._locale_names(src))
        assert locale_count >= 1
        count = self._count_key(src, self.REQUIRED_KEY)
        assert count >= locale_count, (
            f"model_not_found_label found {count} times, expected >= {locale_count} "
            f"(one per locale)"
        )

    def test_english_label_is_plain_string(self):
        """English model_not_found_label must be a plain string, not a function."""
        src = _read("static/i18n.js")
        en_match = re.search(r"^ en:\s*\{", src, re.MULTILINE)
        es_match = re.search(r"^ es:\s*\{", src, re.MULTILINE)
        assert en_match and es_match, "en/es locale blocks not found"
        en_block = src[en_match.start():es_match.start()]
        assert self.REQUIRED_KEY in en_block, "Key not in en block"
        idx = en_block.find(self.REQUIRED_KEY)
        line = en_block[idx:idx + 200]
        assert "=>" not in line, (
            "model_not_found_label should be a plain string, not an arrow function"
        )
