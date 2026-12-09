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

The answers file is ``{format, header, answers}``. Each answer copies its recipe's
``manifest`` from the export, so ``import`` can tell when the recipe changed since.
The ``header`` records a digest of the export's manifests and the identity of the
prompts and schemas used; ``--resume`` refuses a file whose header differs, so
answers from another export or another prompt are never mixed in.

One recipe has one absolute deadline (``ANSWER_TOTAL_SECONDS``) that the servings
call, the tool turns, the grounding call and the spelling call share.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from helpers import setup_logger
from ingredient_grounding import TOOLS_SECONDS, TOTAL_SECONDS, get_grounding_prompt, try_ground_ingredients
from ingredient_grounding import INGREDIENT_FACTS_JSON_SCHEMA
from kitchen import backfill
from llm_resilience import DeadlineExceeded, describe_error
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
# An export's ingredient rows are indexed from 0; a file is not trusted to allocate by an index.
MAX_EXPORT_ROWS = 500
ANSWERS_FORMAT = backfill.ANSWERS_FORMAT


class MalformedAnswer(Exception):
    """The model's structured answer did not match its schema twice."""


class GroundingFailed(Exception):
    """The grounding pass failed (provider error, deadline, malformed twice): retryable, not "no facts"."""


class InvalidExport(ValueError):
    """A recipe of an export file is not shaped as ``export_recipe`` writes it."""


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


def model_identity() -> str:
    """A hash of every system prompt and schema the model step uses: what makes two answers comparable."""
    material = {
        "backfill_version": backfill.BACKFILL_VERSION,
        "prompts": [backfill.get_backfill_prompt(), get_grounding_prompt(with_tools=True),
                    get_grounding_prompt(), get_spelling_prompt()],
        "schemas": [backfill.ANSWER_JSON_SCHEMA, INGREDIENT_FACTS_JSON_SCHEMA, SPELLING_JSON_SCHEMA],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def export_digest(export: dict) -> str:
    """A hash of the export's per-recipe manifests: which library state the answers are for."""
    manifests = {rid: item.get("manifest") if isinstance(item, dict) else None
                 for rid, item in sorted(export["recipes"].items())}
    return hashlib.sha256(json.dumps(manifests, sort_keys=True).encode("utf-8")).hexdigest()


def check_exported(recipe: Any) -> dict:
    """The recipe when it is shaped as ``export_recipe`` writes it, else ``InvalidExport``.

    Row indexes are bounded before anything is allocated by them.
    """
    if not isinstance(recipe, dict) or not backfill._valid_manifest(recipe.get("manifest")):
        raise InvalidExport("recipe has no valid manifest: export again")
    rows = recipe.get("ingredients")
    if not isinstance(rows, list) or len(rows) > MAX_EXPORT_ROWS:
        raise InvalidExport("recipe has no usable ingredient list")
    seen: set[int] = set()
    for row in rows:
        index = row.get("index") if isinstance(row, dict) else None
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < MAX_EXPORT_ROWS \
                or index in seen:
            raise InvalidExport("ingredient row index out of range")
        seen.add(index)
    return recipe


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


class ModelStepFailed(GroundingFailed):
    """A provider error raised during the model step, reduced to its type and HTTP status."""


def model_answer(session: Any, recipe: dict, **kwargs: Any) -> dict:
    """``_model_answer``, with any provider error re-raised as type and status only, unchained.

    A provider error's text can quote the request or a credential, and the backfill prints and logs
    what it raises; ``InvalidExport`` and ``MalformedAnswer`` are ours and pass through.
    """
    try:
        return _model_answer(session, recipe, **kwargs)
    except (InvalidExport, MalformedAnswer, GroundingFailed, DeadlineExceeded):
        raise
    except Exception as exc:
        described = describe_error(exc)
    raise ModelStepFailed(described) from None


def _model_answer(session: Any, recipe: dict, *, spelling: bool = False, grounded: set[int] | None = None,
                  max_tokens: int = STRUCTURED_MAX_TOKENS, tools_seconds: float = TOOLS_SECONDS,
                  total_seconds: float = TOTAL_SECONDS) -> dict:
    """What the model says about one exported recipe: ``servings``, ``keywords``, ``facts`` by row index.

    The answer carries the recipe's ``manifest``. ``grounded`` names rows that already have facts (the
    server's ``run`` mode); the grounding pass is skipped when every prompted row has them. One absolute
    deadline, ``total_seconds`` from now, bounds every stage: the servings call, the tool turns, the
    grounding call and the spelling call. Raises ``InvalidExport``, ``MalformedAnswer``,
    ``GroundingFailed`` (the grounding pass failed: not the same as a valid answer with no facts), a
    ``DeadlineExceeded`` or the provider's error.
    """
    check_exported(recipe)
    deadline = time.monotonic() + total_seconds
    answer: dict[str, Any] = {"servings": 0, "keywords": [], "facts": {}, "dropped": [],
                              "manifest": recipe["manifest"]}

    def alive() -> None:
        if time.monotonic() >= deadline:
            raise DeadlineExceeded("the recipe's time is up")

    if recipe["servings"] is None or not recipe["tags"]:
        alive()
        parsed = _structured(session, backfill.get_backfill_prompt(), recipe, name="backfill_answer",
                             schema=backfill.ANSWER_JSON_SCHEMA, model=backfill.BackfillAnswer,
                             max_tokens=max_tokens, deadline=deadline)
        answer.update(servings=parsed.servings, keywords=list(parsed.keywords))
    rows = recipe["ingredients"]
    skip = grounded or set()
    if any(row["index"] not in skip for row in rows):
        alive()
        grounding = _grounding_recipe(rows)
        count = try_ground_ingredients(grounding, session, limits=(tools_seconds, total_seconds),
                                       max_tokens=max_tokens, deadline=deadline, strict=True)
        if count is None:
            raise GroundingFailed("the grounding pass did not return an answer")
        for row in rows:
            fact = grounding["recipeIngredients"][row["index"]].get("facts")
            if fact:
                answer["facts"][row["index"]] = fact
            else:
                answer["dropped"].append({"index": row["index"], "reason": "not grounded"})
    if spelling:
        alive()
        parsed = _structured(
            session, get_spelling_prompt(),
            {"name": recipe["name"], "ingredients": [{"index": r["index"], "food": r["food"]} for r in rows]},
            name="spelling", schema=SPELLING_JSON_SCHEMA, model=SpellingAnswer, max_tokens=max_tokens,
            deadline=deadline)
        fixes: dict[str, Any] = {}
        if parsed.name.strip():
            fixes["name"] = parsed.name.strip()
        foods = {str(f.index): f.text.strip() for f in parsed.foods if f.text.strip()}
        if foods:
            fixes["foods"] = foods
        answer["spelling"] = fixes
    return answer


# ===== answer: the model step on another machine =====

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
    entry = {"servings": answer["servings"], "keywords": answer["keywords"], "manifest": answer["manifest"],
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
    header = {"export": export_digest(export), "identity": model_identity(),
              "backfill_version": backfill.BACKFILL_VERSION}
    done: dict[str, Any] = {}
    if os.path.exists(out_path):
        if not resume:
            raise ValueError("the output file exists: pass --resume to continue it, or remove it")
        previous = _read_json(out_path, "output file")
        if previous.get("format") != ANSWERS_FORMAT or not isinstance(previous.get("answers"), dict):
            raise ValueError("the output file is not an answers file this version wrote: remove it")
        if previous.get("header") != header:
            raise ValueError("the output file was made from another export or with other prompts or schemas:"
                             " remove it, or answer without --resume to a new file")
        done = previous["answers"]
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
        except Exception as exc:
            summary["failed"] += 1
            streak += 1
            # A provider error was reduced to its type and status: show that, not our wrapper.
            emit(f"failed {label} {exc if isinstance(exc, ModelStepFailed) else type(exc).__name__}")
            if streak >= max_failures:
                stopped = True
                break
            continue
        streak = 0
        done[rid] = _file_entry(answer, spelling=spelling)
        backfill.write_private_json(out_path, {"format": ANSWERS_FORMAT, "header": header, "answers": done})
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
    if os.path.exists(args.out):
        print(f"Answers (recipe text inside, do not commit): {args.out}")
    else:
        print(f"No answers file was written: {args.out}")
    return 1 if result["stopped"] or result["summary"]["failed"] else 0
