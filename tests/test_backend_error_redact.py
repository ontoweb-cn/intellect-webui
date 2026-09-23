"""评审 P2-5:后端错误文本必须在落盘前脱敏。

streaming.py 把 ``"> Backend error: ..."`` 追加进持久化的 session 消息,
而 ``api/helpers.redact_session_data`` 只作用于响应层(不改磁盘文件)——
因此 Rust/Python 两处 ``_backend_error`` 捕获都必须经过 ``_redact_text``,
否则供应商错误消息里的凭证片段会原文落库。
"""

from pathlib import Path


def test_backend_error_captured_through_redact():
    src = (Path(__file__).resolve().parents[1] / "api" / "streaming.py").read_text(
        encoding="utf-8"
    )
    assert src.count("_backend_error[0] = _redact_text(") == 2, (
        "RustAgentBridge 与 PythonAgentBridge 两处 error 捕获都必须过 _redact_text"
    )
    assert (
        '_backend_error[0] = str(raw_event.get("message")' not in src
    ), "不允许残留未脱敏的直接赋值"


def test_backend_error_redact_actually_masks_credentials(tmp_path, monkeypatch):
    """行为级:脱敏后的错误文本不再包含密钥形态内容。"""
    import sys

    repo = Path(__file__).resolve().parents[1]
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from api.helpers import _redact_text

    raw = 'provider failed: url=https://llm.example/v1?api_key=sk-secret-abcdef123456'
    out = _redact_text(raw)
    assert "sk-secret-abcdef123456" not in out
