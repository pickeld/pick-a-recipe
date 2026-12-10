"""The model weighs every ingredient of a recipe and says what it contains.

One tool session (convert_to_grams, lookup_food_nutrition, each call bound to an
ingredient by its index) then one structured call that answers with
``IngredientFacts``. The server only validates the answer (ingredient_facts.py)
and adds it up; it never changes the recipe text. For a looked-up source the
per-100 g figures are the lookup's own, never the model's. Grounding is best
effort: a missing provider, a failed call or an invalid answer leaves the recipe
as extracted, and its nutrition on the local table.
"""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from chef_tools import GROUNDING_TOOLS, ToolRun, food_name
from helpers import setup_logger
from ingredient_facts import PER_100G_KEYS, clean_facts
from nutrition import NUTRIENT_KEYS
from recipe_schema import to_openai_json_schema

logger = setup_logger(__name__)

# One lookup per ingredient, up to this many. A recipe with more keeps the
# model's own estimate for the rest. The Open Food Facts request budget
# (nutrition._SearchBudget) still applies: a spent budget skips, never sleeps.
MAX_GROUNDED = 25
MAX_ROWS = 60
# Tool turns: the model asks for several tools at once, and a long list can
# take more than one round.
MAX_TURNS = 6
# An answer that does not match the schema is sent back once, with the field paths.
MAX_ATTEMPTS = 2
# Photo and PDF imports wait for this synchronously. No tool call or lookup
# starts after TOOLS_SECONDS and no request runs past TOTAL_SECONDS
# (AiSession deadlines); a later answer counts as a failure.
TOOLS_SECONDS = 60
TOTAL_SECONDS = 90
# A Sous Chef save is a browser request behind a proxy that gives up at 90 s (Nginx Proxy Manager's
# default read timeout): tools stop at 40 s and the whole grounding at 60 s, leaving margin to store.
SAVE_LIMITS = (40, 60)
_LOOKED_UP = ("table", "open_food_facts")
# Lookup results use the table's Schema.org keys; the facts do not.
_TOOL_KEYS = dict(zip(NUTRIENT_KEYS, PER_100G_KEYS))


class Per100g(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kcal: float
    protein_g: float
    fat_g: float
    carbs_g: float
    fiber_g: float
    sugar_g: float
    sodium_mg: float
    cholesterol_mg: float


class IngredientFact(BaseModel):
    """What the schema asks for; ingredient_facts.check_fact decides what is kept."""
    model_config = ConfigDict(extra="forbid")
    index: int
    amount: float
    amount_max: float
    unit: Literal["g", "kg", "ml", "l", "tsp", "tbsp", "cup", "fl_oz", "oz", "lb",
                  "piece", "pinch", "none"]
    grams: float
    grams_basis: Literal["stated", "converted", "typical_piece", "package", "estimated", "unknown",
                         "negligible"]
    food_en: str
    per_100g: Per100g
    nutrition_source: Literal["table", "open_food_facts", "estimate", "none"]


class IngredientFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[IngredientFact]


INGREDIENT_FACTS_JSON_SCHEMA = to_openai_json_schema(IngredientFacts)
# Where a field leads in the answer schema: the next level's model, and
# whether a list index comes first. A retry note names only these paths.
_NESTED: dict[tuple[type, str], tuple[type, bool]] = {
    (IngredientFacts, "facts"): (IngredientFact, True),
    (IngredientFact, "per_100g"): (Per100g, False),
}

_RULES = """You are a kitchen scale and a nutrition table. Given a recipe's ingredient lines,
weigh every ingredient and say what 100 g of it contains. Never change the recipe text.
Each ingredient has an "index"; answer for every index you were given.
- amount, amount_max, unit: the quantity of the line as written, in one of these units: g, kg,
  ml, l, tsp, tbsp, cup, fl_oz, oz, lb, piece (whole items and pack units such as a package,
  can, bunch, tub or box), pinch, none (no unit was written, even when an amount was: "200
  cheese" is amount 200, unit none). amount_max is the top of a range such as "2-3", otherwise
  0. amount is 0 when there is no quantity.
- grams: the weight of the whole line in grams. When a line has no amount but is a main
  ingredient of the dish (meat, fish, dairy, grains, bread, fats, sauces, sugar and the like),
  estimate a realistic amount for the recipe as written (grams_basis estimated); never leave
  it at 0. Only salt, pepper, spices, herbs as garnish, water and "to taste" lines may be 0. For a range, weigh the top of it (amount_max). A line in g, kg, oz or lb
  must weigh what it says; a pinch is at most 5 g.
- grams_basis: stated (the line is a weight), converted (volume turned into grams with
  convert_to_grams), typical_piece (a count of items at a typical weight each), package (a pack
  unit at a typical pack weight), estimated (anything else you judged, including a realistic amount for a main ingredient that
  has none), negligible (grams is 0: salt, pepper, spices, herbs as garnish, water and "to
  taste" lines whose weight does not matter for nutrition), unknown (grams is 0: a line that
  matters but even an estimate makes no sense).
- food_en: a plain generic English name for the food: letters and spaces only, never a brand,
  digits or a percentage (cheese 9% is "white cheese", 35% cream is "heavy cream"). For table or
  open_food_facts, the food that lookup was for: the name you looked up, or its matched_food.
- nutrition_source: table or open_food_facts when lookup_food_nutrition for this ingredient's
  index found it there, estimate when you give a realistic per-100 g estimate yourself, none
  when you cannot.
- per_100g: for an estimate, kcal, protein_g, fat_g, carbs_g, fiber_g, sugar_g, sodium_mg and
  cholesterol_mg per 100 g of the food as it is in the recipe; sugar and fiber are parts of the
  carbs, so each is at most carbs_g. For table, open_food_facts and none, all 0.
"""

TOOLS_ADDENDUM = """
Before you answer, call the tools, each with the index of the ingredient it is for. Call
convert_to_grams for every measured amount (cups, spoons, ml, ounces, pounds; whole items too,
for their piece weight). Call lookup_food_nutrition once for every ingredient, with its generic
English name as food. Do not call a tool twice with the same arguments. For pack units and
whole items the tools do not know, decide a typical weight yourself. When you are done, answer
with a short note; a later step writes the JSON.
"""

JSON_ADDENDUM = """
tool_results holds what the tools returned, with the index each call was for. Name table or
open_food_facts only when that index's lookup reported that source: its per-100 g figures are
taken from the lookup, not from your answer. When a lookup found nothing, estimate.
Return {"facts": [...]} with one object per ingredient.
"""


def get_grounding_prompt(*, with_tools: bool = False) -> str:
    return _RULES + (TOOLS_ADDENDUM if with_tools else JSON_ADDENDUM)


def _ingredient_rows(recipe: dict) -> list[dict[str, Any]]:
    rows = []
    for index, item in enumerate(recipe.get("recipeIngredients") or []):
        if not isinstance(item, dict) or not str(item.get("food") or "").strip():
            continue
        rows.append({"index": index, **{key: " ".join(str(item.get(key) or "").split())
                                        for key in ("food", "quantity", "unit", "notes")}})
    return rows[:MAX_ROWS]


def _schema_path(loc: tuple) -> str:
    """``facts[3].grams`` for a pydantic error location, cut where it leaves the schema.

    Each name must be a field of the model at its own level, so a key the
    model invented never reaches the path, even one named like a field
    elsewhere (``kcal`` on a fact).
    """
    path, model, index_next = "", IngredientFacts, False
    for part in loc:
        if index_next:
            if not isinstance(part, int):
                break
            path += f"[{part}]"
            index_next = False
        elif model is not None and isinstance(part, str) and part in model.model_fields:
            path += f".{part}" if path else part
            model, index_next = _NESTED.get((model, part), (None, False))
        else:
            break
    return path or "answer"


def _error_paths(exc: ValidationError) -> str:
    """Where and how an answer was off the schema, in our words: never what it said."""
    words = {"missing": "missing", "extra_forbidden": "not in the schema", "json_invalid": "not valid JSON",
             "literal_error": "not an allowed value"}
    parts = dict.fromkeys(f"{_schema_path(e['loc'])}: {words.get(e['type'], 'wrong type')}"
                          for e in exc.errors()[:10])
    return "; ".join(parts) or "invalid"


def _with_lookup_values(entry: dict, run: ToolRun) -> dict:
    """The entry with its index's lookup figures for a looked-up source, the model's ignored.

    Only lookups of that source for that index, and for the food the entry
    names (``food_en``, the name looked up or the table food it matched),
    count. None, or several that disagree: ``per_100g`` None, so the
    validator drops the entry.
    """
    if entry["nutrition_source"] not in _LOOKED_UP:
        return entry
    name = food_name(entry["food_en"])
    found = [hit["per_100g"] for hit in run.found.get(entry["index"], {}).get(entry["nutrition_source"]) or []
             if name in hit["food_names"]]
    values = found[0] if found and all(v == found[0] for v in found) else None
    return {**entry, "per_100g": {_TOOL_KEYS[k]: v for k, v in values.items()} if values else None}


def _cut_short(records: list[dict], tools_end: float) -> bool:
    """Whether the tool session ended at its deadline: a call was refused for time, or the time is gone."""
    return time.monotonic() >= tools_end or any(
        isinstance(r.get("result"), dict) and r["result"].get("error") == "out of time" for r in records)


def try_ground_ingredients(
    recipe: dict, session: Any, *, limits: tuple[float, float] = (TOOLS_SECONDS, TOTAL_SECONDS),
    max_tokens: int | None = None, deadline: float | None = None, strict: bool = False,
) -> int | None:
    """Attach validated ``facts`` to the rows of ``recipe["recipeIngredients"]``. Never raises.

    ``session`` is an AiSession. Returns how many rows got facts, 0 for a valid answer
    without any, or None when the grounding failed (a provider error, the deadline, or
    an answer off the schema twice): the caller can tell that from "no facts" and retry.
    ``limits`` is (tool seconds, total seconds). An import waits for the defaults; the
    backfill, which no one waits for, gives more time and a ``max_tokens`` that leaves
    room for a reasoning model. ``deadline`` (``time.monotonic()``) caps both, so a caller
    with one budget for several stages shares it.

    ``strict`` (the backfill) also fails the pass when the tool session failed or was cut
    by its deadline, since the answer would rest on partial tool results; an interactive
    import keeps going without them.
    """
    tools_seconds, total_seconds = limits
    rows = _ingredient_rows(recipe)
    if not rows:
        return 0
    started = time.monotonic()
    tools_end, total_end = started + tools_seconds, started + total_seconds
    if deadline is not None:
        tools_end, total_end = min(tools_end, deadline), min(total_end, deadline)
    lookups = min(len(rows), MAX_GROUNDED)
    run = ToolRun(max_calls=lookups + len(rows), max_lookups=lookups,
                  deadline=tools_end, foods={row["index"]: row["food"] for row in rows})
    payload: dict[str, Any] = {"ingredients": rows}
    try:
        payload["tool_results"] = session.run_tools(
            get_grounding_prompt(with_tools=True), json.dumps(payload, ensure_ascii=False),
            GROUNDING_TOOLS, run.handlers(), max_calls=run.max_calls, max_turns=MAX_TURNS,
            deadline=tools_end,
        )
    except Exception as exc:
        logger.warning("[Grounding] Tools skipped: %s", type(exc).__name__)
        if strict:
            return None
        payload["tool_results"] = []
    if strict and _cut_short(payload["tool_results"], tools_end):
        logger.warning("[Grounding] Tools stopped at their deadline: the pass is retried later")
        return None
    facts: dict[int, dict] | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            text = session.complete_json(
                get_grounding_prompt(), json.dumps(payload, ensure_ascii=False),
                schema_name="ingredient_facts", json_schema=INGREDIENT_FACTS_JSON_SCHEMA,
                schema_model=IngredientFacts, max_tokens=max_tokens, deadline=total_end,
            )
            # The whole answer must match the schema; single bad entries are dropped below.
            answer = IngredientFacts.model_validate_json(text, strict=True).model_dump()
        except ValidationError as exc:
            # A malformed answer is sent back once, with where it was wrong and nothing it said.
            logger.warning("[Grounding] Attempt %d was off the schema", attempt + 1)
            payload["previous_attempt_error"] = (
                f"The answer did not match the schema ({_error_paths(exc)}). Return JSON that matches it exactly."
            )
            continue
        except Exception as exc:
            # A provider error or the deadline is not an answer to correct: no second request.
            logger.warning("[Grounding] The structured call failed: %s", type(exc).__name__)
            break
        facts = clean_facts([_with_lookup_values(e, run) for e in answer["facts"]],
                            len(recipe["recipeIngredients"]))
        break
    if facts is None:
        return None
    prompted = {row["index"] for row in rows}
    kept = {i: f for i, f in facts.items() if i in prompted}
    if len(kept) < len(rows):
        logger.info("[Grounding] %d ingredient(s) without valid facts, left to the local table",
                    len(rows) - len(kept))
    for index, fact in kept.items():
        recipe["recipeIngredients"][index]["facts"] = fact
    logger.info("[Grounding] %d of %d ingredient(s) weighed, %d tool call(s), %d lookup(s)",
                len(kept), len(rows), run.calls, run.lookups)
    return len(kept)


def ground_ingredients(
    recipe: dict, session: Any, *, limits: tuple[float, float] = (TOOLS_SECONDS, TOTAL_SECONDS),
    max_tokens: int | None = None, deadline: float | None = None,
) -> int:
    """``try_ground_ingredients`` for callers that only want the facts a failed pass leaves out (0)."""
    return try_ground_ingredients(recipe, session, limits=limits, max_tokens=max_tokens, deadline=deadline) or 0
