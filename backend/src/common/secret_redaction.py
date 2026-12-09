# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Keeps bearer tokens out of logs and persisted error details (spec §10)."""

from collections import OrderedDict
import logging
import os
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from typing import Any

REDACTED = "[REDACTED]"
# ``last_error_detail`` / step error details are capped at 4 KB (spec §5.1).
MAX_ERROR_DETAIL_BYTES = 4096
_TRUNCATION_SUFFIX = "... [truncated]"
_ACTIVE_TOKENS_LOCK = threading.Lock()
_ACTIVE_REDACT_TOKENS: OrderedDict[str, None] = OrderedDict()
_MAX_ACTIVE_REDACT_TOKENS = 64


def register_redact_token(token: str | None) -> None:
    """Registers an active OAuth token in a bounded thread-safe LRU store."""
    cleaned = token.strip() if isinstance(token, str) else ""
    if len(cleaned) < 8:
        return
    with _ACTIVE_TOKENS_LOCK:
        if cleaned in _ACTIVE_REDACT_TOKENS:
            _ACTIVE_REDACT_TOKENS.move_to_end(cleaned)
        else:
            _ACTIVE_REDACT_TOKENS[cleaned] = None
            if len(_ACTIVE_REDACT_TOKENS) > _MAX_ACTIVE_REDACT_TOKENS:
                _ACTIVE_REDACT_TOKENS.popitem(last=False)


_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9\-._~+/]+=*")
_GOOGLE_ACCESS_TOKEN_RE = re.compile(r"\bya29\.[A-Za-z0-9\-._~+/]+=*")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]*\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*")
_BASE_AUTH_KEYS = (
    "x-user-authorization",
    "authorization",
    "user_auth_header",
    "user_auth_token",
)


def _configured_extra_keys() -> tuple[str, ...]:
    """Returns a custom ``AGENT_ENGINE_USER_AUTH_TOKEN_KEY`` if configured."""
    cfg_mod = sys.modules.get("src.config.config_service")
    cfg = getattr(cfg_mod, "config_service", None) if cfg_mod else None
    if cfg is not None:
        raw = str(getattr(cfg, "AGENT_ENGINE_USER_AUTH_TOKEN_KEY", "") or "")
    else:
        raw = os.getenv("AGENT_ENGINE_USER_AUTH_TOKEN_KEY", "")
    key = raw.strip()
    if key and key.lower() not in _BASE_AUTH_KEYS:
        return (key,)
    return ()


@lru_cache(maxsize=16)
def _compile_auth_key_value_re(
    extra_keys: tuple[str, ...] = (),
) -> re.Pattern[str]:
    keys = [re.escape(key) for key in _BASE_AUTH_KEYS]
    for key in extra_keys:
        if key:
            keys.append(re.escape(key))
    pattern = "|".join(dict.fromkeys(keys))
    return re.compile(
        rf"(?i)(?P<key>[\"']?(?:{pattern})[\"']?\s*[:=]\s*)"
        # Already redacted values are left alone (redaction is idempotent).
        r"(?!\[REDACTED\])"
        r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;}\])\"']+|\"[^\s,;}\])\"']+|'[^\s,;}\])\"']+)"
    )


_AUTH_KEY_VALUE_RE = _compile_auth_key_value_re()


def _redact_key_value(match: re.Match[str]) -> str:
    key = match.group("key")
    value = match.group("value")
    quote = value[0] if value[0] in "\"'" else ""
    return f"{key}{quote}{REDACTED}{quote}"


def redact_secrets(
    value: Any, *, extra_keys: Iterable[str] | None = None
) -> str:
    """Returns ``value`` as text with bearer tokens / auth headers redacted.

    Covers ``Bearer <token>``, Google access tokens (``ya29.``), JWTs (ID
    tokens) and ``Authorization`` / ``X-User-Authorization`` /
    ``user_auth_header`` / ``user_auth_token`` key-value pairs (plus any
    configured ``AGENT_ENGINE_USER_AUTH_TOKEN_KEY`` or caller-supplied
    ``extra_keys``).
    """
    text = value if isinstance(value, str) else str(value)
    with _ACTIVE_TOKENS_LOCK:
        active_tokens = list(_ACTIVE_REDACT_TOKENS)
    for tok in sorted(set(active_tokens), key=len, reverse=True):
        if tok:
            text = text.replace(tok, REDACTED)
    text = _BEARER_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
    text = _GOOGLE_ACCESS_TOKEN_RE.sub(REDACTED, text)
    text = _JWT_RE.sub(REDACTED, text)
    merged_keys = (*_configured_extra_keys(), *(extra_keys or ()))
    normalized_extra = tuple(
        sorted({key.strip() for key in merged_keys if key and key.strip()})
    )
    key_re = (
        _compile_auth_key_value_re(normalized_extra)
        if normalized_extra
        else _AUTH_KEY_VALUE_RE
    )
    return key_re.sub(_redact_key_value, text)


def sanitize_error_detail(
    value: Any, max_bytes: int = MAX_ERROR_DETAIL_BYTES
) -> str:
    """Redacts secrets and truncates to ``max_bytes`` UTF-8 bytes."""
    text = redact_secrets("" if value is None else value)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = _TRUNCATION_SUFFIX.encode("utf-8")
    if max_bytes <= len(suffix):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    kept = encoded[: max_bytes - len(suffix)]
    return kept.decode("utf-8", errors="ignore") + _TRUNCATION_SUFFIX


def _redact_arg(value: Any) -> Any:
    return redact_secrets(value) if isinstance(value, str) else value


def _redact_in_args(record: logging.LogRecord) -> bool:
    """Redacts the string arguments of ``record`` in place, if that suffices.

    Keeps ``record.args`` usable by formatters that read them (e.g. the
    uvicorn access log formatter unpacks a tuple). Returns ``False`` when
    the secret is not in a string argument (then the caller replaces the
    whole message).
    """
    args = record.args
    if isinstance(args, tuple):
        new_args: Any = tuple(_redact_arg(arg) for arg in args)
    elif isinstance(args, Mapping):
        new_args = {key: _redact_arg(value) for key, value in args.items()}
    else:
        return False
    try:
        candidate = str(record.msg) % new_args
    except Exception:  # pylint: disable=broad-exception-caught
        return False
    if redact_secrets(candidate) != candidate:
        return False
    record.args = new_args
    return True


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts secrets from messages and tracebacks.

    A filter attached to a logger only sees records created on that logger
    (not records propagated from child loggers); use
    :func:`install_global_secret_redaction` to cover every log record.
    Records without secrets are left untouched.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pylint: disable=broad-exception-caught
            # Malformed format arguments: let the handler report it.
            return True
        redacted = redact_secrets(message)
        if redacted != message and not _redact_in_args(record):
            record.msg = redacted
            record.args = None
        if record.exc_info or record.exc_text:
            exc_info = record.exc_info
            if isinstance(exc_info, BaseException):
                exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
            elif not (
                isinstance(exc_info, tuple)
                and len(exc_info) == 3
                and exc_info[0] is not None
            ):
                if isinstance(exc_info, tuple):
                    record.exc_info = None
                exc_info = None
            traceback_text = record.exc_text or (
                logging.Formatter().formatException(exc_info)
                if exc_info is not None
                else ""
            )
            redacted_traceback = redact_secrets(traceback_text)
            # Only set when needed, so handlers keep formatting exceptions
            # with their own formatter otherwise.
            if redacted_traceback != traceback_text:
                record.exc_text = redacted_traceback
                record.exc_info = None
        if record.stack_info:
            record.stack_info = redact_secrets(record.stack_info)
        return True


def install_secret_redaction(logger: logging.Logger) -> logging.Logger:
    """Adds a :class:`SecretRedactionFilter` to ``logger`` (idempotent)."""
    if not any(isinstance(f, SecretRedactionFilter) for f in logger.filters):
        logger.addFilter(SecretRedactionFilter())
    return logger


_FACTORY_MARKER = "secret_redaction_installed"


def _redacting_record_factory(
    factory: Callable[..., logging.LogRecord],
) -> Callable[..., logging.LogRecord]:
    redaction_filter = SecretRedactionFilter()

    def create_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = factory(*args, **kwargs)
        redaction_filter.filter(record)
        return record

    setattr(create_record, _FACTORY_MARKER, True)
    return create_record


def install_global_secret_redaction() -> None:
    """Redacts secrets from every log record of the process (idempotent).

    Call once at startup, after the root handlers are configured:

    1. the log record factory redacts each record when it is created, so
       every logger is covered (propagated records, loggers that do not
       propagate such as uvicorn's, and handlers added later);
    2. the root logger gets a :class:`SecretRedactionFilter`;
    3. every handler already attached to the root logger gets one too
       (defense in depth if a library replaces the record factory).
    """
    factory = logging.getLogRecordFactory()
    if not getattr(factory, _FACTORY_MARKER, False):
        logging.setLogRecordFactory(_redacting_record_factory(factory))
    root_logger = install_secret_redaction(logging.getLogger())
    for handler in root_logger.handlers:
        if not any(
            isinstance(f, SecretRedactionFilter) for f in handler.filters
        ):
            handler.addFilter(SecretRedactionFilter())
