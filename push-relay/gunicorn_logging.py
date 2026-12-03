"""Gunicorn's error log, with sealed endpoint IDs removed.

The access log is off, but gunicorn's own diagnostics still quote the request:
a malformed request line in a warning, the URI when a request raises. Both can
carry `/push/<id>`, which is a bearer capability for that device.
"""

import logging
import re

from gunicorn.glogging import Logger

_ENDPOINT = re.compile(r'/push/[^\s\'"?#]+')
_REDACTED = '/push/<redacted>'


def redact(text: str) -> str:
    return _ENDPOINT.sub(_REDACTED, text)


class RedactEndpoints(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = redact(record.getMessage()), ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class RedactingLogger(Logger):
    def setup(self, cfg):
        super().setup(cfg)
        self.error_log.addFilter(RedactEndpoints())
