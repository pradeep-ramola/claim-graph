"""JSON-lines logging for operators.

``claimgraph`` logs job starts, finishes and failures; ``claimgraph.audit``
logs every bounded trace event of an investigation (action, states, a short
detail) so a run can be followed from the server log. Article bodies, API
keys and raw provider responses are never logged. Set ``CLAIMGRAPH_LOG_LEVEL``
(default INFO) to change the level.
"""
import json
import logging
import os
import sys


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname,
                   "logger": record.name, "message": record.getMessage()}
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)[-4000:]
        # ASCII-only output can be written to any console encoding without errors.
        return json.dumps(payload, ensure_ascii=True, default=str)


def configure_logging() -> None:
    logger = logging.getLogger("claimgraph")
    if getattr(logger, "_claimgraph_configured", False):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    level = os.environ.get("CLAIMGRAPH_LOG_LEVEL", "INFO").upper()
    logger.setLevel(level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO")
    logger.propagate = False
    logger._claimgraph_configured = True  # type: ignore[attr-defined]
