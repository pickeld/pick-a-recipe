"""What the model says about each ingredient, checked here, and the sums on top.

After extraction the model weighs every ingredient with the nutrition tools and
answers with structured facts (ingredient_grounding.py). This module only
validates them (types, enums, ranges) and does arithmetic: a bad entry is
dropped, never repaired, and that ingredient falls back to the local food table
like a recipe saved without grounding.
"""

from __future__ import annotations

import json
import math
from typing import Any

from nutrition import (
    NUTRIENT_KEYS,
    _add,
    _nutrients_for,
    _scale,
    _zero,
    ingredient_grams,
    match_food,
)

UNITS = ("g", "kg", "ml", "l", "tsp", "tbsp", "cup", "fl_oz", "oz", "lb", "piece", "pinch", "none")
GRAMS_BASES = ("stated", "converted", "typical_piece", "package", "estimated", "unknown",
               "negligible")
NUTRITION_SOURCES = ("table", "open_food_facts", "estimate", "none")

# Per 100 g, in the order of nutrition.NUTRIENT_KEYS. The upper bounds are what
# the densest real foods reach (pure fat 900 kcal, salt 38,758 mg sodium).
PER_100G_BOUNDS: dict[str, tuple[float, float]] = {
    "kcal": (0, 902),
    "protein_g": (0, 100),
    "fat_g": (0, 100),
    "carbs_g": (0, 100),
    "fiber_g": (0, 100),
    "sugar_g": (0, 100),
    "sodium_mg": (0, 40000),
    "cholesterol_mg": (0, 5000),
}
PER_100G_KEYS = tuple(PER_100G_BOUNDS)

MAX_GRAMS = 20000
MAX_AMOUNT = 100000
MAX_FOOD_CHARS = 100
# Protein, fat and carbohydrate share the 100 g; a little slack for rounding.
MAX_MACRO_SUM = 105
# Sugar and fiber are parts of the carbohydrates; a gram of slack for rounding.
PART_OF_CARBS_SLACK = 1.0
# A written weight and the model's grams may differ by rounding ("1 oz" as 28 g or 30 g).
GRAMS_TOLERANCE = 0.1
GRAMS_TOLERANCE_ABS = 1.0
MASS_UNIT_GRAMS = {"g": 1.0, "kg": 1000.0, "oz": 28.3495, "lb": 453.592}
# A pinch is a few grains; more than this is a different quantity.
MAX_PINCH_GRAMS = 5


def _number(value: Any, low: float, high: float) -> float | None:
    """``value`` as a float when it is a number inside the bounds.

    The bounds are compared before any float conversion: an int of 10**400
    must be dropped, not raise OverflowError.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value < low or value > high:
        return None
    return float(value)


def _per_100g(raw: Any) -> dict[str, float] | None:
    if not isinstance(raw, dict):
        return None
    out = {}
    for key, (low, high) in PER_100G_BOUNDS.items():
        value = _number(raw.get(key), low, high)
        if value is None:
            return None
        out[key] = round(value, 2)
    if out["protein_g"] + out["fat_g"] + out["carbs_g"] > MAX_MACRO_SUM:
        return None
    if max(out["sugar_g"], out["fiber_g"]) > out["carbs_g"] + PART_OF_CARBS_SLACK:
        return None
    return out


def _grams_agree(unit: str, amount: float, amount_max: float, grams: float) -> bool:
    """Whether the weight fits the quantity when the line is written as a weight.

    For a range the larger end is the one weighed (``amount_max``, else ``amount``).
    """
    if unit == "pinch":
        return grams <= MAX_PINCH_GRAMS
    factor = MASS_UNIT_GRAMS.get(unit)
    top = amount_max or amount
    if factor is None or top <= 0:
        return True
    expected = top * factor
    return abs(grams - expected) <= max(expected * GRAMS_TOLERANCE, GRAMS_TOLERANCE_ABS)


def check_fact(raw: Any) -> dict | None:
    """One ingredient's facts when every field is valid, else None.

    The result has exactly ``amount``, ``amount_max``, ``unit``, ``grams``,
    ``grams_basis``, ``food_en``, ``per_100g`` and ``nutrition_source``.
    ``per_100g`` is None when the source is ``none``: nothing was found.
    """
    if not isinstance(raw, dict):
        return None
    amount = _number(raw.get("amount"), 0, MAX_AMOUNT)
    amount_max = _number(raw.get("amount_max"), 0, MAX_AMOUNT)
    grams = _number(raw.get("grams"), 0, MAX_GRAMS)
    if amount is None or amount_max is None or grams is None:
        return None
    # A range has to be one: 0 means "no upper end".
    if amount_max and amount_max < amount:
        return None
    unit, basis, source = raw.get("unit"), raw.get("grams_basis"), raw.get("nutrition_source")
    if unit not in UNITS or basis not in GRAMS_BASES or source not in NUTRITION_SOURCES:
        return None
    # A weight has to say where it came from.
    if grams > 0 and basis in ("unknown", "negligible"):
        return None
    # A line written as a weight (or a pinch) cannot weigh something else.
    if not _grams_agree(unit, amount, amount_max, grams):
        return None
    food = raw.get("food_en")
    if not isinstance(food, str):
        return None
    food = " ".join(food.split())
    if len(food) > MAX_FOOD_CHARS:
        return None
    per_100g = _per_100g(raw.get("per_100g"))
    if source != "none" and per_100g is None:
        return None
    # Kept as validated: a rounded copy could fail this check when it is read back.
    return {
        "amount": amount, "amount_max": amount_max, "unit": unit,
        "grams": grams, "grams_basis": basis, "food_en": food,
        "per_100g": per_100g if source != "none" else None, "nutrition_source": source,
    }


def clean_facts(raw: Any, count: int) -> dict[int, dict]:
    """The valid entries of the model's ``facts`` list, by ingredient index.

    An index outside ``0..count-1`` or not an integer drops the entry; an index
    given twice drops every entry for it, since neither can be trusted.
    """
    seen: set[int] = set()
    repeated: set[int] = set()
    out: dict[int, dict] = {}
    for entry in raw if isinstance(raw, list) else []:
        index = entry.get("index") if isinstance(entry, dict) else None
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
            continue
        if index in seen:
            repeated.add(index)
            continue
        seen.add(index)
        fact = check_fact(entry)
        if fact:
            out[index] = fact
    return {i: fact for i, fact in out.items() if i not in repeated}


# ===== Stored on recipe_ingredients =====

FACT_COLUMNS = (
    "grams", "grams_basis", "food_en", "per_100g", "nutrition_source", "unit_code",
    "fact_amount", "fact_amount_max",
)


def fact_columns(fact: dict | None) -> tuple:
    """The values of ``FACT_COLUMNS`` for one ingredient; all NULL without facts."""
    if not fact:
        return (None,) * len(FACT_COLUMNS)
    per_100g = json.dumps(fact["per_100g"]) if fact["per_100g"] else None
    return (fact["grams"], fact["grams_basis"], fact["food_en"], per_100g,
            fact["nutrition_source"], fact["unit"], fact["amount"], fact["amount_max"])


def facts_from_row(row: dict) -> dict | None:
    """The facts a stored ingredient row carries, re-checked; None when it has none."""
    if row.get("grams_basis") is None:
        return None
    try:
        per_100g = json.loads(row["per_100g"]) if row.get("per_100g") else None
    except ValueError:
        return None
    return check_fact({
        "amount": row.get("fact_amount") or 0, "amount_max": row.get("fact_amount_max") or 0,
        "unit": row.get("unit_code"), "grams": row.get("grams") or 0,
        "grams_basis": row.get("grams_basis"), "food_en": row.get("food_en") or "",
        "per_100g": per_100g, "nutrition_source": row.get("nutrition_source"),
    })


# ===== Arithmetic =====

def _row_facts(item: dict) -> dict | None:
    return item.get("facts") or facts_from_row(item)


def estimate_nutrition(ingredients: list[dict], servings: float | None) -> dict | None:
    """Recipe nutrition from the grams and per-100 g facts of each ingredient.

    A row with facts counts ``grams x per_100g / 100``. A row without them (an
    edited line, a recipe saved before grounding) is weighed and costed by the
    local food table, as before. ``servings`` None means unknown: ``per_serving``
    is then None and the total is kept.

    Returns ``{"total", "per_serving", "matched", "usable", "servings",
    "coverage", "looked_up", "estimated", "ingredients"}`` (kcal, g, mg), or
    None when nothing could be weighed and costed. ``coverage`` is the share of
    the weighed ingredients' grams, estimated weights included, that has
    nutrition, capped by the share of the lines that matter (everything but
    ``negligible`` ones) that were weighed and costed, so a main ingredient left
    at 0 g lowers it: None when no weight is known. ``looked_up`` counts lines costed
    from the table or Open Food Facts, ``estimated`` those the model estimated.
    ``ingredients`` is the per-line breakdown (index, food, matched, grams,
    kcal, source, grams_basis).
    """
    total = _zero()
    usable = matched = looked_up = estimated = negligible = 0
    weighed = covered = 0.0
    breakdown: list[dict[str, Any]] = []
    for index, item in enumerate(ingredients):
        food = str(item.get("food") or "").strip()
        if not food:
            continue
        usable += 1
        facts = _row_facts(item)
        line: dict[str, Any] = {"index": index, "food": food, "matched": False}
        if facts:
            grams, per_100g = facts["grams"], facts["per_100g"]
            source, basis = facts["nutrition_source"], facts["grams_basis"]
        else:
            resolved = _nutrients_for(food)
            grams = ingredient_grams(item) or 0.0
            per_100g = dict(zip(PER_100G_KEYS, resolved[1]["n"])) if resolved else None
            source = ("table" if match_food(food) else "open_food_facts") if resolved else "none"
            basis = "converted" if grams else "unknown"
        if basis == "negligible":
            negligible += 1
            line["grams_basis"] = basis
        if grams > 0:
            weighed += grams
            line.update(grams=round(grams, 1), grams_basis=basis)
        # A line with no weight adds nothing, so it is not counted as costed.
        if per_100g and grams > 0:
            contribution = _scale(tuple(per_100g[k] for k in PER_100G_KEYS), grams)
            total = _add(total, contribution)
            covered += grams
            matched += 1
            if source == "estimate":
                estimated += 1
            else:
                looked_up += 1
            line.update(matched=True, kcal=round(contribution[0]), source=source)
        breakdown.append(line)

    if covered <= 0:
        return None
    # Both figures come from the unrounded sum, never one from the other's rounding.
    exact = dict(zip(NUTRIENT_KEYS, total))
    known = bool(servings and servings > 0)
    # Weight share alone lets unweighed main lines drop out of the denominator.
    mattering = usable - negligible
    coverage = None
    if weighed:
        coverage = min(covered / weighed, matched / mattering if mattering else 1.0)
    return {
        "total": {k: round(v, 1) for k, v in exact.items()},
        "per_serving": {k: round(v / servings, 1) for k, v in exact.items()} if known else None,
        "matched": matched, "usable": usable, "servings": servings if known else None,
        "coverage": round(coverage, 3) if coverage is not None else None,
        "looked_up": looked_up, "estimated": estimated, "ingredients": breakdown,
    }
