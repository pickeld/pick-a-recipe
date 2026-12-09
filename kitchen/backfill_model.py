"""The model step of the library backfill (PAR-077).

One function, ``model_answer``, asks a model what ``kitchen.backfill`` needs for
a recipe: servings and keywords (the extraction's tag rules, given the library's
``existing_tags``), then the grounding pass (``convert_to_grams`` and
``lookup_food_nutrition`` bound to row indexes), optionally spelling fixes. It
works on a recipe as ``export_recipe`` writes it, so the server's ``run`` mode
and the ``answer`` command, which needs no kitchen database, ask the same
questions with the same prompts, schemas and tool loop.

``answer`` makes the file ``import`` validates, on another machine, through an
OpenAI-compatible endpoint: ``python -m kitchen.backfill answer EXPORT.json
--out ANSWERS.json --base-url URL --model MODEL``. The file is written after
every recipe, so a crash loses at most the recipe in flight; ``--resume`` skips
the recipes already in it. Nothing here is applied to a library, and the API key
is read from an environment variable and never printed or logged.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from helpers import setup_logger
from ingredient_grounding import TOOLS_SECONDS, TOTAL_SECONDS, ground_ingredients
from kitchen import backfill
from recipe_schema import to_openai_json_schema

logger = setup_logger(__name__)

# Generous: a reasoning model spends most of its budget before the JSON starts.
STRUCTURED_MAX_TOKENS = 8000
# A structured answer that does not match its schema is sent back once.
MAX_ATTEMPTS = 2
# `answer` has no one waiting; a reasoning model on a proxy is slow.
ANSWER_TOOLS_SECONDS = 300.0
ANSWER_TOTAL_SECONDS = 900.0
DEFAULT_KEY_ENV = "CLIPROXY_API_KEY"


class MalformedAnswer(Exception):
    """The model's structured answer did not match its schema twice."""


class SpellingFood(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int
    text: str


class SpellingAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    foods: list[SpellingFood]


SPELLING_JSON_SCHEMA = to_openai_json_schema(SpellingAnswer)

_SPELLING_PROMPT = """You proofread a saved recipe. Answer with JSON.
- "name": the recipe name with its spelling mistakes fixed, or "" when it has none.
- "foods": one {"index", "text"} for each ingredient whose "food" has a spelling mistake: the index
  you were given and the corrected food. Leave out every ingredient that is fine.
Fix spelling only. Never translate, rephrase, shorten, add words or change a meaning, and keep
the language of the text.
"""


def get_spelling_prompt() -> str:
    return _SPELLING_PROMPT


def _structured(session: Any, system: str, payload: dict, *, name: str, schema: dict, model: type,
                max_tokens: int, deadline: float | None) -> BaseModel:
    """One structured call, parsed strictly. An empty or off-schema answer is retried once.

    A provider error or the deadline is not an answer to correct: it propagates.
    """
    for attempt in range(MAX_ATTEMPTS):
        text = session.complete_json(
            system, json.dumps(payload, ensure_ascii=False), schema_name=name, json_schema=schema,
            schema_model=model, max_tokens=max_tokens, deadline=deadline)
        try:
            return model.model_validate_json(text, strict=True)
        except ValidationError:
            logger.warning("[Backfill] %s attempt %d was empty or off the schema", name, attempt + 1)
            payload = {**payload, "previous_attempt_error":
                       "The answer was empty or did not match the schema. Return JSON that matches it exactly."}
    raise MalformedAnswer(name)


def _grounding_recipe(rows: list[dict]) -> dict:
    """``recipeIngredients`` whose positions are the exported indexes (rows that were not given stay empty)."""
    size = max((row["index"] for row in rows), default=-1) + 1
    items: list[dict] = [{"food": "", "quantity": "", "unit": "", "notes": ""} for _ in range(size)]
    for row in rows:
        items[row["index"]] = {key: row.get(key, "") for key in ("food", "quantity", "unit", "notes")}
    return {"recipeIngredients": items}


def model_answer(session: Any, recipe: dict, *, spelling: bool = False, grounded: set[int] | None = None,
                 max_tokens: int = STRUCTURED_MAX_TOKENS, tools_seconds: float = TOOLS_SECONDS,
                 total_seconds: float = TOTAL_SECONDS) -> dict:
    """What the model says about one exported recipe: ``servings``, ``keywords``, ``facts`` by row index.

    ``grounded`` names rows that already have facts (the server's ``run`` mode); the
    grounding pass is skipped when every prompted row has them. Raises ``MalformedAnswer``
    or the provider's error; a grounding pass that fails leaves ``facts`` short, and
    ``dropped`` says which rows.
    """
    started = time.monotonic()
    deadline = started + total_seconds
    answer: dict[str, Any] = {"servings": 0, "keywords": [], "facts": {}, "dropped": []}
    if recipe["servings"] is None or not recipe["tags"]:
        parsed = _structured(session, backfill.get_backfill_prompt(), recipe, name="backfill_answer",
                             schema=backfill.ANSWER_JSON_SCHEMA, model=backfill.BackfillAnswer,
                             max_tokens=max_tokens, deadline=deadline)
        answer.update(servings=parsed.servings, keywords=list(parsed.keywords))
    rows = recipe["ingredients"]
    skip = grounded or set()
    if any(row["index"] not in skip for row in rows):
        grounding = _grounding_recipe(rows)
        ground_ingredients(grounding, session, max_tokens=max_tokens, tools_seconds=tools_seconds,
                           total_seconds=max(total_seconds - (time.monotonic() - started), 1.0))
        for row in rows:
            fact = grounding["recipeIngredients"][row["index"]].get("facts")
            if fact:
                answer["facts"][row["index"]] = fact
            else:
                answer["dropped"].append({"index": row["index"], "reason": "not grounded"})
    if spelling:
        parsed = _structured(
            session, get_spelling_prompt(),
            {"name": recipe["name"], "ingredients": [{"index": r["index"], "food": r["food"]} for r in rows]},
            name="spelling", schema=SPELLING_JSON_SCHEMA, model=SpellingAnswer, max_tokens=max_tokens,
            deadline=time.monotonic() + total_seconds)
        fixes: dict[str, Any] = {}
        if parsed.name.strip():
            fixes["name"] = parsed.name.strip()
        foods = {str(f.index): f.text.strip() for f in parsed.foods if f.text.strip()}
        if foods:
            fixes["foods"] = foods
        answer["spelling"] = fixes
    return answer


# ===== answer: the model step on another machine =====

def _write_atomic(path: str, data: dict) -> None:
    """The whole file, private, replaced in one step: a crash leaves the last complete file."""
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _read_json(path: str, what: str) -> dict:
    if os.path.getsize(path) > backfill.MAX_FILE_BYTES:
        raise ValueError(f"{what} is too large")
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{what} must be a JSON object")
    return data


def _file_entry(answer: dict, *, spelling: bool) -> dict:
    """The import format: facts as a list in row order."""
    entry = {"servings": answer["servings"], "keywords": answer["keywords"],
             "facts": [{"index": index, **fact} for index, fact in sorted(answer["facts"].items())]}
    if spelling:
        entry["spelling"] = answer.get("spelling") or {}
    return entry


def answer_export(export_path: str, out_path: str, session: Any, *, ids: list[str] | None = None,
                  limit: int | None = None, resume: bool = False, spelling: bool = False,
                  max_failures: int = 5, emit=print) -> dict:
    """Answer the recipes of an export file, appending each to ``out_path`` as it is done.

    Returns ``{"summary": {ok, failed, skipped}, "stopped": bool}``. A recipe that failed is not
    written, so ``resume`` tries it again. Stops after ``max_failures`` failures in a row.
    """
    export = _read_json(export_path, "export file")
    if export.get("format") != backfill.EXPORT_FORMAT or not isinstance(export.get("recipes"), dict):
        raise ValueError("not a backfill export file")
    done: dict[str, Any] = {}
    if os.path.exists(out_path):
        if not resume:
            raise ValueError("the output file exists: pass --resume to continue it, or remove it")
        done = _read_json(out_path, "output file")
    wanted = set(ids) if ids else None
    todo = [rid for rid in export["recipes"] if (wanted is None or rid in wanted) and rid not in done]
    skipped = sum(1 for rid in export["recipes"] if rid in done and (wanted is None or rid in wanted))
    todo = todo[:limit] if limit else todo
    summary = {"ok": 0, "failed": 0, "skipped": skipped}
    streak, stopped = 0, False
    for position, rid in enumerate(todo, 1):
        recipe = export["recipes"][rid]
        label = f"[{position}/{len(todo)}] {rid}"
        try:
            answer = model_answer(session, recipe, spelling=spelling, max_tokens=STRUCTURED_MAX_TOKENS,
                                  tools_seconds=ANSWER_TOOLS_SECONDS, total_seconds=ANSWER_TOTAL_SECONDS)
            if recipe["ingredients"] and not answer["facts"]:
                raise MalformedAnswer("no ingredient was grounded")
        except Exception as exc:
            summary["failed"] += 1
            streak += 1
            emit(f"failed {label} {type(exc).__name__}")
            if streak >= max_failures:
                stopped = True
                break
            continue
        streak = 0
        done[rid] = _file_entry(answer, spelling=spelling)
        _write_atomic(out_path, done)
        summary["ok"] += 1
        sources: dict[str, int] = {}
        for fact in answer["facts"].values():
            sources[fact["nutrition_source"]] = sources.get(fact["nutrition_source"], 0) + 1
        emit(f"ok     {label} servings={answer['servings'] or '-'} keywords={len(answer['keywords'])}"
             f" facts={len(answer['facts'])}/{len(recipe['ingredients'])}"
             f" sources={json.dumps(sources, sort_keys=True)}"
             + (f" spelling={len((answer.get('spelling') or {}).get('foods', {})) + ('name' in (answer.get('spelling') or {}))}"
                if spelling else ""))
    return {"summary": summary, "stopped": stopped}


def answer_command(args: Any) -> int:
    """``python -m kitchen.backfill answer``: build the session, run, print totals. Needs no database."""
    from ai_providers import OPENAI_COMPATIBLE, AiProvider, AiSession

    key = os.environ.get(args.api_key_env)
    if key is None:
        print(f"The environment variable {args.api_key_env} is not set.")
        return 2
    provider = AiProvider(id="backfill-answer", name="Backfill answer", api_type=OPENAI_COMPATIBLE,
                          api_key=key, base_url=args.base_url, model=args.model)
    session = AiSession(provider=provider)
    try:
        result = answer_export(args.export, args.out, session, ids=args.ids, limit=args.limit,
                               resume=args.resume, spelling=args.spelling, max_failures=args.max_failures)
    except (ValueError, OSError) as exc:
        print(f"{type(exc).__name__}: {exc}" if isinstance(exc, ValueError) else type(exc).__name__)
        return 2
    print(json.dumps({**result["summary"], "stopped": result["stopped"]}))
    print(f"Answers (recipe text inside, do not commit): {args.out}")
    return 1 if result["stopped"] else 0
