"""脱敏判据：用户响应擦除路径/端点/密钥，日志只擦除密钥。"""

from __future__ import annotations

from dramaclip.infra.redaction import redact_secrets, redact_sensitive, redact_value


def test_redact_secrets_keeps_paths_and_endpoints_for_diagnostics() -> None:
    message = r"C:\secret\path https://example.test/v1 sk-abcdef1234567890 Bearer abcdef1234567890"
    redacted = redact_secrets(message)
    assert r"C:\secret\path" in redacted
    assert "https://example.test/v1" in redacted
    assert "sk-abcdef1234567890" not in redacted
    assert "Bearer abcdef1234567890" not in redacted


def test_redact_sensitive_removes_paths_endpoints_and_secrets() -> None:
    message = r"C:\secret\path https://example.test/v1 sk-abcdef1234567890 /var/tmp/private"
    redacted = redact_sensitive(message)
    assert "[PATH]" in redacted
    assert "[ENDPOINT]" in redacted
    assert "[REDACTED]" in redacted
    assert r"C:\secret" not in redacted
    assert "example.test" not in redacted
    assert "sk-abcdef1234567890" not in redacted
    assert "/var/tmp/private" not in redacted


def test_redact_value_preserves_structure_and_redacts_nested_strings() -> None:
    payload = {
        "trace": {"usage": {"calls": 2}},
        "raw": [{"text": "key sk-abcdef1234567890"}, 7, True, None],
    }
    redacted = redact_value(payload)
    assert redacted == {
        "trace": {"usage": {"calls": 2}},
        "raw": [{"text": "key [REDACTED]"}, 7, True, None],
    }
    assert payload["raw"][0]["text"] == "key sk-abcdef1234567890"
