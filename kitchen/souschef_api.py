"""Sous Chef endpoints: /api/kitchen/souschef/* plus per-recipe AI helpers."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any

from flask import jsonify, request

from kitchen import recipes_api, souschef, translate
from kitchen.convert import convert_recipe_text
from kitchen.recipes import update_recipe, get_recipe
from kitchen.web import KitchenError, arg_float, body, current_account, current_user, notify, protected_blueprint

bp = protected_blueprint("kitchen_souschef", __name__)

_busy: set[str] = set()
_busy_lock = threading.Lock()


@contextmanager
def _one_at_a_time():
    """One AI request per user at a time; they are slow and cost money."""
    user = current_user()
    with _busy_lock:
        if user in _busy:
            raise KitchenError("Sous Chef is still working on your last request", 429, retry_after=5)
        _busy.add(user)
    try:
        yield user
    except souschef.SousChefUnavailable as exc:
        code = "ai_not_configured" if isinstance(exc, souschef.SousChefNotConfigured) else "ai_failed"
        raise KitchenError(str(exc), 503, code=code) from exc
    finally:
        with _busy_lock:
            _busy.discard(user)


# Questions per user: (how many, per seconds). Each one that passes validation counts,
# answered or not, since a failed call may still have cost a provider request.
# In memory, like job_intake's import limit: one process, and a restart may forget.
ASK_LIMITS = ((10, 60.0), (100, 86_400.0))
_asked: dict[str, deque] = {}
_asked_lock = threading.Lock()


def _take_ask_slot(user: str) -> None:
    """Count one question, or refuse it with 429 and Retry-After when a window is full."""
    longest = max(window for _, window in ASK_LIMITS)
    with _asked_lock:
        now = time.monotonic()
        for name, times in list(_asked.items()):
            while times and now - times[0] >= longest:
                times.popleft()
            if not times:
                del _asked[name]
        times = _asked.setdefault(user, deque())
        wait = 0.0
        for limit, window in ASK_LIMITS:
            recent = [t for t in times if now - t < window]
            if len(recent) >= limit:
                wait = max(wait, window - (now - recent[-limit]))
        if wait:
            raise KitchenError("Too many questions; try again later", 429, retry_after=max(1, math.ceil(wait)))
        times.append(now)


def _reset_ask_limits() -> None:
    """Tests only."""
    with _asked_lock:
        _asked.clear()


def _strings(value: Any, limit: int = 60) -> list[str]:
    if isinstance(value, str):
        value = [v for v in value.replace("\n", ",").split(",")]
    if not isinstance(value, list):
        return []
    out = []
    for v in value[:limit]:
        text = " ".join(str(v).split())[:80]
        if text:
            out.append(text)
    return out


def _int_or_none(value: Any, lo: int, hi: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        raise KitchenError("expected a number")


def _diets(value: Any) -> list[str]:
    return [d for d in _strings(value, 5) if d in souschef.DIETS]


@bp.get("/souschef/diets")
def diets():
    return jsonify({"diets": list(souschef.DIETS)})


@bp.post("/souschef/suggest")
def suggest():
    data = body()
    history = data.get("history") if isinstance(data.get("history"), list) else []
    use_ai = data.get("ai", True) is not False
    kwargs = dict(
        on_hand=_strings(data.get("ingredients")),
        message=str(data.get("message") or "")[:1000],
        history=history[-10:],
        max_minutes=_int_or_none(data.get("max_minutes"), 5, 1440),
        diets=_diets(data.get("diets")),
        tags=_strings(data.get("tags"), 10),
        lang=str(data.get("lang") or "")[:10] or None,
    )
    if not use_ai:
        return jsonify(souschef.suggest(username=current_user(), use_ai=False, **kwargs))
    with _one_at_a_time() as user:
        return jsonify(souschef.suggest(username=user, **kwargs))


@bp.post("/souschef/invent")
def invent():
    data = body()
    with _one_at_a_time() as user:
        draft = souschef.invent(
            username=user, on_hand=_strings(data.get("ingredients")),
            message=str(data.get("message") or "")[:1000],
            diets=_diets(data.get("diets")), max_minutes=_int_or_none(data.get("max_minutes"), 5, 1440),
        )
    return jsonify({"draft": draft})


@bp.post("/souschef/save-draft")
def save_draft():
    """{"draft": {...}} -> 201 {"id"}. An ``Idempotency-Key`` makes a replay answer with the first save's id."""
    import job_intake

    data = body()
    draft = data.get("draft")
    if not isinstance(draft, dict) or not str(draft.get("name") or "").strip():
        raise KitchenError("draft recipe required")
    key = request.headers.get("Idempotency-Key", "").strip()
    if key and not job_intake.valid_key(key):
        raise KitchenError("Idempotency-Key must be 8-128 letters, digits, - or _")
    owner = f"souschef:{current_account()}"
    if key:
        state, earlier = job_intake.claim(owner, key)
        if state == "replay":
            return jsonify(earlier), 201, {"Idempotent-Replayed": "true"}
        if state in ("busy", "full"):
            raise KitchenError(
                "A save with this Idempotency-Key is still running" if state == "busy"
                else "The server is busy; try again shortly",
                409 if state == "busy" else 503, retry_after=5 if state == "busy" else 60)
    try:
        # Grounding runs here, on the final edited draft (see souschef.ground_draft): the facts are
        # made by the server just now, so they are the only ones saved.
        with _one_at_a_time() as user:
            recipe_id = souschef.save_draft(draft, created_by=user)
    except BaseException:
        if key:
            job_intake.release(owner, key)
        raise
    answer = {"id": recipe_id}
    if key:
        job_intake.finish(owner, key, answer)
    notify("recipes", id=recipe_id)
    return jsonify(answer), 201


@bp.post("/souschef/substitute")
def substitute():
    data = body()
    food = " ".join(str(data.get("food") or "").split())
    if not food:
        raise KitchenError("food required")
    with _one_at_a_time():
        options = souschef.substitute(food, data.get("recipe_id") or None)
    return jsonify({"options": options})


@bp.post("/souschef/plan-week")
def plan_week():
    data = body()
    start, end = data.get("start"), data.get("end")
    if not start or not end:
        start, end = souschef.week_bounds()
    slots = [s for s in _strings(data.get("slots"), 4) if s in ("breakfast", "lunch", "dinner", "snack")]
    with _one_at_a_time() as user:
        return jsonify(souschef.plan_week(
            username=user, start=start, end=end, slots=slots or ["dinner"],
            message=str(data.get("message") or "")[:1000],
        ))


@bp.post("/souschef/plan-week/apply")
def apply_plan():
    data = body()
    assignments = data.get("assignments")
    if not isinstance(assignments, list):
        raise KitchenError("assignments required")
    added = souschef.apply_plan(assignments, servings=data.get("servings"), created_by=current_user())
    notify("plan")
    return jsonify({"added": added})


@bp.post("/recipes/<recipe_id>/ai/review")
def review(recipe_id: str):
    with _one_at_a_time():
        return jsonify(souschef.review_recipe(recipe_id))


@bp.post("/recipes/<recipe_id>/ai/ask")
def ask_step(recipe_id: str):
    """{"step": 0-based index, "question": str, "lang": "en" | "he"} -> {"answer": str}.

    Takes ?servings= and ?units= like GET /recipes/<id>, so amounts match what cook mode shows.
    Neither the question nor the answer is logged.
    """
    data = body()
    question = " ".join(str(data.get("question") or "").split())
    if not question:
        raise KitchenError("question required")
    if len(question) > souschef.ASK_QUESTION_MAX:
        raise KitchenError(f"question is longer than {souschef.ASK_QUESTION_MAX} characters")
    step = data.get("step")
    if isinstance(step, bool) or not isinstance(step, int):
        raise KitchenError("step must be a number")
    lang = str(data.get("lang") or "")
    if lang not in ("en", "he"):
        raise KitchenError("lang must be en or he")
    user = current_user()
    # The same read as GET /recipes/<id>: 404 when the caller can't see it.
    recipe = get_recipe(recipe_id, username=user, servings=arg_float("servings"), units=recipes_api.units_arg())
    if not 0 <= step < len(recipe["steps"]):
        raise KitchenError("no such step")
    _take_ask_slot(user)
    with _one_at_a_time():
        answer = souschef.ask_step(recipe, step, question, lang=lang)
    return jsonify({"answer": answer}), 200, {"Cache-Control": "no-store"}


@bp.post("/recipes/<recipe_id>/ai/chat")
def chat_about_recipe(recipe_id: str):
    """{"message": str, "history": [{"role", "text"}], "lang": "en" | "he"} -> {"reply", "proposals"}.

    Proposals are validated swaps of one ingredient; applying one is an ordinary recipe PATCH
    by the client. Takes ?servings= and ?units= like GET /recipes/<id>. Neither the message nor
    the reply is logged.
    """
    data = body()
    message = " ".join(str(data.get("message") or "").split())
    if not message:
        raise KitchenError("message required")
    if len(message) > souschef.CHAT_MESSAGE_MAX:
        raise KitchenError(f"message is longer than {souschef.CHAT_MESSAGE_MAX} characters")
    lang = str(data.get("lang") or "")
    if lang not in ("en", "he"):
        raise KitchenError("lang must be en or he")
    user = current_user()
    recipe = get_recipe(recipe_id, username=user, servings=arg_float("servings"), units=recipes_api.units_arg())
    _take_ask_slot(user)
    with _one_at_a_time():
        result = souschef.recipe_chat(recipe, message, souschef.clean_chat_history(data.get("history")), lang=lang)
    return jsonify(result), 200, {"Cache-Control": "no-store"}


@bp.post("/recipes/<recipe_id>/translations")
def translate_recipe(recipe_id: str):
    """Translate into {"lang": "en" | "he"} now, replacing a stored translation."""
    lang = str(body().get("lang") or "")
    with _one_at_a_time():
        result = translate.translate(recipe_id, lang)
    notify("recipes", recipe_id=recipe_id)
    return jsonify(result)


@bp.get("/recipes/<recipe_id>/translations/<lang>")
def get_translation(recipe_id: str, lang: str):
    """The stored translation; ?units= and ?servings= apply like GET /recipes/<id>: temperatures
    are converted and written amounts scaled."""
    units = recipes_api.units_arg()
    return jsonify(convert_recipe_text(
        translate.get_translation(recipe_id, lang, servings=arg_float("servings")), units,
    ))


@bp.delete("/recipes/<recipe_id>/translations/<lang>")
def delete_translation(recipe_id: str, lang: str):
    translate.delete_translation(recipe_id, lang)
    notify("recipes", recipe_id=recipe_id)
    return jsonify({"status": "deleted"})


@bp.post("/recipes/<recipe_id>/ai/tags")
def tags(recipe_id: str):
    data = body()
    with _one_at_a_time():
        suggested = souschef.suggest_tags(recipe_id)
    if data.get("apply") and suggested:
        recipe = get_recipe(recipe_id)
        update_recipe(recipe["id"], {"tags": recipe["tags"] + suggested})
        notify("recipes", id=recipe["id"])
    return jsonify({"tags": suggested})


@bp.post("/recipes/<recipe_id>/ai/link-steps")
def link_steps(recipe_id: str):
    with _one_at_a_time():
        updated = souschef.link_steps(recipe_id)
    notify("recipes", id=recipe_id)
    return jsonify({"updated": updated})
