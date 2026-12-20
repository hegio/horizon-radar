import logging

from rich.console import Console

from src.logging_config import configure_logging


def test_configure_logging_forces_shared_console(monkeypatch):
    calls = []
    console = Console(stderr=True)
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: calls.append(kwargs))

    configure_logging(console)

    assert len(calls) == 1
    assert calls[0]["force"] is True
    assert calls[0]["level"] == logging.WARNING
    assert calls[0]["handlers"][0].console is console


def test_configure_logging_suppresses_httpx_request_urls(monkeypatch):
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: None)
    httpx_logger = logging.getLogger("httpx")
    httpcore_logger = logging.getLogger("httpcore")
    previous_levels = (httpx_logger.level, httpcore_logger.level)
    try:
        configure_logging(Console(stderr=True), level="INFO")

        assert httpx_logger.getEffectiveLevel() >= logging.WARNING
        assert httpcore_logger.getEffectiveLevel() >= logging.WARNING
    finally:
        httpx_logger.setLevel(previous_levels[0])
        httpcore_logger.setLevel(previous_levels[1])
