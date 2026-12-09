"""Grounding tools the Chef may call while it estimates servings and times.

Two small functions the model can ask for instead of guessing: how many grams
a quantity is, and what an ingredient the local table does not know contains.
A ``ToolRun`` caps how much one recipe may ask for and keeps the nutrition the
lookups found, so the stored per-serving figures can use it.
"""

from __future__ import annotations

import time
import unicodedata
from functools import partial
from typing import Any, Callable

import nutrition
from helpers import setup_logger
from nutrition import NUTRIENT_KEYS, _FOODS, _fold_food, match_food, override_key
from units import quantity_to_grams, unit_family

logger = setup_logger(__name__)

MAX_LOOKUPS = 6
MAX_CALLS = 40
MAX_FOOD_NAME = 60

_METHODS = {"mass": "mass", "volume": "volume", "count": "piece", "pinch": "pinch"}


def convert_to_grams(quantity: str, unit: str, ingredient: str) -> dict:
    """Convert a recipe quantity and unit into grams for one ingredient.

    Uses the density or piece weight the local food table knows for the
    ingredient; anything else counts as water. Runs locally, with no network.
    Returns ``{"grams", "matched_food", "method"}``, where ``grams`` is None
    and ``method`` is ``unknown`` when the unit cannot be converted.
    """
    canon = match_food(ingredient)
    meta = _FOODS.get(canon or "") or {}
    piece_g = meta.get("piece_g")
    grams = quantity_to_grams(
        quantity,
        unit,
        density_g_per_ml=float(meta.get("density") or 1.0),
        piece_grams=float(piece_g) if piece_g else None,
    )
    family, _size = unit_family(unit)
    if grams is None:
        method = "unknown"
    else:
        method = _METHODS.get(family, "piece")
    return {
        "grams": round(grams, 1) if grams is not None else None,
        "matched_food": canon,
        "method": method,
    }


def plain_food_name(value: Any) -> str | None:
    """``value`` as plain words, or None: a food name leaves the server in a search, so it is checked first.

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


def _per_100g(values) -> dict:
    return {key: round(float(v), 1) for key, v in zip(NUTRIENT_KEYS, values)}


def _lookup(food: str, deadline: float | None = None) -> tuple[dict, dict | None]:
    """The tool result plus the food-table style record behind it, if found."""
    canon = match_food(food)
    if canon:
        meta = _FOODS[canon]
        record: dict[str, Any] = {"n": meta["n"], "density": float(meta.get("density") or 1.0)}
        if meta.get("piece_g"):
            record["piece_g"] = float(meta["piece_g"])
        return {"found": True, "source": "table", "matched_food": canon,
                "per_100g": _per_100g(meta["n"])}, record

    if not nutrition._lookup_enabled():
        return {"found": False, "source": "none", "reason": "lookup disabled", "per_100g": {}}, None

    key = _fold_food(food)
    with nutrition._off_cache_lock:
        cached = key in nutrition._off_cache
    remote = nutrition._search_open_food_facts(food, deadline=deadline)
    if remote is not None:
        return {"found": True, "source": "open_food_facts",
                "per_100g": _per_100g(remote)}, {"n": remote, "density": 1.0}

    with nutrition._off_cache_lock:
        answered = cached or key in nutrition._off_cache
    # A miss is cached; a spent budget or a failed request is not.
    reason = "not found" if answered else "budget spent or lookup failed"
    return {"found": False, "source": "none", "reason": reason, "per_100g": {}}, None


def lookup_food_nutrition(
    food: str, ingredient: str, overrides: dict[str, dict[str, Any]] | None = None,
    deadline: float | None = None,
) -> dict:
    """Look up per-100 g nutrition for a generic food name.

    ``food`` is a plain generic name for the ingredient (for example
    ``canola oil``); ``ingredient`` is the ingredient exactly as the recipe
    lists it. The local table is tried first, then Open Food Facts when
    Settings allows the live lookup. Never raises: a disabled lookup, a spent
    request budget or no match comes back as ``{"found": False, ...}``.
    Returns ``{"found", "source", "per_100g"}`` with source ``table``,
    ``open_food_facts`` or ``none``.

    When ``overrides`` is given and the table does not match ``ingredient``,
    what was found is stored there under ``override_key(ingredient)``.
    ``deadline`` (``time.monotonic()``) bounds the Open Food Facts request.
    """
    result, record = _lookup(food, deadline)
    if overrides is not None and record is not None and not match_food(ingredient):
        key = override_key(ingredient)
        if key:
            overrides[key] = record
    return result


CHEF_TOOLS: list[dict[str, Any]] = [
    {
        "name": "convert_to_grams",
        "description": (
            "Convert a quantity and unit of one recipe ingredient into grams, "
            "using the ingredient's density or piece weight when known."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "quantity": {"type": "string", "description": "Amount as written, e.g. 1.5 or 1/2."},
                "unit": {"type": "string", "description": "Unit as written, e.g. cup, tbsp, g. Empty for whole pieces."},
                "ingredient": {"type": "string", "description": "Ingredient name as the recipe lists it."},
            },
            "required": ["quantity", "unit", "ingredient"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lookup_food_nutrition",
        "description": (
            "Look up per-100 g nutrition for an ingredient the recipe table "
            "did not recognise. Give a plain generic English food name."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "food": {"type": "string", "description": "Generic English food name, e.g. canola oil."},
                "ingredient": {"type": "string", "description": "Ingredient name exactly as the recipe lists it."},
            },
            "required": ["food", "ingredient"],
            "additionalProperties": False,
        },
    },
]

_PARAMS = {tool["name"]: tuple(tool["input_schema"]["required"]) for tool in CHEF_TOOLS}

_INDEX = {"type": "integer", "description": "The ingredient's index, as given in the recipe."}


def _bound(tool: dict, description: str, drop: tuple[str, ...] = ()) -> dict:
    """``tool`` for the grounding step: it also takes the prompted ingredient's index."""
    schema = tool["input_schema"]
    properties = {k: v for k, v in schema["properties"].items() if k not in drop}
    return {"name": tool["name"], "description": description, "input_schema": {
        **schema, "properties": {"index": _INDEX, **properties},
        "required": ["index", *(k for k in schema["required"] if k not in drop)],
    }}


# The same two tools for the grounding step (ingredient_grounding.py), each call
# bound to one prompted ingredient by its index. The yield step keeps CHEF_TOOLS.
GROUNDING_TOOLS: list[dict[str, Any]] = [
    _bound(CHEF_TOOLS[0], CHEF_TOOLS[0]["description"]),
    _bound(CHEF_TOOLS[1], "Look up per-100 g nutrition for one ingredient of the recipe. "
                          "Give a plain generic English food name.", drop=("ingredient",)),
]
_GROUNDING_PARAMS = {tool["name"]: tuple(tool["input_schema"]["required"]) for tool in GROUNDING_TOOLS}


class ToolRun:
    """The tool calls one recipe makes: caps, and nutrition found on the way.

    ``overrides`` maps ``override_key`` of an ingredient, as the recipe lists
    it, to a food-table style record, for ingredients the table does not
    match. They live only here, never in a process-wide cache, so one
    recipe's lookups cannot change another's figures.

    Arguments arrive already trimmed by ``AiSession.run_tools``. With a
    ``deadline`` (``time.monotonic()``) a lookup may take only the time left.

    Given ``foods`` (the grounding step: each prompted ingredient's index and
    the food its row names), the tools are ``GROUNDING_TOOLS``: each call names
    one of those indexes. A lookup for a row whose food the table knows must
    be for that table food; for any other row the model's generic name is
    looked up. A name the table does not know may leave the server only as
    plain words (``plain_food_name``), in either step: a note copied into
    the argument is refused before any request. ``found`` keeps every successful lookup under its index and
    source: the foods it was for (``food_names``) and its per-100 g.
    """

    def __init__(self, max_calls: int = MAX_CALLS, max_lookups: int = MAX_LOOKUPS,
                 deadline: float | None = None, foods: dict[int, str] | None = None) -> None:
        self.overrides: dict[str, dict[str, Any]] = {}
        self.calls = 0
        self.lookups = 0
        self.max_calls = max_calls
        self.max_lookups = max_lookups
        self.deadline = deadline
        self.foods = dict(foods) if foods is not None else None
        self.found: dict[int, dict[str, list[dict]]] = {}
        self._params = _PARAMS if self.foods is None else _GROUNDING_PARAMS

    def handlers(self) -> dict[str, Callable[[dict], dict]]:
        return {name: partial(self.call, name) for name in self._params}

    def call(self, name: str, args: Any) -> dict:
        if name not in self._params:
            return {"error": "unknown tool"}
        if self.calls >= self.max_calls:
            return {"error": "limit reached"}
        if name == "lookup_food_nutrition" and self.lookups >= self.max_lookups:
            return {"error": "limit reached"}
        if self.deadline is not None and self.deadline <= time.monotonic():
            return {"error": "out of time"}
        self.calls += 1
        raw = args if isinstance(args, dict) else {}
        params = {param: str(raw.get(param) or "") for param in self._params[name]}
        index = None
        if self.foods is not None:
            # The index arrives as text, like every argument.
            text = params.pop("index")
            index = int(text) if text.isdigit() else None
            if index not in self.foods:
                return {"error": "unknown index"}

        if name == "convert_to_grams":
            return convert_to_grams(**params)

        if not params["food"].strip():
            return {"error": "food is required"}
        if index is not None:
            canon = match_food(self.foods[index])
            if canon and match_food(params["food"]) != canon:
                return {"error": "wrong food for this ingredient", "food": canon}
        if not match_food(params["food"]) and plain_food_name(params["food"]) is None:
            return {"error": "food must be a plain generic name: letters, spaces, hyphens, apostrophes,"
                             f" at most {MAX_FOOD_NAME} characters"}
        self.lookups += 1
        result = lookup_food_nutrition(
            params["food"], params.get("ingredient") or params["food"], self.overrides, self.deadline)
        if index is not None and result.get("found"):
            names = {food_name(params["food"]), food_name(result.get("matched_food") or "")} - {""}
            self.found.setdefault(index, {}).setdefault(str(result["source"]), []).append(
                {"food_names": names, "per_100g": result["per_100g"]})
        return result


def food_name(food: str) -> str:
    """A food name as a lookup and a fact are compared: case and spacing ignored."""
    return " ".join(str(food).split()).casefold()
