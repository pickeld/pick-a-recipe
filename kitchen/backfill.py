"""Re-run the saved library through the servings, tags and grounding path (PAR-077).

Recipes saved before the model weighed ingredients have no tags, often no
servings and only table-based nutrition. This job brings them up to date without
fetching a video again. Modes share one validation path:

* ``export``: write the exact inputs a model would get, and the schemas of its
  answers, to a JSON file. The file holds recipe text: never commit it.
* ``import``: read answers made elsewhere (``{recipe_id: {servings, keywords,
  facts, spelling?}}``) and apply them as if a model had returned them. The file
  is admin input and is trusted no further than a model's answer: the same
  validators run (``valid_servings``, ``canonical_tags``, ``clean_facts``) and
  for a looked-up source (``table``, ``open_food_facts``) the server does the
  lookup itself and takes the figures from it, never from the file. The food
  looked up is the one the live row resolves to in the local table; only a row
  the table does not know may use the file's ``food_en``, and only as plain
  words (see ``plain_food_name``).
* Every answer is bound to the recipe it was made for. The export carries a
  ``manifest`` per recipe (id, ``updated_at``, SHA-256 digest of every field the
  import reads or writes); the answers file copies it. Import re-reads the
  recipe inside ``BEGIN IMMEDIATE`` and writes nothing when the digest differs
  (``stale``: export again). ``--force`` never bypasses this.

* ``run``: the same pipeline with a configured AI provider.
* ``answer``: the model step on another machine (``kitchen.backfill_model``): reads
  an export, asks an OpenAI-compatible endpoint, writes the answers file ``import``
  validates. It needs no kitchen database and applies nothing.

Never overwritten: manual nutrition, servings already set, existing tags, notes,
ratings and any edited text. Spelling fixes are suggestions only: the schema has
no revision or edit marker that proves a recipe was never edited (``updated_at``
has second resolution and no history), so nothing applies them automatically.
A recipe done under a ``backfill_version`` is skipped next time (``--force``
redoes it), so a run can be stopped and resumed. A recipe whose lookup could not
be made now (Open Food Facts budget, network error, timeout) is reported
``retry`` and left unmarked, unlike a real miss. Only those validated per-row
lookups may leave the server: every nutrition recompute uses the local table.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import unicodedata
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field

from helpers import TAG_RULES, setup_logger
from ingredient_facts import FACT_COLUMNS, clean_facts, fact_columns, facts_from_row
from ingredient_grounding import (
    INGREDIENT_FACTS_JSON_SCHEMA,
    _ingredient_rows,
    _LOOKED_UP,
    _with_lookup_values,
    get_grounding_prompt,
)
from chef import MAX_EXISTING_TAGS, MAX_TAG_LENGTH, canonical_tags
from chef_tools import ToolRun
from kitchen import db
from nutrition import NUTRIENT_KEYS, local_only, match_food
from kitchen.recipes import (
    _refresh_fts, _schema_nutrition_numbers, _set_tags, _write_nutrition, bump_revision, compute_nutrition,
)
from recipe_schema import Servings, _require_every_property, to_openai_json_schema, valid_servings

logger = setup_logger(__name__)

# Bump when the job's rules change enough to be worth running again.
BACKFILL_VERSION = "par-077-1"
EXPORT_FORMAT = "par-backfill-export/1"
ANSWERS_FORMAT = "par-backfill-answers/1"
MAX_FILE_BYTES = 100 * 1024 * 1024
# Parsed sizes of an answers file (admin input): beyond these the file or answer is refused.
MAX_RECIPES_PER_FILE = 10000
MAX_FACT_ENTRIES = 200
MAX_KEYWORDS = 50
MAX_SPELLING_ENTRIES = 200
MAX_REPORT_DROPPED = 50
MAX_FOOD_NAME = 60
# One server-side lookup waits this long for Open Food Facts' request budget
# (nutrition._SearchBudget skips rather than sleeps) before the recipe is left for the next run (``retry``).
LOOKUP_PATIENCE_S = 90.0
LOOKUP_RETRY_S = 6.0
LOOKUP_TIMEOUT_S = 20.0
# What chef_tools._lookup answers when no request was made or it failed (not cached), unlike a real miss.
_RETRY_REASON = "budget spent or lookup failed"
MIN_SPELLING_SIMILARITY = 0.7
CALORIES = NUTRIENT_KEYS[0]
_sleep: Callable[[float], None] = time.sleep


class BackfillAnswer(BaseModel):
    """What a model says about a saved recipe besides its ingredient facts."""
    model_config = ConfigDict(extra="forbid", json_schema_extra=_require_every_property)
    servings: Servings = 0
    keywords: list[str] = Field(default_factory=list)


ANSWER_JSON_SCHEMA = to_openai_json_schema(BackfillAnswer)

_PROMPT = """You complete the record of a recipe saved in a library. Answer with JSON.
- "servings": the number of portions the recipe makes, an integer from 1 to 50, or 0 when the
  recipe does not let you tell. Never guess a number the ingredients and steps do not support.
""" + TAG_RULES


def get_backfill_prompt() -> str:
    from config import config

    return _PROMPT.replace("{target_lang}", config.TARGET_LANGUAGE or "the recipe's own language")


# ===== Reading the library =====

def _load(conn, recipe_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        return None
    ingredients = [dict(r) for r in conn.execute(
        "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,))]
    nutrition = conn.execute(
        "SELECT source, per_serving, coverage FROM recipe_nutrition WHERE recipe_id = ?", (recipe_id,)
    ).fetchone()
    return {
        "id": recipe_id, "name": row["name"], "description": row["description"],
        "servings": row["servings"] or None, "yield_text": row["yield_text"],
        "schema_json": row["schema_json"], "backfill_version": row["backfill_version"],
        "updated_at": row["updated_at"],
        "tags": [r["name"] for r in conn.execute(
            "SELECT t.name FROM tags t JOIN recipe_tags rt ON rt.tag_id = t.id WHERE rt.recipe_id = ?"
            " ORDER BY t.name", (recipe_id,))],
        "ingredients": ingredients,
        "steps": [r["text"] for r in conn.execute(
            "SELECT text FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (recipe_id,))],
        "nutrition": nutrition and {"source": nutrition["source"], "coverage": nutrition["coverage"],
                                    "kcal": (json.loads(nutrition["per_serving"] or "{}") or {}).get(CALORIES)},
    }


def _existing_tags(conn) -> list[str]:
    """The library's tag names, most used first, from the connection in use (read-only safe)."""
    names = [r["name"] for r in conn.execute(
        "SELECT t.name FROM tags t JOIN recipe_tags rt ON rt.tag_id = t.id GROUP BY t.id"
        " ORDER BY COUNT(rt.recipe_id) DESC, t.name COLLATE NOCASE LIMIT ?", (MAX_EXISTING_TAGS,))]
    return [n for n in names if len(n) <= MAX_TAG_LENGTH]


def manifest_of(snap: dict) -> dict:
    """Which version of a recipe an answer is for: id, ``updated_at`` and a digest of what import reads or writes.

    The digest covers the name, description, servings, yield, source schema, tags, steps, the nutrition
    source (manual or not) and every ingredient row with its id and all columns, facts included.
    """
    payload = {
        "name": snap["name"], "description": snap["description"], "servings": snap["servings"],
        "yield_text": snap["yield_text"], "schema_json": snap["schema_json"], "tags": sorted(snap["tags"]),
        "steps": snap["steps"], "ingredients": snap["ingredients"],
        "nutrition_source": (snap["nutrition"] or {}).get("source"),
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return {"id": snap["id"], "updated_at": snap["updated_at"],
            "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _valid_manifest(value: Any) -> bool:
    return (isinstance(value, dict) and all(isinstance(value.get(k), str) for k in ("id", "updated_at", "digest")))


def _is_current(manifest: Any, snap: dict) -> bool:
    keys = ("id", "updated_at", "digest")
    return _valid_manifest(manifest) and {k: manifest[k] for k in keys} == manifest_of(snap)


def _prompted(snap: dict) -> list[dict]:
    """The ingredient rows the model is given, with the index the facts answer for."""
    return _ingredient_rows({"recipeIngredients": snap["ingredients"]})


def select_ids(conn, *, ids: list[str] | None = None, limit: int | None = None, force: bool = False,
               version: str = BACKFILL_VERSION) -> list[str]:
    """Recipes still to do under ``version``, oldest first; ``ids`` narrows, ``limit`` caps."""
    rows = conn.execute("SELECT id, backfill_version FROM recipes ORDER BY created_at, rowid").fetchall()
    wanted = set(ids) if ids else None
    out = [r["id"] for r in rows if (wanted is None or r["id"] in wanted)
           and (force or r["backfill_version"] != version)]
    return out[:limit] if limit else out


# ===== Export =====

def export_recipe(snap: dict, existing_tags: list[str]) -> dict:
    return {
        "name": snap["name"], "description": snap["description"],
        "servings": snap["servings"], "tags": snap["tags"],
        "ingredients": _prompted(snap), "steps": snap["steps"],
        "existing_tags": existing_tags, "manifest": manifest_of(snap),
    }


def build_export(conn, recipe_ids: list[str]) -> dict:
    existing = _existing_tags(conn)
    return {
        "format": EXPORT_FORMAT, "backfill_version": BACKFILL_VERSION,
        "note": ("Recipe text. Do not commit or share. Answer as {recipe_id: {servings, keywords,"
                 " facts: [IngredientFact...], spelling?: {name?, foods?: {index: spelling}}, manifest}}:"
                 " copy each recipe's manifest into its answer unchanged."),
        "schemas": {"answer": ANSWER_JSON_SCHEMA, "facts": INGREDIENT_FACTS_JSON_SCHEMA},
        "prompts": {"answer": get_backfill_prompt(), "facts": get_grounding_prompt(with_tools=True)},
        "recipes": {rid: export_recipe(snap, existing) for rid in recipe_ids
                    if (snap := _load(conn, rid))},
    }


# ===== Validating answers =====

def plain_food_name(value: Any) -> str | None:
    """A file's ``food_en`` as plain words, or None: it leaves the server in a search, so it is checked first.

    1 to 60 characters of letters in any script (with their marks), single spaces, hyphens and
    apostrophes; no digits, no punctuation, no URLs.
    """
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not 1 <= len(name) <= MAX_FOOD_NAME or not any(c.isalpha() for c in name):
        return None
    for char in name:
        if not (char.isalpha() or char in " -'\u2019" or unicodedata.category(char).startswith("M")):
            return None
    return name


class LookupRetry(Exception):
    """A server-side lookup could not be made now (budget spent, network error, timeout): not a miss."""


def _retryable(result: dict) -> bool:
    return result.get("reason") == _RETRY_REASON or result.get("error") == "out of time"


def _lookup_for(entry: dict, food: str, sleep: Callable[[float], None]) -> dict:
    """The entry with the server's own lookup of ``entry["food_en"]``, waiting for the request budget.

    Raises ``LookupRetry`` when the lookup still cannot be made once the patience is spent: the recipe is
    left for the next run instead of being applied without the fact.
    """
    patience = time.monotonic() + LOOKUP_PATIENCE_S
    while True:
        run = ToolRun(max_calls=2, max_lookups=1, deadline=time.monotonic() + LOOKUP_TIMEOUT_S,
                      foods={entry["index"]: food})
        result = run.call("lookup_food_nutrition", {"index": str(entry["index"]), "food": entry["food_en"]})
        if not _retryable(result):
            return _with_lookup_values(entry, run)
        if time.monotonic() + LOOKUP_RETRY_S >= patience:
            raise LookupRetry("nutrition lookup unavailable")
        sleep(LOOKUP_RETRY_S)


def _lookup_target(entry: dict, row_food: str) -> str | None:
    """The food the server looks up for a looked-up claim, or None when there is nothing safe to look up.

    The live row decides: a food the local table knows is looked up by its canonical name and the file's
    ``food_en`` is ignored. Only for a row the table does not know may the file's name be searched
    (Open Food Facts), and only as plain words: the file never picks a search string freely.
    """
    return match_food(row_food) or plain_food_name(entry.get("food_en"))


def validate_file_facts(raw: Any, snap: dict) -> tuple[dict[int, dict], list[dict]]:
    """The valid facts of a file's entries by row index, and what was dropped and why.

    Looked-up sources get the server's lookup for that row's food; the file's
    numbers for them are never read. ``estimate`` keeps the file's numbers once
    ``check_fact`` accepts them.
    """
    rows = {row["index"]: row["food"] for row in _prompted(snap)}
    entries = raw if isinstance(raw, list) else []
    dropped: list[dict] = []
    prepared, seen, repeated = [], set(), set()
    for entry in entries:
        index = entry.get("index") if isinstance(entry, dict) else None
        if isinstance(index, bool) or not isinstance(index, int) or index not in rows:
            dropped.append({"index": index if isinstance(index, int) else None, "reason": "not an ingredient given"})
            continue
        if index in seen:
            repeated.add(index)
            continue
        seen.add(index)
        if entry.get("nutrition_source") in _LOOKED_UP:
            target = _lookup_target(entry, rows[index])
            if target:
                entry = _lookup_for({**entry, "food_en": target}, rows[index], _sleep)
            else:
                entry = {**entry, "per_100g": None}
                dropped.append({"index": index, "reason": "food name to look up is not plain words"})
        prepared.append(entry)
    facts = clean_facts(prepared, len(snap["ingredients"]))
    kept = {i: f for i, f in facts.items() if i not in repeated}
    reported = {d["index"] for d in dropped}
    for index in repeated:
        dropped.append({"index": index, "reason": "given twice"})
    for entry in prepared:
        index = entry["index"]
        if index not in kept and index not in repeated and index not in reported:
            looked_up = entry.get("nutrition_source") in _LOOKED_UP and entry.get("per_100g") is None
            dropped.append({"index": index, "reason": "server lookup found no matching figures" if looked_up
                            else "failed validation"})
    return kept, dropped


def _spelling(raw: Any, snap: dict) -> list[dict]:
    """The spelling fixes that look like fixes: a changed text close to the old one. Suggestions only."""
    out: list[dict] = []
    if not isinstance(raw, dict):
        return out

    def consider(field: str, index: int | None, old: str, new: Any, limit: int) -> None:
        new = " ".join(new.split()) if isinstance(new, str) else ""
        if (new and new != old and len(new) <= limit
                and difflib.SequenceMatcher(None, old.casefold(), new.casefold()).ratio() >= MIN_SPELLING_SIMILARITY):
            out.append({"field": field, "index": index, "from": old, "to": new})

    consider("name", None, snap["name"], raw.get("name"), 200)
    foods = raw.get("foods") if isinstance(raw.get("foods"), dict) else {}
    for key, new in list(foods.items())[:MAX_SPELLING_ENTRIES]:
        row = snap["ingredients"][int(key)] if str(key).isdigit() and int(key) < len(snap["ingredients"]) else None
        if row:
            consider("food", int(key), row["food"], new, 100)
    return out


# ===== Applying =====

def _kcal(estimate: dict | None) -> dict | None:
    if not estimate:
        return None
    per = estimate["per_serving"] or {}
    return {"kcal": per.get(CALORIES), "coverage": estimate["coverage"]}


def plan_recipe(snap: dict, *, servings: Any, keywords: Any, facts: dict[int, dict], dropped: list[dict],
                spelling: list[dict], existing_tags: list[str]) -> dict:
    """What would change for one recipe, nothing written. Only gaps are filled."""
    plan: dict[str, Any] = {"dropped": list(dropped), "facts": {}, "servings": None, "tags": [],
                            "spelling_suggested": list(spelling)}
    if snap["servings"] is None:
        plan["servings"] = valid_servings(servings)
        if plan["servings"] is None and servings not in (None, 0):
            plan["dropped"].append({"field": "servings", "reason": "not an integer from 1 to 50"})
    if not snap["tags"]:
        plan["tags"] = canonical_tags(
            [k for k in keywords if isinstance(k, str)][:MAX_KEYWORDS] if isinstance(keywords, list) else [],
            existing_tags)
    have = {i for i, row in enumerate(snap["ingredients"]) if facts_from_row(row)}
    for index, fact in facts.items():
        if index in have:
            plan["dropped"].append({"index": index, "reason": "row already has facts, kept"})
        else:
            plan["facts"][index] = fact
    if len(plan["dropped"]) > MAX_REPORT_DROPPED:
        plan["dropped"] = plan["dropped"][:MAX_REPORT_DROPPED] + [{"truncated": True,
                                                                  "reason": "more entries dropped, not listed"}]
    return plan


def _estimate(snap: dict, plan: dict) -> dict | None:
    rows = [{**row, **({"facts": plan["facts"][i]} if i in plan["facts"] else {})}
            for i, row in enumerate(snap["ingredients"])]
    with local_only():
        return compute_nutrition(rows, plan["servings"] or snap["servings"])


def apply_plan(conn, snap: dict, plan: dict, version: str) -> None:
    """Write the plan in the caller's transaction. ``updated_at`` stays as it was."""
    rid = snap["id"]
    ingredient_ids = [row["id"] for row in snap["ingredients"]]
    if plan["servings"]:
        conn.execute("UPDATE recipes SET servings = ?, yield_text = CASE WHEN yield_text = '' THEN ?"
                     " ELSE yield_text END WHERE id = ?", (float(plan["servings"]), f"{plan['servings']:g}", rid))
    if plan["tags"]:
        _set_tags(conn, rid, plan["tags"])
    for index, fact in plan["facts"].items():
        conn.execute("UPDATE recipe_ingredients SET " + ", ".join(f"{c} = ?" for c in FACT_COLUMNS)
                     + " WHERE id = ?", (*fact_columns(fact), ingredient_ids[index]))
    if plan["servings"] or plan["facts"]:
        servings = plan["servings"] or snap["servings"]
        ingredients = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (rid,))]
        try:
            schema = json.loads(snap["schema_json"] or "{}")
        except ValueError:
            schema = {}
        schema = schema if isinstance(schema, dict) else {}
        # The writer keeps manual nutrition and, with no estimate, falls back to the source's own block
        # (per serving, total for the new servings). With neither it would delete: leave what is stored.
        # Row names are not validated lookup targets: the recompute uses the local table only.
        with local_only():
            if compute_nutrition(ingredients, servings) or _schema_nutrition_numbers(schema):
                _write_nutrition(conn, rid, ingredients, servings, schema)
    if plan["tags"]:
        _refresh_fts(conn, rid)
    if plan["servings"] or plan["tags"] or plan["facts"]:
        # A swap's pending undo must not put back what this run just changed.
        bump_revision(conn, rid)
    conn.execute("UPDATE recipes SET backfill_version = ? WHERE id = ?", (version, rid))


def _report(snap: dict, plan: dict, status: str, after: dict | None) -> dict:
    before = snap["nutrition"]
    changed = [name for name, value in (("servings", plan["servings"]), ("tags", plan["tags"]),
                                         ("facts", plan["facts"])) if value]
    manual = bool(before and before["source"] == "manual")
    return {
        "id": snap["id"], "name": snap["name"], "status": status, "changed": changed,
        "servings": {"before": snap["servings"], "after": plan["servings"] or snap["servings"]},
        "tags_added": plan["tags"], "facts_stored": len(plan["facts"]),
        "kcal_per_serving": {"before": before and before["kcal"],
                             "after": (before and before["kcal"]) if manual or after is None else after["kcal"]},
        "coverage": {"before": before and before["coverage"],
                     "after": (before and before["coverage"]) if manual or after is None else after["coverage"]},
        "nutrition": "manual, kept" if manual else None,
        "dropped": plan["dropped"], "spelling_suggested": plan["spelling_suggested"],
    }


Answer = dict[str, Any]


def process(recipe_id: str, answer_for: Callable[[dict, list[str]], Answer | None], *, dry_run: bool,
            version: str = BACKFILL_VERSION, force: bool = False) -> dict:
    """One recipe: get the answer, check it is for this recipe as it is now, plan, and write in one transaction.

    ``answer_for(snapshot, existing_tags)`` returns ``{servings, keywords, facts, manifest, dropped?,
    spelling?}`` where ``facts`` are already validated, ``manifest`` is the one the answer was made for
    (``manifest_of`` of the snapshot the model saw), ``{"retry": True}`` when a lookup could not be made now
    (the result is ``retry``, nothing written, the recipe stays unmarked), or None for no answer. Lookups
    happen inside it, before any lock is taken; the nutrition recompute after it uses the local table only.
    The recipe is then read again under ``BEGIN IMMEDIATE`` and written only when it still matches the
    manifest; otherwise the result is ``stale`` and nothing is written (``force`` does not change that).
    A dry run uses a read-only connection and the same check without the lock.
    """
    opener = db.connect_readonly if dry_run else db.connect
    with opener() as conn:
        snap = _load(conn, recipe_id)
        if not snap:
            return {"id": recipe_id, "status": "not_found"}
        if snap["backfill_version"] == version and not force:
            return {"id": recipe_id, "name": snap["name"], "status": "already_done"}
        answer = answer_for(snap, _existing_tags(conn))
        if answer is None:
            return {"id": recipe_id, "name": snap["name"], "status": "no_answer"}
        if answer.get("retry"):
            return {"id": recipe_id, "name": snap["name"], "status": "retry",
                    "reason": "a nutrition lookup could not be made now (budget, network or timeout): run again"}
        stale = {"id": recipe_id, "name": snap["name"], "status": "stale",
                 "reason": "recipe changed since the export (or is not in it): export again"}
        if answer.get("stale"):
            return stale
        try:
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")
            snap = _load(conn, recipe_id)
            if not snap:
                conn.rollback()
                return {"id": recipe_id, "status": "not_found"}
            if not _is_current(answer.get("manifest"), snap):
                conn.rollback()
                return stale
            if snap["backfill_version"] == version and not force:
                conn.rollback()
                return {"id": recipe_id, "name": snap["name"], "status": "already_done"}
            plan = plan_recipe(
                snap, servings=answer.get("servings"), keywords=answer.get("keywords"), facts=answer["facts"],
                dropped=answer.get("dropped", []), spelling=_spelling(answer.get("spelling"), snap),
                existing_tags=_existing_tags(conn))
            after = _kcal(_estimate(snap, plan)) if plan["servings"] or plan["facts"] else None
            if dry_run:
                return _report(snap, plan, "dry_run", after)
            apply_plan(conn, snap, plan, version)
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        return _report(snap, plan, "applied", after)


# ===== The answer source and the loop =====

KNOWN_ANSWER_KEYS = ("servings", "keywords", "facts", "spelling")


def check_answer(raw: Any) -> dict:
    """The answer object when it is a usable one, else ValueError: empty or mistyped answers are not "done"."""
    if not isinstance(raw, dict) or not any(key in raw for key in KNOWN_ANSWER_KEYS):
        raise ValueError("an answer must be an object with servings, keywords, facts or spelling")
    for key, kind in (("keywords", list), ("facts", list), ("spelling", dict)):
        if key in raw and not isinstance(raw[key], kind):
            raise ValueError(f"answer field {key!r} has the wrong type")
    if len(raw.get("facts") or []) > MAX_FACT_ENTRIES:
        raise ValueError("answer has too many fact entries")
    return raw


def file_answers(path: str) -> Callable[[dict, list[str]], Answer | None]:
    """Answers from an admin's file: a JSON object ``{recipe_id: answer}``."""
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise ValueError("answer file is too large")
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("answer file must be a JSON object keyed by recipe id")
    if data.get("format") == ANSWERS_FORMAT:  # what `answer` writes: the answers sit under "answers"
        data = data.get("answers")
        if not isinstance(data, dict):
            raise ValueError("answer file has no answers object")
    if len(data) > MAX_RECIPES_PER_FILE:
        raise ValueError("answer file has too many recipes")

    def answer_for(snap: dict, _existing: list[str]) -> Answer | None:
        raw = data.get(snap["id"])
        if raw is None:
            return None
        raw = check_answer(raw)
        manifest = raw.get("manifest")
        if not _is_current(manifest, snap):  # before any lookup leaves the server
            return {"stale": True}
        try:
            facts, dropped = validate_file_facts(raw.get("facts"), snap)
        except LookupRetry:
            return {"retry": True}
        return {"servings": raw.get("servings"), "keywords": raw.get("keywords"), "facts": facts,
                "dropped": dropped, "spelling": raw.get("spelling"), "manifest": manifest}

    answer_for.ids = list(data)  # type: ignore[attr-defined]
    return answer_for


def provider_answers(provider_id: str | None = None) -> Callable[[dict, list[str]], Answer | None]:
    """Answers from a configured provider: the extraction's servings and tags call, then grounding."""
    from ai_providers import AiSession, load_providers
    from kitchen.backfill_model import model_answer

    provider = None
    if provider_id:
        provider = next((p for p in load_providers() if p.id == provider_id), None)
        if provider is None:
            raise ValueError(f"no AI provider with id {provider_id!r}")
    session = AiSession(provider=provider)

    def answer_for(snap: dict, existing: list[str]) -> Answer | None:
        recipe = export_recipe(snap, existing)
        have = {i for i, row in enumerate(snap["ingredients"]) if facts_from_row(row)}
        return model_answer(session, recipe, grounded=have)  # carries the manifest of this snapshot

    return answer_for


def run(recipe_ids: list[str], answer_for: Callable[[dict, list[str]], Answer | None], *, dry_run: bool,
        force: bool = False, max_failures: int = 5, version: str = BACKFILL_VERSION) -> dict:
    """Process recipes in order; stop after ``max_failures`` failures (or retries) in a row."""
    results: list[dict] = []
    streak, stopped = 0, False
    for rid in recipe_ids:
        try:
            result = process(rid, answer_for, dry_run=dry_run, version=version, force=force)
            streak = streak + 1 if result["status"] == "retry" else 0
        except Exception as exc:
            logger.warning("[Backfill] %s failed: %s", rid, type(exc).__name__)
            result = {"id": rid, "status": "failed", "error": type(exc).__name__}
            streak += 1
        results.append(result)
        if streak >= max_failures:
            stopped = True
            break
    counts: dict[str, int] = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    return {"version": version, "dry_run": dry_run, "stopped": stopped, "summary": counts, "recipes": results}


# ===== Command line =====

def write_private_json(path: str, data: Any) -> None:
    """Write JSON to ``path`` as a new private file: exclusive 0600 temp file beside it, then an atomic replace."""
    directory, name = os.path.split(os.path.abspath(path))
    tmp = os.path.join(directory, f".{name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _print_report(report: dict, path: str | None) -> None:
    if path:
        write_private_json(path, report)
    for item in report["recipes"]:
        kcal = item.get("kcal_per_serving") or {}
        print(f"{item['status']:12} {item['id']} {item.get('name', '')[:40]!r}"
              f" changed={','.join(item.get('changed') or []) or '-'}"
              f" kcal {kcal.get('before')} -> {kcal.get('after')} dropped={len(item.get('dropped') or [])}")
    print(json.dumps({k: report[k] for k in ("version", "dry_run", "stopped", "summary")}))
    if report["summary"].get("stale"):
        print("Stale answers were not applied: the recipe changed after the export. Export again.",
              file=sys.stderr)
    if report["summary"].get("retry"):
        print("Some recipes were left unmarked: a nutrition lookup could not be made now (Open Food Facts"
              " budget, network or timeout). Run the same command again later.", file=sys.stderr)
    if path:
        print(f"Full report (recipe names inside, do not commit): {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kitchen.backfill", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--limit", type=int)
    common.add_argument("--ids", nargs="+", help="recipe ids to consider")
    common.add_argument("--force", action="store_true", help="redo recipes already done under this version")
    common.add_argument("--max-failures", type=int, default=5, help="stop after this many failures in a row")
    common.add_argument("--report", help="write the full per-recipe report here (JSON, private; never commit)")
    export = sub.add_parser("export", parents=[common], help="write the model inputs and answer schemas")
    export.add_argument("--out", required=True, help="output JSON file (recipe text inside; never commit)")
    imp = sub.add_parser("import", parents=[common], help="apply answers from a JSON file")
    imp.add_argument("file")
    imp.add_argument("--dry-run", action="store_true",
                     help="compute and report, store nothing; needs an already migrated database, opened"
                          " read-only (still looks foods up on Open Food Facts)")
    run_cmd = sub.add_parser("run", parents=[common], help="ask the configured AI provider")
    run_cmd.add_argument("--provider", help="provider id (default: the selected provider)")
    run_cmd.add_argument("--dry-run", action="store_true",
                         help="compute and report, store nothing; the database is opened read-only and must be"
                              " migrated; the provider is still called")
    ans = sub.add_parser("answer", help="make the answers file from an export, on another machine (no database)")
    ans.add_argument("export", help="the file `export` wrote")
    ans.add_argument("--out", required=True, help="answers file `import` reads (recipe text inside; never commit)")
    ans.add_argument("--base-url", required=True, help="OpenAI-compatible endpoint, e.g. http://host:8317/v1")
    ans.add_argument("--model", required=True)
    ans.add_argument("--api-key-env", default="CLIPROXY_API_KEY", help="environment variable holding the API key")
    ans.add_argument("--limit", type=int)
    ans.add_argument("--ids", nargs="+", help="recipe ids to answer")
    ans.add_argument("--resume", action="store_true", help="skip recipes already in the output file")
    ans.add_argument("--spelling", action="store_true", help="also ask for spelling suggestions (never applied)")
    ans.add_argument("--max-failures", type=int, default=5, help="stop after this many failures in a row")
    args = parser.parse_args(argv)

    if args.mode == "answer":
        from kitchen.backfill_model import answer_command
        return answer_command(args)
    read_only = args.mode == "export" or args.dry_run
    if not read_only:
        db.migrate()
    try:
        with db.connect_readonly() as conn:
            if read_only and not db.is_migrated(conn):
                print("The database is not migrated: start the server (or import without --dry-run) once first.",
                      file=sys.stderr)
                return 2
            ids = select_ids(conn, ids=args.ids, force=args.force)
            if args.mode == "export":
                ids = ids[:args.limit] if args.limit else ids
                write_private_json(args.out, build_export(conn, ids))
                print(f"Exported {len(ids)} recipe(s) to {args.out} (recipe text inside; never commit it)")
                return 0
    except sqlite3.OperationalError as exc:
        print(f"Cannot open the database read-only: {exc}", file=sys.stderr)
        return 2
    answer_for = file_answers(args.file) if args.mode == "import" else provider_answers(args.provider)
    if args.mode == "import":
        wanted = set(answer_for.ids)  # type: ignore[attr-defined]
        ids = [rid for rid in ids if rid in wanted]
    ids = ids[:args.limit] if args.limit else ids
    report = run(ids, answer_for, dry_run=args.dry_run, force=args.force, max_failures=args.max_failures)
    _print_report(report, args.report)
    return 1 if report["stopped"] or report["summary"].get("failed") or report["summary"].get("retry") else 0


if __name__ == "__main__":
    sys.exit(main())
