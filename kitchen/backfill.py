"""Re-run the saved library through the servings, tags and grounding path (PAR-077).

Recipes saved before the model weighed ingredients have no tags, often no
servings and only table-based nutrition. This job brings them up to date without
fetching a video again. Two modes share one validation path:

* ``export``: write the exact inputs a model would get, and the schemas of its
  answers, to a JSON file. The file holds recipe text: never commit it.
* ``import``: read answers made elsewhere (``{recipe_id: {servings, keywords,
  facts, spelling?}}``) and apply them as if a model had returned them. The file
  is admin input and is trusted no further than a model's answer: the same
  validators run (``valid_servings``, ``canonical_tags``, ``clean_facts``) and
  for a looked-up source (``table``, ``open_food_facts``) the server does the
  lookup itself and takes the figures from it, never from the file.

The model step itself is not here: the answers are made elsewhere, from the
export, with the same prompts and schemas.

Never overwritten: manual nutrition, servings already set, existing tags, notes,
ratings and any edited text. Spelling fixes are suggestions unless
``--apply-spelling`` is given, and then touch only recipes the user never edited
(``updated_at`` equal to ``created_at``; this job never changes ``updated_at``).
A recipe done under a ``backfill_version`` is skipped next time (``--force``
redoes it), so a run can be stopped and resumed.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
import time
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
from chef import canonical_tags, existing_tag_names
from chef_tools import ToolRun
from kitchen import db
from nutrition import NUTRIENT_KEYS
from kitchen.recipes import _set_tags, _refresh_fts, _unique_slug, _write_nutrition, compute_nutrition
from recipe_schema import Servings, _require_every_property, to_openai_json_schema, valid_servings

logger = setup_logger(__name__)

# Bump when the job's rules change enough to be worth running again.
BACKFILL_VERSION = "par-077-1"
EXPORT_FORMAT = "par-backfill-export/1"
MAX_FILE_BYTES = 100 * 1024 * 1024
# One server-side lookup waits this long for Open Food Facts' request budget
# (nutrition._SearchBudget skips rather than sleeps) before the entry is dropped.
LOOKUP_PATIENCE_S = 90.0
LOOKUP_RETRY_S = 6.0
LOOKUP_TIMEOUT_S = 20.0
_BUDGET_REASON = "budget spent or lookup failed"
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
        "edited": row["updated_at"] != row["created_at"],
        "tags": [r["name"] for r in conn.execute(
            "SELECT t.name FROM tags t JOIN recipe_tags rt ON rt.tag_id = t.id WHERE rt.recipe_id = ?"
            " ORDER BY t.name", (recipe_id,))],
        "ingredients": ingredients,
        "steps": [r["text"] for r in conn.execute(
            "SELECT text FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (recipe_id,))],
        "nutrition": nutrition and {"source": nutrition["source"], "coverage": nutrition["coverage"],
                                    "kcal": (json.loads(nutrition["per_serving"] or "{}") or {}).get(CALORIES)},
    }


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
        "existing_tags": existing_tags,
    }


def build_export(conn, recipe_ids: list[str]) -> dict:
    existing = existing_tag_names()
    return {
        "format": EXPORT_FORMAT, "backfill_version": BACKFILL_VERSION,
        "note": ("Recipe text. Do not commit or share. Answer as {recipe_id: {servings, keywords,"
                 " facts: [IngredientFact...], spelling?: {name?, foods?: {index: spelling}}}}."),
        "schemas": {"answer": ANSWER_JSON_SCHEMA, "facts": INGREDIENT_FACTS_JSON_SCHEMA},
        "prompts": {"answer": get_backfill_prompt(), "facts": get_grounding_prompt(with_tools=True)},
        "recipes": {rid: export_recipe(snap, existing) for rid in recipe_ids
                    if (snap := _load(conn, rid))},
    }


# ===== Validating answers =====

def _lookup_for(entry: dict, food: str, sleep: Callable[[float], None]) -> dict:
    """The entry with the server's own lookup of the food it names, waiting for the request budget."""
    patience = time.monotonic() + LOOKUP_PATIENCE_S
    while True:
        run = ToolRun(max_calls=2, max_lookups=1, deadline=time.monotonic() + LOOKUP_TIMEOUT_S,
                      foods={entry["index"]: food})
        result = run.call("lookup_food_nutrition", {"index": str(entry["index"]), "food": entry["food_en"]})
        if result.get("reason") != _BUDGET_REASON or time.monotonic() + LOOKUP_RETRY_S >= patience:
            return _with_lookup_values(entry, run)
        sleep(LOOKUP_RETRY_S)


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
            if isinstance(entry.get("food_en"), str) and entry["food_en"].strip():
                entry = _lookup_for(entry, rows[index], _sleep)
            else:
                entry = {**entry, "per_100g": None}
        prepared.append(entry)
    facts = clean_facts(prepared, len(snap["ingredients"]))
    kept = {i: f for i, f in facts.items() if i not in repeated}
    for index in repeated:
        dropped.append({"index": index, "reason": "given twice"})
    for entry in prepared:
        index = entry["index"]
        if index not in kept and index not in repeated:
            looked_up = entry.get("nutrition_source") in _LOOKED_UP and entry.get("per_100g") is None
            dropped.append({"index": index, "reason": "server lookup found no matching figures" if looked_up
                            else "failed validation"})
    return kept, dropped


def _spelling(raw: Any, snap: dict) -> list[dict]:
    """The spelling fixes that look like fixes: a changed text close to the old one."""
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
    for key, new in foods.items():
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
                spelling: list[dict], existing_tags: list[str], apply_spelling: bool) -> dict:
    """What would change for one recipe, nothing written. Only gaps are filled."""
    plan: dict[str, Any] = {"dropped": list(dropped), "facts": {}, "servings": None, "tags": [],
                            "spelling_applied": [], "spelling_suggested": []}
    if snap["servings"] is None:
        plan["servings"] = valid_servings(servings)
        if plan["servings"] is None and servings not in (None, 0):
            plan["dropped"].append({"field": "servings", "reason": "not an integer from 1 to 50"})
    if not snap["tags"]:
        plan["tags"] = canonical_tags(keywords, existing_tags)
    have = {i for i, row in enumerate(snap["ingredients"]) if facts_from_row(row)}
    for index, fact in facts.items():
        if index in have:
            plan["dropped"].append({"index": index, "reason": "row already has facts, kept"})
        else:
            plan["facts"][index] = fact
    for item in spelling:
        applies = apply_spelling and not snap["edited"]
        plan["spelling_applied" if applies else "spelling_suggested"].append(item)
    return plan


def _estimate(snap: dict, plan: dict) -> dict | None:
    rows = [{**row, "food": next((s["to"] for s in plan["spelling_applied"] if s["index"] == i), row["food"]),
             **({"facts": plan["facts"][i]} if i in plan["facts"] else {})}
            for i, row in enumerate(snap["ingredients"])]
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
    for item in plan["spelling_applied"]:
        if item["field"] == "name":
            conn.execute("UPDATE recipes SET name = ?, slug = ? WHERE id = ?",
                         (item["to"], _unique_slug(conn, item["to"], rid), rid))
        else:
            row = snap["ingredients"][item["index"]]
            conn.execute("UPDATE recipe_ingredients SET food = ?, raw = ? WHERE id = ?",
                         (item["to"], row["raw"].replace(row["food"], item["to"]), row["id"]))
    if plan["servings"] or plan["facts"] or any(s["field"] == "food" for s in plan["spelling_applied"]):
        servings = plan["servings"] or snap["servings"]
        ingredients = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (rid,))]
        # No estimate leaves the stored nutrition alone, and manual nutrition is kept by the writer.
        if compute_nutrition(ingredients, servings):
            try:
                schema = json.loads(snap["schema_json"] or "{}")
            except ValueError:
                schema = {}
            _write_nutrition(conn, rid, ingredients, servings, schema)
    if plan["tags"] or plan["spelling_applied"]:
        _refresh_fts(conn, rid)
    conn.execute("UPDATE recipes SET backfill_version = ? WHERE id = ?", (version, rid))


def _report(snap: dict, plan: dict, status: str, after: dict | None) -> dict:
    before = snap["nutrition"]
    changed = [name for name, value in (("servings", plan["servings"]), ("tags", plan["tags"]),
                                         ("facts", plan["facts"]), ("spelling", plan["spelling_applied"]))
               if value]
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
        "dropped": plan["dropped"], "spelling_applied": plan["spelling_applied"],
        "spelling_suggested": plan["spelling_suggested"],
    }


Answer = dict[str, Any]


def process(recipe_id: str, answer_for: Callable[[dict, list[str]], Answer | None], *, dry_run: bool,
            apply_spelling: bool, version: str = BACKFILL_VERSION, force: bool = False) -> dict:
    """One recipe: get the answer, validate, plan, and (unless a dry run) write in one transaction.

    ``answer_for(snapshot, existing_tags)`` returns ``{servings, keywords, facts, dropped?,
    spelling?}`` where ``facts`` are already validated, or None for no answer.
    """
    with db.connect() as conn:
        snap = _load(conn, recipe_id)
        if not snap:
            return {"id": recipe_id, "status": "not_found"}
        if snap["backfill_version"] == version and not force:
            return {"id": recipe_id, "name": snap["name"], "status": "already_done"}
        answer = answer_for(snap, existing_tag_names())
        if answer is None:
            return {"id": recipe_id, "name": snap["name"], "status": "no_answer"}
        plan = plan_recipe(
            snap, servings=answer.get("servings"), keywords=answer.get("keywords"), facts=answer["facts"],
            dropped=answer.get("dropped", []), spelling=_spelling(answer.get("spelling"), snap),
            existing_tags=existing_tag_names(), apply_spelling=apply_spelling)
        changes_nutrition = plan["servings"] or plan["facts"] or any(
            s["field"] == "food" for s in plan["spelling_applied"])
        after = _kcal(_estimate(snap, plan)) if changes_nutrition else None
        if dry_run:
            return _report(snap, plan, "dry_run", after)
        try:
            apply_plan(conn, snap, plan, version)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return _report(snap, plan, "applied", after)


# ===== The answer source and the loop =====

def file_answers(path: str) -> Callable[[dict, list[str]], Answer | None]:
    """Answers from an admin's file: a JSON object ``{recipe_id: answer}``."""
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise ValueError("answer file is too large")
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("answer file must be a JSON object keyed by recipe id")

    def answer_for(snap: dict, _existing: list[str]) -> Answer | None:
        raw = data.get(snap["id"])
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError("an answer must be an object")
        facts, dropped = validate_file_facts(raw.get("facts"), snap)
        return {"servings": raw.get("servings"), "keywords": raw.get("keywords"), "facts": facts,
                "dropped": dropped, "spelling": raw.get("spelling")}

    answer_for.ids = list(data)  # type: ignore[attr-defined]
    return answer_for


def run(recipe_ids: list[str], answer_for: Callable[[dict, list[str]], Answer | None], *, dry_run: bool,
        apply_spelling: bool = False, force: bool = False, max_failures: int = 5,
        version: str = BACKFILL_VERSION) -> dict:
    """Process recipes in order; stop after ``max_failures`` failures in a row."""
    results: list[dict] = []
    streak, stopped = 0, False
    for rid in recipe_ids:
        try:
            result = process(rid, answer_for, dry_run=dry_run, apply_spelling=apply_spelling,
                             version=version, force=force)
            streak = 0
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

def _write_private(path: str, data: dict) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def _print_report(report: dict, path: str | None) -> None:
    if path:
        _write_private(path, report)
    for item in report["recipes"]:
        kcal = item.get("kcal_per_serving") or {}
        print(f"{item['status']:12} {item['id']} {item.get('name', '')[:40]!r}"
              f" changed={','.join(item.get('changed') or []) or '-'}"
              f" kcal {kcal.get('before')} -> {kcal.get('after')} dropped={len(item.get('dropped') or [])}")
    print(json.dumps({k: report[k] for k in ("version", "dry_run", "stopped", "summary")}))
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
    imp.add_argument("--dry-run", action="store_true", help="compute and report, store nothing")
    imp.add_argument("--apply-spelling", action="store_true",
                     help="apply spelling fixes to recipes the user never edited (else suggestions only)")
    args = parser.parse_args(argv)

    db.migrate()
    with db.connect() as conn:
        ids = select_ids(conn, ids=args.ids, force=args.force)
        if args.mode == "export":
            ids = ids[:args.limit] if args.limit else ids
            _write_private(args.out, build_export(conn, ids))
            print(f"Exported {len(ids)} recipe(s) to {args.out} (recipe text inside; never commit it)")
            return 0
    answer_for = file_answers(args.file)
    ids = [rid for rid in ids if rid in set(answer_for.ids)]  # type: ignore[attr-defined]
    ids = ids[:args.limit] if args.limit else ids
    report = run(ids, answer_for, dry_run=args.dry_run, apply_spelling=args.apply_spelling,
                 force=args.force, max_failures=args.max_failures)
    _print_report(report, args.report)
    return 1 if report["stopped"] else 0


if __name__ == "__main__":
    sys.exit(main())
