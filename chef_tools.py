"""Grounding tools the Chef may call while it estimates servings and times.

Two small functions the model can ask for instead of guessing: how many grams
a quantity is, and what an ingredient the local table does not know contains.
A ``ToolRun`` caps how much one recipe may ask for and keeps the nutrition the
lookups found, so the stored per-serving figures can use it.
"""

from __future__ import annotations

from functools import partial
from typing import Any, Callable

import nutrition
from helpers import setup_logger
from nutrition import NUTRIENT_KEYS, _FOODS, _fold_food, match_food
from units import quantity_to_grams, unit_family

logger = setup_logger(__name__)

MAX_TEXT = 120
MAX_LOOKUPS = 6
MAX_CALLS = 40

_METHODS = {"mass": "mass", "volume": "volume", "count": "piece", "pinch": "pinch"}


def _text(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())[:MAX_TEXT]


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


def _per_100g(values) -> dict:
    return {key: round(float(v), 1) for key, v in zip(NUTRIENT_KEYS, values)}


def _lookup(food: str) -> tuple[dict, dict | None]:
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
    remote = nutrition._search_open_food_facts(food)
    if remote is not None:
        return {"found": True, "source": "open_food_facts",
                "per_100g": _per_100g(remote)}, {"n": remote, "density": 1.0}

    with nutrition._off_cache_lock:
        answered = cached or key in nutrition._off_cache
    # A miss is cached; a spent budget or a failed request is not.
    reason = "not found" if answered else "budget spent or lookup failed"
    return {"found": False, "source": "none", "reason": reason, "per_100g": {}}, None


def lookup_food_nutrition(food: str, ingredient: str) -> dict:
    """Look up per-100 g nutrition for a generic food name.

    ``food`` is a plain generic name for the ingredient (for example
    ``canola oil``); ``ingredient`` is the ingredient exactly as the recipe
    lists it. The local table is tried first, then Open Food Facts when
    Settings allows the live lookup. Never raises: a disabled lookup, a spent
    request budget or no match comes back as ``{"found": False, ...}``.
    Returns ``{"found", "source", "per_100g"}`` with source ``table``,
    ``open_food_facts`` or ``none``.
    """
    result, _record = _lookup(food)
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

TOOL_HANDLERS: dict[str, Callable[..., dict]] = {
    "convert_to_grams": convert_to_grams,
    "lookup_food_nutrition": lookup_food_nutrition,
}

_PARAMS = {tool["name"]: tuple(tool["input_schema"]["required"]) for tool in CHEF_TOOLS}


class ToolRun:
    """The tool calls one recipe makes: caps, and nutrition found on the way.

    ``overrides`` maps a folded ingredient name, as the recipe lists it, to a
    food-table style record, for ingredients the table does not match.
    """

    def __init__(self) -> None:
        self.overrides: dict[str, dict[str, Any]] = {}
        self.calls = 0
        self.lookups = 0

    def handlers(self) -> dict[str, Callable[[dict], dict]]:
        return {name: partial(self.call, name) for name in TOOL_HANDLERS}

    def call(self, name: str, args: Any) -> dict:
        if name not in TOOL_HANDLERS:
            return {"error": "unknown tool"}
        if self.calls >= MAX_CALLS:
            return {"error": "limit reached"}
        if name == "lookup_food_nutrition" and self.lookups >= MAX_LOOKUPS:
            return {"error": "limit reached"}
        self.calls += 1
        raw = args if isinstance(args, dict) else {}
        clean = {param: _text(raw.get(param)) for param in _PARAMS[name]}

        if name == "convert_to_grams":
            return convert_to_grams(**clean)

        if not clean["food"]:
            return {"error": "food is required"}
        self.lookups += 1
        result, record = _lookup(clean["food"])
        if record is not None:
            self._record(clean["ingredient"] or clean["food"], record)
        return result

    def _record(self, ingredient: str, record: dict[str, Any]) -> None:
        if match_food(ingredient):
            return
        key = _fold_food(ingredient)
        if not key:
            return
        self.overrides[key] = record
        with nutrition._off_cache_lock:
            if nutrition._off_cache.get(key) is None:
                nutrition._off_cache[key] = record["n"]
