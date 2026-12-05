"""日志脱敏：最终格式化后擦除密钥，异常堆栈也不漏。"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from dramaclip.infra import logging as logging_setup


def test_file_logging_redacts_secret_in_message_and_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = logging.Logger("r1-5-logging")
    monkeypatch.setattr(logging, "getLogger", lambda *_args, **_kwargs: logger)
    log_file = logging_setup.setup_file_logging(tmp_path)
    assert log_file is not None
    try:
        try:
            raise RuntimeError("Bearer abcdef1234567890")
        except RuntimeError:
            logger.exception("请求失败 sk-abcdef1234567890")
        for handler in logger.handlers:
            handler.flush()
        text = log_file.read_text(encoding="utf-8")
        assert "sk-abcdef1234567890" not in text
        assert "Bearer abcdef1234567890" not in text
        assert "[REDACTED]" in text
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
