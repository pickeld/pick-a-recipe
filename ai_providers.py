"""User-configured AI providers.

One place that knows how to reach a model, so the rest of the app asks for
"the provider configured for recipe extraction" instead of branching on a
hardcoded vendor list. A provider is an API dialect, a key, a model name and
optionally a base URL — which between them reach OpenAI, Gemini, Anthropic,
OpenRouter, Groq, Together, a local Ollama or anything else speaking one of
those dialects.

The registry lives in the SQLite config table as JSON under ``ai_providers``.
Installs predating it derive an equivalent registry from the old
``llm_provider`` / ``openai_*`` / ``gemini_*`` / ``openrouter_*`` settings, so
nothing has to be reconfigured on upgrade.
"""

from __future__ import annotations

import base64
import json
import math
import re
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from typing import Any, Callable

from helpers import setup_logger
from llm_resilience import DeadlineExceeded, _call_with_transient_retry, call_with_model_fallback, describe_error
from recipe_schema import extract_json, to_gemini_json_schema

logger = setup_logger(__name__)

# The API dialects a provider can speak. Anything not on this list cannot be
# saved, so a typo in the database cannot turn into an obscure runtime failure.
OPENAI = "openai"
OPENAI_COMPATIBLE = "openai-compatible"
GEMINI = "gemini"
ANTHROPIC = "anthropic"

API_TYPES: dict[str, dict[str, Any]] = {
    OPENAI: {
        "label": "OpenAI (Responses API)",
        "needs_base_url": False,
        "default_base_url": "",
        # models.dev provider id used to suggest model names in Settings.
        "catalog": "openai",
        "example_model": "gpt-5-mini-2025-08-07",
        "key_placeholder": "sk-...",
        "key_hint": (
            "Create a secret key on the OpenAI platform. A ChatGPT "
            "subscription does not include an API key."
        ),
        "key_url": "https://platform.openai.com/api-keys",
        "key_link_label": "OpenAI API keys",
    },
    OPENAI_COMPATIBLE: {
        "label": "OpenAI-compatible (Chat Completions)",
        "needs_base_url": True,
        "default_base_url": "https://openrouter.ai/api/v1",
        "catalog": "",  # inferred from the base URL; see catalog_for()
        "example_model": "openai/gpt-4o-mini",
        "key_placeholder": "sk-or-...",
        "key_hint": (
            "Use the key from that service. A local server such as Ollama "
            "needs no key."
        ),
        "key_url": "https://openrouter.ai/keys",
        "key_link_label": "OpenRouter keys",
    },
    GEMINI: {
        "label": "Google Gemini",
        "needs_base_url": False,
        "default_base_url": "",
        "catalog": "google",
        "example_model": "gemini-3.6-flash",
        "key_placeholder": "AIza...",
        "key_hint": (
            "Create a key in Google AI Studio and paste it here. A Gemini "
            "Pro or Advanced subscription in the Gemini app does not include "
            "an API key. Then set the model to gemini-3.6-flash, save, and "
            "choose this provider under AI Extraction. Gemini reads the "
            "video and the on-screen text. Set Speech to Text to Off, "
            "because Gemini cannot transcribe audio."
        ),
        "key_url": "https://aistudio.google.com/apikey",
        "key_link_label": "Google AI Studio",
    },
    ANTHROPIC: {
        "label": "Anthropic (Claude)",
        "needs_base_url": False,
        "default_base_url": "",
        "catalog": "anthropic",
        "example_model": "claude-sonnet-4-5",
        "key_placeholder": "sk-ant-...",
        "key_hint": "Create a key in the Anthropic console.",
        "key_url": "https://console.anthropic.com/settings/keys",
        "key_link_label": "Anthropic console",
    },
}

# Hosts whose OpenAI-compatible endpoints we recognise, so Settings can suggest
# their model names. Purely a convenience: an unrecognised host still works,
# the model name is just typed by hand.
_COMPATIBLE_CATALOGS = {
    "openrouter.ai": "openrouter",
    "api.groq.com": "groq",
    "api.deepseek.com": "deepseek",
    "api.mistral.ai": "mistral",
    "api.x.ai": "xai",
    "api.together.xyz": "togetherai",
    "api.cerebras.ai": "cerebras",
}

# Attribution headers OpenRouter uses for its dashboards. Harmless elsewhere,
# and they carry no secrets.
_OPENAI_COMPATIBLE_HEADERS = {
    "HTTP-Referer": "https://github.com/pickeld/pick-a-recipe",
    "X-Title": "Pick-a-Recipe",
}

_MAX_PROVIDERS = 20
_ID_RE = re.compile(r"[^a-z0-9]+")


class ProviderConfigError(ValueError):
    """A provider record is not usable as configured."""


@dataclass(frozen=True)
class AiProvider:
    """One configured way to reach a model."""

    id: str
    name: str
    api_type: str
    api_key: str = ""
    base_url: str = ""
    model: str = ""

    @property
    def label(self) -> str:
        return self.name or self.id

    def catalog(self) -> str:
        """models.dev provider id whose models to suggest, or '' for none."""
        spec = API_TYPES.get(self.api_type) or {}
        if spec.get("catalog"):
            return str(spec["catalog"])
        return catalog_for_base_url(self.base_url)


def catalog_for_base_url(base_url: str) -> str:
    """The models.dev provider behind an OpenAI-compatible base URL, if known."""
    from urllib.parse import urlparse

    host = (urlparse(base_url or "").hostname or "").lower()
    return _COMPATIBLE_CATALOGS.get(host, "")


def slugify(name: str) -> str:
    """A stable, readable id for a provider named by the user."""
    slug = _ID_RE.sub("-", (name or "").strip().lower()).strip("-")
    return slug[:48] or f"provider-{uuid.uuid4().hex[:8]}"


# ===== Registry =====

def _coerce(record: Any) -> AiProvider | None:
    """One stored record as an AiProvider, or None when it is unusable."""
    if not isinstance(record, dict):
        return None
    api_type = str(record.get("api_type") or "").strip()
    if api_type not in API_TYPES:
        return None
    name = str(record.get("name") or "").strip()
    provider_id = str(record.get("id") or "").strip() or slugify(name)
    return AiProvider(
        id=provider_id,
        name=name or provider_id,
        api_type=api_type,
        api_key=str(record.get("api_key") or "").strip(),
        base_url=str(record.get("base_url") or "").strip().rstrip("/"),
        model=str(record.get("model") or "").strip(),
    )


def parse_providers(raw: str) -> list[AiProvider]:
    """Providers from the stored JSON, skipping anything malformed.

    A single bad record must not take Settings down, so this drops what it
    cannot read rather than raising.
    """
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("[AI] Stored provider list is not valid JSON; ignoring it.")
        return []
    if not isinstance(decoded, list):
        return []

    providers: list[AiProvider] = []
    seen: set[str] = set()
    for record in decoded[:_MAX_PROVIDERS]:
        provider = _coerce(record)
        if provider is None or provider.id in seen:
            continue
        seen.add(provider.id)
        providers.append(provider)
    return providers


class ProviderModelRequired(ProviderConfigError):
    """A provider is being saved without a model name."""

    code = "provider_model_required"

    def __init__(self, name: str):
        self.provider_name = name
        super().__init__(
            f"Provider {name!r} needs a model name. Set its default model, "
            f"or remove the provider, then save again.")


def require_models(records: list) -> list:
    """Records worth saving: empty template rows dropped, named ones checked.

    A row with neither a name nor a model is a template the user never filled
    in. A named row with no model would fail every import, so it is refused.

    Raises:
        ProviderModelRequired: for the first named row without a model.
    """
    kept = []
    for record in records:
        if not isinstance(record, dict):
            kept.append(record)
            continue
        name = str(record.get("name") or "").strip()
        model = str(record.get("model") or "").strip()
        if not name and not model:
            continue
        if not model:
            raise ProviderModelRequired(name)
        kept.append(record)
    return kept


def serialize_providers(providers: list[AiProvider]) -> str:
    return json.dumps([asdict(p) for p in providers], ensure_ascii=False)


# The registry an install predating this feature gets, built from the settings
# it already has. Derived on read rather than written on import: a first run
# that never opens Settings should not silently rewrite its own config.
def _legacy_providers(cfg) -> list[AiProvider]:
    candidates = [
        AiProvider(
            id="openai", name="OpenAI", api_type=OPENAI,
            api_key=cfg.OPENAI_API_KEY, model=cfg.OPENAI_MODEL,
        ),
        AiProvider(
            id="gemini", name="Google Gemini", api_type=GEMINI,
            api_key=cfg.GEMINI_API_KEY, model=cfg.GEMINI_MODEL,
        ),
        AiProvider(
            id="openrouter", name="OpenRouter", api_type=OPENAI_COMPATIBLE,
            api_key=cfg.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            model=cfg.OPENROUTER_MODEL,
        ),
    ]
    selected = (cfg.LLM_PROVIDER or "").strip().lower()
    # Keep the one in use even without a key, so Settings opens on the provider
    # the operator chose rather than on an empty list.
    return [p for p in candidates if p.api_key or p.id == selected]


def load_providers(cfg=None) -> list[AiProvider]:
    """Every configured provider, newest schema first, legacy settings second."""
    if cfg is None:
        from config import config as cfg  # noqa: PLW0127
    stored = parse_providers(cfg.AI_PROVIDERS)
    return stored if stored else _legacy_providers(cfg)


# A provider saved with a blank model used to fail every import (2026-12-04
# incident). Where the record maps onto one of the pre-registry settings, its
# *_model value is a known-good stand-in. Chosen by what the provider is, not
# by its id: an id is only a slug and can outlive a change of provider kind.
def legacy_model_key(provider: AiProvider) -> str | None:
    """The legacy config key whose model a blank provider falls back to, if any."""
    if provider.api_type == OPENAI:
        return "openai_model"
    if provider.api_type == GEMINI:
        return "gemini_model"
    if (provider.api_type == OPENAI_COMPATIBLE
            and catalog_for_base_url(provider.base_url) == "openrouter"):
        return "openrouter_model"
    return None


def fallback_model(provider: AiProvider, cfg) -> tuple[str, str] | None:
    """(config key, model) standing in for this provider's blank model, or None."""
    key = legacy_model_key(provider)
    if provider.model or not key:
        return None
    model = str(getattr(cfg, key.upper(), "") or "").strip()
    return (key, model) if model else None


_warned_fallbacks: set[tuple[str, str]] = set()
_warned_lock = threading.Lock()


def _with_fallback_model(provider: AiProvider, cfg) -> AiProvider:
    """``provider`` with a blank model filled in from legacy settings, in memory only."""
    fallback = fallback_model(provider, cfg)
    if fallback is None:
        return provider
    key, model = fallback
    with _warned_lock:
        first = (provider.id, model) not in _warned_fallbacks
        _warned_fallbacks.add((provider.id, model))
    if first:
        logger.warning(
            "[AI] Provider %r has no model name set; using %r from %s. "
            "Set a model under Settings -> AI Providers.",
            provider.label, model, key,
        )
    return replace(provider, model=model)


def blank_model_notice(cfg=None) -> dict | None:
    """What Settings and health say when the extraction provider has no model.

    None when the selected provider has a model (or none is selected at all).
    """
    if cfg is None:
        from config import config as cfg  # noqa: PLW0127
    try:
        provider = selected_provider(cfg, fill_blank_model=False)
    except ProviderConfigError:
        return None
    if provider.model:
        return None
    # The extraction override wins over the provider's model (model_choice), so
    # when it is set that is the model imports actually use, not the fallback.
    override = (cfg.AI_EXTRACTION_MODEL or "").strip()
    fallback = None if override else fallback_model(provider, cfg)
    return {
        "provider_id": provider.id,
        "provider": provider.label,
        "override_model": override or None,
        "fallback_model": fallback[1] if fallback else None,
        "fallback_key": fallback[0] if fallback else None,
    }


def selected_provider(cfg=None, *, fill_blank_model: bool = True) -> AiProvider:
    """The provider configured for recipe extraction.

    A blank model is filled from the matching legacy setting (see
    ``fallback_model``) unless ``fill_blank_model`` is off. The filled model
    lives only on the returned copy; the stored registry is left as it was.

    Raises:
        ProviderConfigError: nothing is configured, or the selection points at
            a provider that no longer exists and there is no obvious stand-in.
    """
    if cfg is None:
        from config import config as cfg  # noqa: PLW0127
    providers = load_providers(cfg)
    if not providers:
        raise ProviderConfigError(
            "No AI provider is configured. Add one under Settings -> AI Providers."
        )

    wanted = (cfg.AI_EXTRACTION_PROVIDER or cfg.LLM_PROVIDER or "").strip()
    by_id = {p.id: p for p in providers}
    if wanted in by_id:
        chosen = by_id[wanted]
    else:
        if wanted:
            logger.warning(
                "[AI] Extraction provider %r is not configured; using %r instead.",
                wanted, providers[0].id,
            )
        chosen = providers[0]
    return _with_fallback_model(chosen, cfg) if fill_blank_model else chosen


def model_choice(cfg=None) -> tuple[AiProvider, str, str | None]:
    """The provider and model for recipe work, plus the config key the model lives in.

    One choice covers extraction, Sous Chef and imports; speech to text is
    configured separately because it can also run locally or not at all.
    The key is None when the model is the provider's own, so a fallback is
    remembered on the provider record rather than on an override never set.
    """
    if cfg is None:
        from config import config as cfg  # noqa: PLW0127
    provider = selected_provider(cfg)
    model = (cfg.AI_EXTRACTION_MODEL or "").strip()
    return provider, model or provider.model, "ai_extraction_model" if model else None


def describe(provider: AiProvider) -> str:
    """A one-line, secret-free summary for logs and health output."""
    spec = API_TYPES.get(provider.api_type) or {}
    where = f" at {provider.base_url}" if provider.base_url else ""
    return f"{provider.label} [{spec.get('label', provider.api_type)}]{where}, model {provider.model!r}"


def validate(provider: AiProvider, *, require_key: bool = True) -> None:
    """Raise ProviderConfigError if this provider cannot be used as configured.

    ``require_key`` off checks only what has to be right before a request can
    even be built. A missing key is left to fail as the provider's own 401,
    which says more than a guess made here would, and it keeps a half-configured
    instance constructible instead of erroring on import.
    """
    if provider.api_type not in API_TYPES:
        raise ProviderConfigError(f"Unknown API type {provider.api_type!r}.")
    if not provider.model:
        raise ProviderConfigError(
            f"Provider {provider.label!r} has no model name set.")
    if API_TYPES[provider.api_type]["needs_base_url"] and not provider.base_url:
        raise ProviderConfigError(
            f"Provider {provider.label!r} is OpenAI-compatible, so it needs a "
            f"base URL (for example https://openrouter.ai/api/v1)."
        )
    # A local OpenAI-compatible server (Ollama, LM Studio, vLLM) legitimately
    # has no key; the hosted APIs all require one.
    if require_key and not provider.api_key and provider.api_type != OPENAI_COMPATIBLE:
        raise ProviderConfigError(
            f"Provider {provider.label!r} has no API key set.")


# ===== Talking to a provider =====

def _image_data_url(path: str) -> str:
    with open(path, "rb") as handle:
        return "data:image/jpeg;base64," + base64.standard_b64encode(handle.read()).decode("utf-8")


def _image_b64(path: str) -> str:
    with open(path, "rb") as handle:
        return base64.standard_b64encode(handle.read()).decode("utf-8")


class ToolTurnFailed(RuntimeError):
    """A tool-calling turn the provider reported as failed, incomplete or cancelled."""


class AiSession:
    """One configured provider plus the model actually being used.

    ``model`` is mutable on purpose: after a fallback the session sticks with
    the model that worked rather than re-trying the dead one on every call.
    """

    def __init__(self, provider: AiProvider | None = None, model: str | None = None):
        self._model_key: str | None = None
        if provider is None:
            provider, chosen_model, self._model_key = model_choice()
            if not model:
                model = chosen_model
        self.provider = provider
        self.model = model or self.provider.model
        # Check the model this session will call: an explicit model (the
        # extraction override, a transcription model) stands in for a blank
        # one on the provider record.
        validate(replace(self.provider, model=self.model), require_key=False)
        self._client: Any = None
        # A time.monotonic() value set by _time_limit for the requests made inside it.
        self._deadline: float | None = None
        logger.info("[AI] Using %s", describe(replace(self.provider, model=self.model)))

    # -- client ------------------------------------------------------------
    @property
    def api_type(self) -> str:
        return self.provider.api_type

    @property
    def supports_video_upload(self) -> bool:
        """Whether whole videos can be handed over instead of sampled frames."""
        return self.api_type == GEMINI

    @property
    def client(self) -> Any:
        """The SDK client for the next request.

        Under a ``_time_limit`` it makes one attempt that may take the time
        left and no more: the SDK's own retries would outlast it. Gemini has
        no per-client options; its requests get the time in their config.
        """
        client = self._base_client
        left = self._time_left()
        if left is None or self.api_type == GEMINI:
            return client
        return client.with_options(timeout=left, max_retries=0)

    @contextmanager
    def _time_limit(self, deadline: float | None):
        """Requests made inside never start or run past ``deadline`` (``time.monotonic()``)."""
        previous = self._deadline
        if deadline is not None and previous is not None:
            deadline = min(deadline, previous)
        self._deadline = previous if deadline is None else deadline
        try:
            yield
        finally:
            self._deadline = previous

    def _time_left(self) -> float | None:
        """Seconds before the deadline, None without one. ``DeadlineExceeded`` once it has passed."""
        if self._deadline is None:
            return None
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise DeadlineExceeded("deadline passed")
        return left

    @property
    def _base_client(self) -> Any:
        """The vendor SDK client, built on first use.

        Lazily, so importing this module does not require every SDK to be
        installed - only the one the configured provider actually needs.
        """
        if self._client is not None:
            return self._client
        provider = self.provider
        if provider.api_type == OPENAI:
            from openai import DefaultHttpxClient, OpenAI
            kwargs: dict[str, Any] = {"api_key": provider.api_key or "not-configured",
                                      "http_client": self._http_client(DefaultHttpxClient)}
            if provider.base_url:
                kwargs["base_url"] = provider.base_url
            self._client = OpenAI(**kwargs)
        elif provider.api_type == OPENAI_COMPATIBLE:
            from openai import DefaultHttpxClient, OpenAI
            self._client = OpenAI(
                api_key=provider.api_key or "not-configured",
                base_url=provider.base_url,
                default_headers=dict(_OPENAI_COMPATIBLE_HEADERS),
                http_client=self._http_client(DefaultHttpxClient),
            )
        elif provider.api_type == GEMINI:
            from google import genai
            from google.genai import types
            try:
                import httpx2 as httpx_module
            except ImportError:  # pragma: no cover - older SDK installs
                import httpx as httpx_module
            self._client = genai.Client(
                api_key=provider.api_key,
                # The SDK's own client follows redirects; this one does too, except under a deadline.
                http_options=types.HttpOptions(
                    httpx_client=self._http_client(httpx_module.Client, follow_redirects=True)),
            )
        elif provider.api_type == ANTHROPIC:
            try:
                from anthropic import Anthropic, DefaultHttpxClient
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise ProviderConfigError(
                    "The 'anthropic' package is not installed, so an Anthropic "
                    "provider cannot be used. Install it, or point this provider "
                    "at an OpenAI-compatible gateway instead."
                ) from exc
            self._client = Anthropic(
                api_key=provider.api_key,
                http_client=self._http_client(DefaultHttpxClient),
                **({"base_url": provider.base_url} if provider.base_url else {}),
            )
        else:  # pragma: no cover - validate() rejects this first
            raise ProviderConfigError(f"Unknown API type {provider.api_type!r}.")
        return self._client

    def _http_client(self, base: type, **client_kwargs: Any) -> Any:
        """The SDK's own HTTP client, following no redirect under a ``_time_limit``.

        A redirect is a second request the time left was never computed for.
        """
        session = self

        class _Client(base):  # type: ignore[misc, valid-type]
            def send(self, request, **kwargs):
                if session._deadline is not None:
                    kwargs["follow_redirects"] = False
                return super().send(request, **kwargs)

        return _Client(**client_kwargs)

    # -- calls -------------------------------------------------------------
    def _run(self, call: Callable[[str], str], *, private: bool = False) -> str:
        """Run ``call`` against the model, falling back if it has been retired."""
        result, used_model = call_with_model_fallback(
            self.api_type, self.model, call,
            persist_model=self._remember_model,
            provider_label=self.provider.label,
            deadline=self._deadline, private=private,
        )
        # An answer that arrives after the deadline is not one, and its model is not kept.
        self._time_left()
        self.model = used_model
        return result

    def _run_pinned(self, call: Callable[[str], Any]) -> Any:
        """Run ``call`` against this session's model, retrying transient errors only.

        A tool turn must not fall back: a model that rejects tools would
        otherwise be swapped out and the swap written to config, and a mid-loop
        switch would replay one model's reasoning items to another.
        """
        return _call_with_transient_retry(call, self.model, self.api_type, self._deadline)

    def _remember_model(self, model: str) -> None:
        """Write a model that worked back to where the failing one was set."""
        try:
            from config import config, set_config_value
            if self._model_key:
                set_config_value(self._model_key, model)
                config.reload()
                return
            providers = load_providers(config)
            updated = [
                AiProvider(**{**asdict(p), "model": model}) if p.id == self.provider.id else p
                for p in providers
            ]
            set_config_value("ai_providers", serialize_providers(updated))
            config.reload()
        except Exception as exc:
            logger.warning("[AI] Could not persist working model %r: %s", model, describe_error(exc))

    def complete_json(
        self,
        system_prompt: str,
        user_content: str,
        *,
        schema_name: str | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_model: type | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
        private: bool = False,
    ) -> str:
        """A text prompt answered as JSON conforming to the given schema.

        ``max_tokens`` caps the answer (reasoning included, where the model
        reasons); None leaves each dialect's default. With a ``deadline``
        (``time.monotonic()``) no request starts after it, each one may take
        only the time left, and an answer that arrives later raises
        ``DeadlineExceeded``. ``private``: the prompt holds what a user typed,
        so retries and fallbacks log only the exception type and HTTP status.
        """
        with self._time_limit(deadline):
            return self._run(lambda model: _TEXT_CALLS[self.api_type](
                self, model, system_prompt, user_content,
                schema_name, json_schema, schema_model, max_tokens,
            ), private=private)

    def complete_json_with_images(
        self,
        prompt: str,
        image_paths: list[str],
        *,
        schema_name: str | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_model: type | None = None,
        detail: str = "low",
        label_images: bool = False,
    ) -> str:
        """A vision prompt over local JPEG files, answered as JSON.

        ``label_images`` interleaves "[Image N]" markers, which is what frame
        selection needs to be able to name the frame it picked.
        """
        return self._run(lambda model: _IMAGE_CALLS[self.api_type](
            self, model, prompt, image_paths, schema_name, json_schema,
            schema_model, detail, label_images,
        ))

    def complete_json_with_video(
        self,
        prompt: str,
        video_path: str,
        *,
        schema_name: str | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_model: type | None = None,
    ) -> str:
        """Hand a whole video over. Only providers with ``supports_video_upload``."""
        if not self.supports_video_upload:
            raise ProviderConfigError(
                f"{self.provider.label} cannot read a video directly; "
                f"extract frames instead."
            )
        return self._run(lambda model: _gemini_video(
            self, model, prompt, video_path, schema_model))

    def run_tools(
        self,
        system_prompt: str,
        user_content: str,
        tools: list[dict[str, Any]],
        handlers: dict[str, Callable[[dict], dict]],
        *,
        max_turns: int = 4,
        max_calls: int = 40,
        deadline: float | None = None,
    ) -> list[dict]:
        """Let the model call ``tools`` until it answers without one.

        ``tools`` use the Anthropic shape (name, description, input_schema)
        and are converted per dialect. Each model turn runs on this session's
        model with transient retries only: no model fallback, and any other
        error propagates. Stops after ``max_turns`` model turns. With a
        ``deadline`` (``time.monotonic()``) no turn and no tool call starts
        after it, each turn may take only the time left, and a turn that fails
        once it has passed ends the loop with the calls already made. Handlers
        get string arguments trimmed to ``_TOOL_ARG_CHARS``. Returns
        ``[{tool, args, result}]``; calls past ``max_calls`` or the deadline
        are not run and are summed up in last records.
        """
        log = _ToolLog(handlers, max_calls, deadline)
        try:
            with self._time_limit(deadline):
                _TOOL_LOOPS[self.api_type](self, system_prompt, user_content, tools, log, max_turns)
        except Exception:
            if not log.expired():
                raise
            logger.info("[AI] Tool loop stopped at its deadline")
        return log.finish()


# -- per-dialect implementations ------------------------------------------
# Kept as module-level functions rather than AiSession methods so each dialect
# reads as one self-contained thing, and adding a fifth is a local change.

def _openai_text(session, model, system_prompt, user_content,
                 schema_name, json_schema, schema_model, max_tokens=None) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "input": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    if max_tokens:
        kwargs["max_output_tokens"] = max_tokens
    if json_schema is not None and schema_name:
        kwargs["text"] = {"format": {
            "type": "json_schema", "name": schema_name,
            "strict": True, "schema": json_schema,
        }}
    return session.client.responses.create(**kwargs).output_text or ""


def _openai_images(session, model, prompt, image_paths, schema_name,
                   json_schema, schema_model, detail, label_images) -> str:
    content: list[dict] = [{"type": "input_text", "text": prompt}]
    for index, path in enumerate(image_paths):
        content.append({
            "type": "input_image",
            "image_url": _image_data_url(path),
            "detail": detail,
        })
        if label_images:
            content.append({"type": "input_text", "text": f"[Image {index}]"})

    kwargs: dict[str, Any] = {
        "model": model,
        "input": [{"role": "user", "content": content}],
    }
    if json_schema is not None and schema_name:
        kwargs["text"] = {"format": {
            "type": "json_schema", "name": schema_name,
            "strict": True, "schema": json_schema,
        }}
    return session.client.responses.create(**kwargs).output_text or ""


def _chat_messages(prompt, image_paths, detail, label_images) -> list[dict]:
    content: list[dict] = [{"type": "text", "text": prompt}]
    for index, path in enumerate(image_paths):
        content.append({
            "type": "image_url",
            "image_url": {"url": _image_data_url(path), "detail": detail},
        })
        if label_images:
            content.append({"type": "text", "text": f"[Image {index}]"})
    return [{"role": "user", "content": content}]


def _compatible_text(session, model, system_prompt, user_content,
                     schema_name, json_schema, schema_model, max_tokens=None) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    if max_tokens:
        kwargs["max_tokens"] = max_tokens
    if json_schema is not None and schema_name:
        kwargs["response_format"] = {"type": "json_schema", "json_schema": {
            "name": schema_name, "strict": True, "schema": json_schema,
        }}
    resp = session.client.chat.completions.create(**kwargs)
    return extract_json(resp.choices[0].message.content or "")


def _compatible_images(session, model, prompt, image_paths, schema_name,
                       json_schema, schema_model, detail, label_images) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": _chat_messages(prompt, image_paths, detail, label_images),
    }
    if json_schema is not None and schema_name:
        kwargs["response_format"] = {"type": "json_schema", "json_schema": {
            "name": schema_name, "strict": True, "schema": json_schema,
        }}
    resp = session.client.chat.completions.create(**kwargs)
    return extract_json(resp.choices[0].message.content or "")


def _gemini_config(schema_model, max_tokens=None):
    from google.genai import types

    if schema_model is None:
        return None
    return types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=to_gemini_json_schema(schema_model),
        **({"max_output_tokens": max_tokens} if max_tokens else {}),
    )


def _gemini_timed(session, config):
    """``config`` with the time left as its HTTP timeout, under a deadline."""
    left = session._time_left()
    if left is None:
        return config
    from google.genai import types

    http = types.HttpOptions(timeout=max(1, int(left * 1000)))
    if config is None:
        return types.GenerateContentConfig(http_options=http)
    return config.model_copy(update={"http_options": http})


def _gemini_text(session, model, system_prompt, user_content,
                 schema_name, json_schema, schema_model, max_tokens=None) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "contents": f"{system_prompt}\n\n{user_content}",
    }
    generate_config = _gemini_timed(session, _gemini_config(schema_model, max_tokens))
    if generate_config is not None:
        kwargs["config"] = generate_config
    resp = session.client.models.generate_content(**kwargs)
    return extract_json(resp.text or "")


def _gemini_images(session, model, prompt, image_paths, schema_name,
                   json_schema, schema_model, detail, label_images) -> str:
    from google.genai import types

    parts = []
    for index, path in enumerate(image_paths):
        with open(path, "rb") as handle:
            parts.append(types.Part.from_bytes(data=handle.read(), mime_type="image/jpeg"))
        if label_images:
            parts.append(types.Part.from_text(text=f"[Image {index}]"))
    parts.append(types.Part.from_text(text=prompt))

    kwargs: dict[str, Any] = {
        "model": model,
        "contents": [types.Content(role="user", parts=parts)],
    }
    generate_config = _gemini_config(schema_model)
    if generate_config is not None:
        kwargs["config"] = generate_config
    resp = session.client.models.generate_content(**kwargs)
    return extract_json(resp.text or "")


def _gemini_video(session, model, prompt, video_path, schema_model) -> str:
    import time

    from google.genai import types

    client = session.client
    video_file = client.files.upload(file=video_path)
    while video_file.state and video_file.state.name == "PROCESSING":
        time.sleep(2)
        video_file = client.files.get(name=video_file.name or "")
    if video_file.state and video_file.state.name == "FAILED":
        raise RuntimeError(f"Video processing failed: {video_file.state}")

    kwargs: dict[str, Any] = {
        "model": model,
        "contents": [types.Content(role="user", parts=[
            types.Part.from_uri(
                file_uri=video_file.uri or "",
                mime_type=video_file.mime_type or "video/mp4",
            ),
            types.Part.from_text(text=prompt),
        ])],
    }
    generate_config = _gemini_config(schema_model)
    if generate_config is not None:
        kwargs["config"] = generate_config
    resp = client.models.generate_content(**kwargs)
    return extract_json(resp.text or "")


# Claude has no JSON-schema response format. A tool whose input schema is the
# one we want, forced with tool_choice, is the documented way to get JSON that
# conforms: the model fills in the tool arguments and we read them back.
_ANTHROPIC_MAX_TOKENS = 8192


def _anthropic_call(session, model, system_prompt, blocks,
                    schema_name, json_schema, max_tokens=None) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens or _ANTHROPIC_MAX_TOKENS,
        "messages": [{"role": "user", "content": blocks}],
    }
    if system_prompt:
        kwargs["system"] = system_prompt
    if json_schema is not None and schema_name:
        kwargs["tools"] = [{
            "name": schema_name,
            "description": "Return the result in this structure.",
            "input_schema": json_schema,
        }]
        kwargs["tool_choice"] = {"type": "tool", "name": schema_name}

    resp = session.client.messages.create(**kwargs)
    for block in resp.content or []:
        if getattr(block, "type", "") == "tool_use":
            return json.dumps(block.input, ensure_ascii=False)
    texts = [getattr(b, "text", "") for b in (resp.content or [])
             if getattr(b, "type", "") == "text"]
    return extract_json("".join(texts))


def _anthropic_text(session, model, system_prompt, user_content,
                    schema_name, json_schema, schema_model, max_tokens=None) -> str:
    return _anthropic_call(
        session, model, system_prompt,
        [{"type": "text", "text": user_content}],
        schema_name, json_schema, max_tokens,
    )


def _anthropic_images(session, model, prompt, image_paths, schema_name,
                      json_schema, schema_model, detail, label_images) -> str:
    blocks: list[dict] = []
    for index, path in enumerate(image_paths):
        blocks.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": _image_b64(path),
        }})
        if label_images:
            blocks.append({"type": "text", "text": f"[Image {index}]"})
    blocks.append({"type": "text", "text": prompt})
    return _anthropic_call(session, model, "", blocks, schema_name, json_schema)


_TEXT_CALLS: dict[str, Callable] = {
    OPENAI: _openai_text,
    OPENAI_COMPATIBLE: _compatible_text,
    GEMINI: _gemini_text,
    ANTHROPIC: _anthropic_text,
}

_IMAGE_CALLS: dict[str, Callable] = {
    OPENAI: _openai_images,
    OPENAI_COMPATIBLE: _compatible_images,
    GEMINI: _gemini_images,
    ANTHROPIC: _anthropic_images,
}


# ===== Tool loops =====
# The model asks for tools, we run them locally and hand the results back,
# until it answers without asking or the turn cap is reached. Only the
# records are returned; the caller makes its own structured call afterwards.

_TOOL_ARG_CHARS = 120
_TOOL_ARG_KEYS = 8
_TOOL_NAME_CHARS = 64


def _arg_text(value: Any) -> str:
    if not isinstance(value, str):
        value = "" if value is None else json.dumps(value, ensure_ascii=False, default=str)
    return " ".join(value.split())[:_TOOL_ARG_CHARS]


def _clean_args(args: Any) -> dict[str, str]:
    if not isinstance(args, dict):
        return {}
    return {
        str(k)[:_TOOL_ARG_CHARS]: _arg_text(v)
        for k, v in list(args.items())[:_TOOL_ARG_KEYS]
    }


class _ToolLog:
    """Runs the model's tool calls and keeps a bounded record of them."""

    def __init__(self, handlers: dict[str, Callable[[dict], dict]], max_calls: int,
                 deadline: float | None = None) -> None:
        self.handlers = handlers
        self.max_calls = max_calls
        self.deadline = deadline
        self.records: list[dict] = []
        self.dropped = 0
        self.late = 0

    def expired(self) -> bool:
        """Whether the caller's deadline has passed (checked before each turn and each call)."""
        return self.deadline is not None and time.monotonic() >= self.deadline

    def execute(self, name: Any, args: Any) -> dict:
        if self.expired():
            self.late += 1
            return {"error": "out of time"}
        if len(self.records) >= self.max_calls:
            self.dropped += 1
            return {"error": "limit reached"}
        name = str(name or "")[:_TOOL_NAME_CHARS]
        args = _clean_args(args)
        handler = self.handlers.get(name)
        if handler is None:
            result: dict = {"error": "unknown tool"}
        else:
            try:
                result = handler(args)
            except Exception as exc:
                result = {"error": type(exc).__name__}
        # Arguments, and a tool name we don't offer, are model output that can carry recipe text: never logged.
        logger.info("[AI] Tool %s (%d argument(s))%s", name if handler is not None else "<unknown>", len(args),
                    " -> error" if "error" in result else "")
        self.records.append({"tool": name, "args": args, "result": result})
        return result

    def finish(self) -> list[dict]:
        if self.dropped:
            logger.info("[AI] Tool calls over the cap of %d: %d not run",
                        self.max_calls, self.dropped)
            self.records.append({"tool": "", "args": {},
                                 "result": {"error": "limit reached", "dropped": self.dropped}})
        if self.late:
            logger.info("[AI] Tool calls after the deadline: %d not run", self.late)
            self.records.append({"tool": "", "args": {},
                                 "result": {"error": "out of time", "not_run": self.late}})
        return self.records


def _json_args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        decoded = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


# Calls asked for on the last allowed turn still run: the model never sees
# their results, but the records reach the caller's structured call.

def _anthropic_tools(session, system_prompt, user_content, tools, log: _ToolLog,
                     max_turns) -> None:
    messages: list[dict] = [{"role": "user", "content": user_content}]
    for _turn in range(max_turns):
        if log.expired():
            break
        history = list(messages)
        resp = session._run_pinned(lambda model: session.client.messages.create(
            model=model,
            max_tokens=_ANTHROPIC_MAX_TOKENS,
            system=system_prompt,
            messages=history,
            tools=tools,
        ))
        # A turn cut off at max_tokens may end in a half-written tool_use.
        if getattr(resp, "stop_reason", None) == "max_tokens":
            break
        uses = [b for b in (resp.content or []) if getattr(b, "type", "") == "tool_use"]
        if not uses:
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in uses:
            result = log.execute(block.name, block.input)
            entry = {
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result, ensure_ascii=False),
            }
            if "error" in result:
                entry["is_error"] = True
            results.append(entry)
        messages.append({"role": "user", "content": results})


def _openai_tools(session, system_prompt, user_content, tools, log: _ToolLog,
                  max_turns) -> None:
    specs = [{
        "type": "function",
        "name": tool["name"],
        "description": tool["description"],
        "parameters": tool["input_schema"],
        "strict": True,
    } for tool in tools]
    items: list[Any] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    for _turn in range(max_turns):
        if log.expired():
            break
        history = list(items)
        resp = session._run_pinned(lambda model: session.client.responses.create(
            model=model, input=history, tools=specs,
        ))
        if getattr(resp, "status", None) in ("failed", "incomplete", "cancelled"):
            # A failed turn is not a finished one; its error text stays out of the message.
            raise ToolTurnFailed(f"tool turn {resp.status}")
        output = list(resp.output or [])
        calls = [item for item in output if getattr(item, "type", "") == "function_call"]
        if not calls:
            break
        # Reasoning items have to travel back with the calls they produced.
        items.extend(output)
        for call in calls:
            result = log.execute(call.name, _json_args(call.arguments))
            items.append({
                "type": "function_call_output",
                "call_id": call.call_id,
                "output": json.dumps(result, ensure_ascii=False),
            })


def _compatible_tools(session, system_prompt, user_content, tools, log: _ToolLog,
                      max_turns) -> None:
    specs = [{"type": "function", "function": {
        "name": tool["name"],
        "description": tool["description"],
        "parameters": tool["input_schema"],
    }} for tool in tools]
    messages: list[dict] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    for _turn in range(max_turns):
        if log.expired():
            break
        history = list(messages)
        resp = session._run_pinned(lambda model: session.client.chat.completions.create(
            model=model, messages=history, tools=specs,
        ))
        message = resp.choices[0].message
        calls = list(getattr(message, "tool_calls", None) or [])
        if not calls:
            break
        messages.append({
            "role": "assistant",
            "content": message.content or "",
            "tool_calls": [{
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            } for call in calls],
        })
        for call in calls:
            result = log.execute(call.function.name, _json_args(call.function.arguments))
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, ensure_ascii=False),
            })


def _gemini_tools(session, system_prompt, user_content, tools, log: _ToolLog,
                  max_turns) -> None:
    from google.genai import types

    declarations = []
    for tool in tools:
        schema = {k: v for k, v in tool["input_schema"].items() if k != "additionalProperties"}
        declarations.append(types.FunctionDeclaration(
            name=tool["name"],
            description=tool["description"],
            parameters_json_schema=schema,
        ))
    # No response_schema here: Gemini will not combine it with function calls.
    generate_config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=[types.Tool(function_declarations=declarations)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    contents: list[Any] = [
        types.Content(role="user", parts=[types.Part.from_text(text=user_content)]),
    ]
    for _turn in range(max_turns):
        if log.expired():
            break
        history = list(contents)
        resp = session._run_pinned(lambda model: session.client.models.generate_content(
            model=model, contents=history, config=_gemini_timed(session, generate_config),
        ))
        calls = list(resp.function_calls or [])
        if not calls:
            break
        # Unchanged, so Gemini's thought signatures go back with the calls.
        contents.append(resp.candidates[0].content)
        contents.append(types.Content(role="user", parts=[
            types.Part(function_response=types.FunctionResponse(
                id=call.id,
                name=call.name,
                response=log.execute(call.name, dict(call.args or {})),
            ))
            for call in calls
        ]))


_TOOL_LOOPS: dict[str, Callable] = {
    OPENAI: _openai_tools,
    OPENAI_COMPATIBLE: _compatible_tools,
    GEMINI: _gemini_tools,
    ANTHROPIC: _anthropic_tools,
}


# ===== Speech to text =====
# Same registry, different capability: any provider speaking an OpenAI dialect
# exposes /audio/transcriptions, so a configured provider can transcribe instead
# of running Whisper on this machine.
_TRANSCRIBING_TYPES = frozenset({OPENAI, OPENAI_COMPATIBLE})


def transcription_provider(cfg=None) -> AiProvider | None:
    """The provider configured to transcribe audio, or None to run locally."""
    if cfg is None:
        from config import config as cfg  # noqa: PLW0127
    if cfg.TRANSCRIPTION_MODE != "provider":
        return None
    wanted = (cfg.TRANSCRIPTION_PROVIDER or "").strip()
    for provider in load_providers(cfg):
        if provider.id == wanted:
            return _with_fallback_model(provider, cfg)
    logger.warning(
        "[AI] Transcription provider %r is not configured; falling back to "
        "local Whisper.", wanted,
    )
    return None


def can_transcribe(provider: AiProvider) -> bool:
    """Whether this dialect exposes an audio-transcription endpoint."""
    return provider.api_type in _TRANSCRIBING_TYPES


def transcribe_audio(provider: AiProvider, audio_path: str, *,
                     model: str, language: str | None = None) -> str:
    """Transcribe a local audio file through a configured provider.

    Uses the OpenAI ``audio.transcriptions`` surface, which every
    OpenAI-compatible gateway implements at the same path.
    """
    return transcribe_audio_timed(
        provider, audio_path, model=model, language=language,
    )[0]


# Whether a transcription model can answer ``verbose_json`` with segment
# timestamps. Whisper can (OpenAI whisper-1, Groq's whisper-large-v3*, local
# faster-whisper servers). OpenAI's gpt-4o(-mini)-transcribe family documents
# json and text only. Anything else is tried once and remembered if refused.
SEGMENTS_YES = "yes"
SEGMENTS_NO = "no"
SEGMENTS_TRY = "try"

# (provider id, base URL, model) whose gateway refused verbose_json in this
# process, so later jobs go straight to the plain request.
_PLAIN_ONLY: set[tuple[str, str, str]] = set()
_PLAIN_ONLY_LOCK = threading.Lock()


def segment_support(provider: AiProvider, model: str) -> str:
    """SEGMENTS_YES, SEGMENTS_NO or SEGMENTS_TRY for this provider and model."""
    if not can_transcribe(provider):
        return SEGMENTS_NO
    # Gateways prefix the vendor ("openai/whisper-1"); the name is what counts.
    name = (model or "").strip().lower().rsplit("/", 1)[-1]
    if "whisper" in name:
        return SEGMENTS_YES
    if "transcribe" in name:
        return SEGMENTS_NO
    return SEGMENTS_TRY


def _plain_key(provider: AiProvider, model: str) -> tuple[str, str, str]:
    return (provider.id, (provider.base_url or "").strip(), (model or "").strip())


def _refused_request(exc: Exception) -> bool:
    """A 400 or 422: the gateway refused the request as sent, not the audio."""
    return getattr(exc, "status_code", None) in (400, 422)


def transcribe_audio_timed(provider: AiProvider, audio_path: str, *,
                           model: str, language: str | None = None,
                           ) -> tuple[str, list[dict] | None]:
    """The transcript and its timed segments, or None when there are none.

    Segments are ``[{"start": seconds, "text": str}]``, the shape local
    Whisper gives (Transcriber.segments). They are asked for only where the
    model can give them (see segment_support). A gateway that refuses the
    timed request gets the plain one, and is not asked again in this process.
    A malformed answer means no segments, never a failed transcription.
    """
    if not can_transcribe(provider):
        raise ProviderConfigError(
            f"{provider.label} does not offer audio transcription. Pick a "
            f"provider with an OpenAI-compatible audio endpoint, or transcribe "
            f"locally."
        )
    session = AiSession(provider, model=model)
    key = _plain_key(provider, model)
    with _PLAIN_ONLY_LOCK:
        plain_only = key in _PLAIN_ONLY
    if segment_support(provider, model) != SEGMENTS_NO and not plain_only:
        try:
            result = _create_transcription(
                session, audio_path, model, language, timed=True,
            )
        except Exception as exc:
            if not _refused_request(exc):
                raise
            logger.info(
                "[Transcribe] %s refused timestamps for %s (HTTP %s); "
                "retrying without them.",
                provider.label, model, getattr(exc, "status_code", "?"),
            )
            text = _transcript_text(_create_transcription(
                session, audio_path, model, language, timed=False,
            ))
            # Only now: the plain request worked, so timestamps were the cause.
            with _PLAIN_ONLY_LOCK:
                _PLAIN_ONLY.add(key)
            return text, None
        segments = remote_segments(result)
        text = _transcript_text(result)
        if not text and segments:
            text = " ".join(seg["text"] for seg in segments)
        logger.info(
            "[Transcribe] %s returned %s timed segments.",
            provider.label, len(segments) if segments else "no",
        )
        return text, segments
    result = _create_transcription(session, audio_path, model, language, timed=False)
    return _transcript_text(result), None


def _create_transcription(session: AiSession, audio_path: str, model: str,
                          language: str | None, *, timed: bool) -> Any:
    with open(audio_path, "rb") as handle:
        kwargs: dict[str, Any] = {"model": model, "file": handle}
        if language:
            kwargs["language"] = language
        if timed:
            kwargs["response_format"] = "verbose_json"
            kwargs["timestamp_granularities"] = ["segment"]
        return session.client.audio.transcriptions.create(**kwargs)


def _field(item: Any, name: str) -> Any:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _transcript_text(result: Any) -> str:
    # The SDK returns an object for JSON response formats and a plain
    # string when the gateway answers with text.
    if isinstance(result, str):
        return result.strip()
    text = _field(result, "text")
    return (text if isinstance(text, str) else str(result or "")).strip()


def remote_segments(result: Any) -> list[dict] | None:
    """``segments[].start/text`` of a verbose_json answer, or None.

    Any malformed segment (a start that is not a finite number >= 0, starts
    going backwards, text that is not a string) drops them all: a wrong time
    is worse than none. Empty segments are skipped, as with local Whisper.
    """
    raw = _field(result, "segments") if not isinstance(result, str) else None
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    out: list[dict] = []
    last = 0.0
    for seg in raw:
        start, text = _field(seg, "start"), _field(seg, "text")
        if isinstance(start, bool) or not isinstance(start, (int, float)):
            return None
        start = float(start)
        if not math.isfinite(start) or start < 0 or start < last:
            return None
        if not isinstance(text, str):
            return None
        last = start
        text = text.strip()
        if text:
            out.append({"start": round(start, 2), "text": text})
    return out or None
