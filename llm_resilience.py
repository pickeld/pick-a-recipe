"""
LLM resilience layer.

Wraps LLM calls so that a configured model which has been retired/deprecated
(returning a 404 / "model not found") no longer takes the whole app down.
Instead we transparently fall back to the next known-good model for the
provider, persist the working model back to config (self-healing), and only
raise once every candidate has been exhausted - with a clear, actionable error.

Also handles transient errors (503 overloaded, 429 rate-limit, network blips)
with exponential back-off retries. If retries are exhausted on a model, we
fall through to the next fallback model rather than failing the whole request.
"""

import time

from helpers import setup_logger

logger = setup_logger(__name__)


# Fallback chains per API dialect, most-preferred first. Keyed by dialect and
# not by configured provider: the model names have to be ones the endpoint will
# actually recognise, and only the first-party APIs have a knowable set.
#
# "openai-compatible" deliberately has none. Behind that dialect could be
# OpenRouter, Groq, Together or a local Ollama, and a name that works on one is
# a 404 on the next - so a failed model falls through to a clear error instead
# of a second, equally wrong guess.
FALLBACK_MODELS = {
    "openai": ["gpt-5-mini-2025-08-07", "gpt-4o-mini", "gpt-4o"],
    # 2.5 models 404 for projects that have not used them before. 3.6 Flash is
    # the model new Gemini API users can call; 3.8 and 3.5 Flash-Lite are the
    # other current ids Google documents for new projects.
    "gemini": ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
    "anthropic": ["claude-sonnet-4-5", "claude-haiku-4-5"],
    "openai-compatible": [],
}

_MODEL_GONE_MARKERS = (
    "model_not_found",
    "is not found",
    "not found",
    "no longer available",
    "does not exist",
    "deprecated",
    "has been deprecated",
    "is not supported",
    "not supported for",
    "unknown model",
    "invalid model",
)

_TRANSIENT_MARKERS = (
    "503",
    "overloaded",
    "high demand",
    "rate limit",
    "rate_limit",
    "resource_exhausted",
    "quota",
    "too many requests",
    "429",
    "502",
    "504",
    "service unavailable",
    "temporarily unavailable",
    "try again",
)

# Out of credits for the whole account. These arrive dressed as transient
# (Gemini: 402 RESOURCE_EXHAUSTED, OpenAI: 429 insufficient_quota), but no
# retry or other model on the same key can succeed. Plain "billing" is not one:
# Gemini's per-minute 429s also tell you to "check your plan and billing".
_BILLING_MARKERS = (
    "credits are depleted",
    "insufficient_quota",
    "credit balance is too low",
    "payment required",
)

# Retry config for transient errors: up to 3 attempts, 5s / 15s back-off.
_TRANSIENT_MAX_RETRIES = 3
_TRANSIENT_RETRY_DELAYS = [5, 15]  # seconds between attempt 1→2, 2→3


class _TransientExhausted(Exception):
    """Internal: transient retries exhausted on a specific model. Fall through."""


class ModelUnavailableError(RuntimeError):
    """Raised when a model and all its fallbacks are unavailable."""


class DeadlineExceeded(RuntimeError):
    """The caller's deadline (``time.monotonic()``) passed before or during a request."""


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise DeadlineExceeded("deadline passed")


class RedactedProviderError(RuntimeError):
    """A private call's provider error, reduced to its type and HTTP status.

    Stands in for the provider's exception, which can quote the request: it is
    raised with no cause or context, so the original is not kept anywhere.
    """

    def __init__(self, description: str, status_code: int | None = None):
        super().__init__(description)
        self.status_code = status_code


def describe_error(exc: BaseException | None, private: bool = False) -> str:
    """What to log about a provider error.

    ``private``: the request held what a user typed, and a provider error can quote it, so
    only the exception type and the HTTP status are described.
    """
    if exc is None or not private or isinstance(exc, RedactedProviderError):
        return str(exc)
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__} HTTP {status}" if isinstance(status, int) else type(exc).__name__


def is_model_unavailable_error(exc: BaseException) -> bool:
    """Return True if the exception looks like 'this model is gone/unusable'."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status == 404 or status == "404":
        return True
    message = str(exc).lower()
    if "404" in message and ("model" in message or "not found" in message):
        return True
    return any(marker in message for marker in _MODEL_GONE_MARKERS)


def is_billing_error(exc: BaseException) -> bool:
    """Return True if the provider account has run out of credits."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status in (402, "402"):
        return True
    message = str(exc).lower()
    return any(marker in message for marker in _BILLING_MARKERS)


def is_transient_error(exc: BaseException) -> bool:
    """Return True if the exception looks like a temporary server-side spike."""
    if is_billing_error(exc):
        return False
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status in (429, 502, 503, 504, "429", "502", "503", "504"):
        return True
    message = str(exc).lower()
    return any(marker in message for marker in _TRANSIENT_MARKERS)


def candidate_models(provider: str, configured_model: str) -> list[str]:
    """Ordered, de-duplicated list of models to try for a provider."""
    ordered: list[str] = []
    for model in [configured_model, *FALLBACK_MODELS.get(provider, [])]:
        if model and model not in ordered:
            ordered.append(model)
    return ordered


def _call_with_transient_retry(call, model: str, provider: str, deadline: float | None = None,
                               private: bool = False):
    """Call call(model), retrying on transient errors with back-off.

    With a ``deadline``, no attempt starts after it and no back-off runs past
    it: a retry that would not fit raises ``DeadlineExceeded`` instead.

    Raises:
        _TransientExhausted: all retries consumed by transient errors — caller
            should try the next fallback model.
        Exception: any non-transient error, re-raised immediately.
    """
    last_exc = ""
    for attempt in range(1, _TRANSIENT_MAX_RETRIES + 1):
        _check_deadline(deadline)
        try:
            return call(model)
        except Exception as exc:
            if not is_transient_error(exc):
                raise  # non-transient — propagate immediately
            last_exc = describe_error(exc, private)
            if attempt < _TRANSIENT_MAX_RETRIES:
                delay = _TRANSIENT_RETRY_DELAYS[attempt - 1]
                if deadline is not None and time.monotonic() + delay >= deadline:
                    if not private:
                        raise DeadlineExceeded(f"no time left to retry: {exc}") from exc
                    break
                logger.warning(
                    "%s model '%s' transient error on attempt %d/%d (%s). "
                    "Retrying in %ds…",
                    provider, model, attempt, _TRANSIENT_MAX_RETRIES, describe_error(exc, private), delay,
                )
                time.sleep(delay)
            else:
                logger.warning(
                    "%s model '%s' transient error persisted after %d attempts (%s). "
                    "Trying next fallback model…",
                    provider, model, _TRANSIENT_MAX_RETRIES, describe_error(exc, private),
                )
    else:
        raise _TransientExhausted(last_exc)
    # Raised outside the handler, so the provider's exception is not its context.
    raise DeadlineExceeded(f"no time left to retry: {last_exc}")


def call_with_model_fallback(provider, configured_model, call, *, persist=True,
                             persist_model=None, provider_label=None, deadline=None,
                             private=False):
    """Run ``call(model)`` against each candidate model until one succeeds.

    Failure handling per model:
    - Transient (503/429/overloaded): retry with back-off, then fall through to
      the next model if all retries are exhausted.
    - Model-gone (404/deprecated): skip to the next model immediately.
    - Any other error: re-raise immediately (bad API key, out of credits,
      content policy, etc.).

    Args:
        provider: the API dialect, which selects the fallback chain.
        persist_model: called with the model that worked when it is not the one
            that was configured, so the caller can write it back to wherever it
            keeps its settings. Suppressed by ``persist=False``.
        provider_label: what to call this provider in the error, since several
            configured providers can share a dialect.
        deadline: a ``time.monotonic()`` value no attempt or back-off may
            pass (``DeadlineExceeded``).
        private: the request holds what a user typed; logs and the final error
            name the exception type and HTTP status only, never its text.

    Returns:
        ``(result, used_model)``

    Raises:
        ModelUnavailableError: every candidate failed (gone or persistently overloaded).
        Exception: a non-retryable, non-gone error from the first model that raised it;
            a ``RedactedProviderError`` in its place when ``private``.
    """
    label = provider_label or provider
    candidates = candidate_models(provider, configured_model)
    last_error = ""

    for index, model in enumerate(candidates):
        remaining = candidates[index + 1:]
        refused = None
        try:
            result = _call_with_transient_retry(call, model, provider, deadline, private)
        except DeadlineExceeded:
            raise
        except _TransientExhausted as exc:
            # All retries on this model exhausted — try next fallback
            last_error = str(exc)
            logger.warning(
                "%s model '%s' persistently overloaded. %s",
                provider, model,
                f"Falling back to '{remaining[0]}'." if remaining
                else "No fallback models left.",
            )
            continue
        except Exception as exc:
            if is_billing_error(exc) or not is_model_unavailable_error(exc):
                if not private:
                    raise
                status = getattr(exc, "status_code", None)
                refused = RedactedProviderError(describe_error(exc, private),
                                                status if isinstance(status, int) else None)
            else:
                last_error = describe_error(exc, private)
                logger.warning(
                    "%s model '%s' is unavailable (%s). %s",
                    provider, model, last_error,
                    f"Falling back to '{remaining[0]}'." if remaining
                    else "No fallback models left.",
                )
                continue
        if refused is not None:
            # Raised outside the handler, so the provider's exception is not its context.
            raise refused

        # A late answer is not one: nothing is remembered from it.
        _check_deadline(deadline)
        if persist and persist_model is not None and model != configured_model:
            try:
                persist_model(model)
                logger.info(
                    "Persisted working %s model '%s' (was failing over from a "
                    "previously configured model).", label, model,
                )
            except Exception as exc:
                logger.warning("Could not persist working model '%s': %s", model, exc)
        return result, model

    if len(candidates) == 1:
        raise ModelUnavailableError(
            f"Model '{configured_model}' on provider '{label}' is unavailable or "
            f"persistently overloaded, and this provider has no fallback chain. "
            f"Pick a model '{label}' currently serves, in Settings. "
            f"Last error: {last_error}"
        )
    raise ModelUnavailableError(
        f"The configured model '{configured_model}' on provider '{label}' and all "
        f"fallbacks are unavailable or persistently overloaded: {candidates}. "
        f"Pick a currently available model in Settings. "
        f"Last error: {last_error}"
    )
