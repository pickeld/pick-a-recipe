"""Kosher category of a recipe: meat (בשרי), dairy (חלבי) or parve (פרווה).

The computed value is a *suggestion* from keywords, never a ruling: the UI
labels it "suggested", and a value the user sets wins and is shown as theirs.
Because people may rely on it, the classifier prefers "unknown" to a wrong
"parve".

Rules, per ingredient (its food name plus its notes), first match wins:

1. Plant foods named after animal products ("coconut milk", "peanut butter",
   "eggplant", "חלב סויה") are recognized as parve, and the phrase is removed
   before the checks below.
2. A substitute marker ("vegan", "plant-based", "imitation", "non-dairy",
   "parve", "צמחי", "טבעוני", soup powder) makes the ingredient unknown: the
   words alone can't tell a real product from its parve imitation, so
   "vegan chicken" is neither meat nor parve.
3. Meat or poultry (``foods.MEAT`` plus the extras below) is meat. Stock or
   broth named after meat ("chicken stock") counts as meat.
4. An ambiguous food is unknown: margarine, creamer, whipped topping,
   whipping cream (often parve in Israeli recipes), stock, broth, bouillon.
5. Dairy (``foods.DAIRY`` plus the extras below) is dairy. Eggs are not dairy.
6. Fish, eggs and foods positively recognized as parve (produce, spices,
   grains, oils, legumes, nuts...) are parve.
7. Anything else is unknown.

Per recipe:

- no ingredients: unknown;
- any meat and any dairy ingredient: mixed (flagged, not kosher as written);
- any meat: meat; any dairy: dairy (a definite claim, whatever else is in it);
- parve only when every ingredient is parve;
- otherwise unknown.

The planner warns only on meat and dairy (and mixed) values; unknown never
triggers it.
"""

from __future__ import annotations

import re
import sqlite3

from kitchen import db, foods
from kitchen.aisles import _KEYWORDS

VALUES = ("meat", "dairy", "parve", "mixed", "unknown")
# What a user may set. "mixed" and "unknown" describe the classifier's doubt.
USER_VALUES = ("meat", "dairy", "parve")

# Bump when the rules change: stored suggestions are then recomputed lazily.
RULES_VERSION = "1"
_META_KEY = "kosher_rules"

_MEAT_EXTRA = (
    "meat", "veal", "duck", "goose", "liver", "ham", "salami", "pastrami", "pepperoni", "prosciutto",
    "chorizo", "hot dog", "burger", "schnitzel", "shawarma", "kebab", "lard", "suet", "bone marrow",
    "עגל", "ברווז", "אווז", "כבד", "סלמי", "פסטרמה", "קבב", "המבורגר", "שווארמה", "פרגיות", "אנטריקוט",
    "צלעות", "כרעיים", "שוקיים", "כנפיים", "שומן",
)
_DAIRY_EXTRA = (
    "ghee", "kefir", "mascarpone", "cheddar", "halloumi", "brie", "gouda", "whey", "casein", "paneer",
    "custard", "גאודה", "צהובה", "קשקבל", "חלומי", "מסקרפונה", "קפיר", "גהי", "רוויון", "חמאת",
)
_SUBSTITUTE_MARKERS = (
    "vegan", "plant-based", "plant based", "imitation", "substitute", "non-dairy", "nondairy",
    "dairy-free", "dairy free", "meatless", "meat-free", "parve", "pareve", "soy protein",
    "soup powder", "soup mix", "consomme powder",
    "צמחי", "טבעוני", "פרווה", "ללא חלב", "מחליף", "תחליף", "אבקת מרק", "ריץ'",
)
_AMBIGUOUS = (
    "margarine", "creamer", "whipped topping", "whip topping", "whipping cream", "stock", "broth",
    "bouillon", "מרגרינה", "קצפת", "שמנת מתוקה", "שמנת להקצפה", "ציר",
)
# Grocery words that are parve as far as meat and dairy go. Bakery items,
# chocolate, cookies and crackers are left out: they often contain dairy.
_PARVE_EXTRA = (
    "tofu", "nut", "almond", "walnut", "pecan", "pistachio", "cashew", "hazelnut", "peanut", "seed",
    "sesame", "olive", "caper", "pickle", "raisin", "date", "lentil", "bean", "chickpea", "oat",
    "sugar", "water", "salt", "baking powder", "baking soda", "cornstarch", "starch", "potato",
    "vegetable", "fruit", "lettuce", "arugula", "radish", "jam", "maple", "agar",
    "טופו", "שקד", "צנובר", "פיסטוק", "קשיו", "בוטנ", "אגוז", "גרעינ", "שומשום", "זית", "צלף",
    "חמוצ", "צימוק", "תמר", "עדש", "שעועית", "חומוס", "סוכר", "מים", "מלח", "קורנפלור", "עמילן",
    "ירק", "פרי", "ריבה", "רוקט", "צנון",
)
_PARVE_AISLES = ("produce", "spices", "pantry", "canned", "frozen", "drinks")
_NOT_PARVE = ("stock", "broth", "ציר", "breadcrumb", "פירורי לחם", "baking", "ice cream", "גלידה")

MEAT_WORDS = foods.MEAT + _MEAT_EXTRA
DAIRY_WORDS = foods.DAIRY + _DAIRY_EXTRA
PARVE_WORDS = tuple(dict.fromkeys(
    w for aisle in _PARVE_AISLES for w in _KEYWORDS[aisle] if w not in _NOT_PARVE
)) + foods.FISH + foods.EGGS + _PARVE_EXTRA

_PARVE_MARK = " plantfood "
# Names that contain a meat word but are not meat; removed without a verdict.
_NOT_MEAT = ("minced", "hamburger bun", "burger bun", "hot dog bun", "duck sauce", "לחמניות המבורגר", "לחמניית המבורגר")


def _has(words: tuple[str, ...], text: str) -> bool:
    for word in words:
        if foods.has_hebrew(word):
            if foods.keyword_in(word, text):
                return True
        # English keywords match at a word start, so "ham" misses "graham".
        elif re.search(r"(?<![a-z])" + re.escape(word), text):
            return True
    return False


def classify_ingredient(text: str) -> str:
    """meat, dairy, parve or unknown for one ingredient line (rules above)."""
    folded = " ".join(str(text or "").casefold().split())
    if not folded:
        return "unknown"
    folded, _ = foods.strip_phrases(folded, foods.GLUTEN_FREE_MARKERS)
    # "חלבון" (egg white) starts with the dairy stem "חלב".
    folded, _ = foods.strip_phrases(folded, ("חלבונים", "חלבון"), " ביצה ")
    folded, _ = foods.strip_phrases(folded, _NOT_MEAT)
    folded, plant = foods.strip_phrases(folded, foods.PLANT_LOOKALIKES, _PARVE_MARK)
    if _has(_SUBSTITUTE_MARKERS, folded):
        return "unknown"
    if _has(MEAT_WORDS, folded):
        return "meat"
    if _has(_AMBIGUOUS, folded):
        return "unknown"
    if _has(DAIRY_WORDS, folded):
        return "dairy"
    if plant or _has(PARVE_WORDS, folded):
        return "parve"
    return "unknown"


def combine(kinds: list[str]) -> str:
    if not kinds:
        return "unknown"
    meat, dairy = "meat" in kinds, "dairy" in kinds
    if meat and dairy:
        return "mixed"
    if meat:
        return "meat"
    if dairy:
        return "dairy"
    if all(k == "parve" for k in kinds):
        return "parve"
    return "unknown"


def _ingredient_text(ing: dict | sqlite3.Row) -> str:
    return f"{ing['food'] or ''} {ing['notes'] or ''}"


def classify(ingredients: list[dict] | list[sqlite3.Row]) -> str:
    return combine([classify_ingredient(_ingredient_text(i)) for i in ingredients])


def explain(ingredients: list[dict]) -> dict[str, list[str]]:
    """The ingredients behind a suggestion: foods found meat, dairy or unknown."""
    out: dict[str, list[str]] = {"meat": [], "dairy": [], "unknown": []}
    for ing in ingredients:
        kind = classify_ingredient(_ingredient_text(ing))
        if kind in out and ing["food"] not in out[kind]:
            out[kind].append(ing["food"])
    return out


def store(conn: sqlite3.Connection, recipe_id: str, ingredients: list[dict] | list[sqlite3.Row]) -> str:
    value = classify(ingredients)
    conn.execute("UPDATE recipes SET kosher_auto = ? WHERE id = ?", (value, recipe_id))
    return value


def ensure_classified(conn: sqlite3.Connection) -> int:
    """Classify recipes saved before tagging existed, or under older rules.

    Safe to run again at any time: it only fills NULL suggestions and never
    touches a user's override. Returns how many recipes it classified.
    """
    row = conn.execute("SELECT value FROM kitchen_meta WHERE key = ?", (_META_KEY,)).fetchone()
    if not row or row["value"] != RULES_VERSION:
        conn.execute("UPDATE recipes SET kosher_auto = NULL")
        conn.execute(
            "INSERT INTO kitchen_meta(key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_META_KEY, RULES_VERSION),
        )
    ids = [r["id"] for r in conn.execute("SELECT id FROM recipes WHERE kosher_auto IS NULL")]
    for recipe_id in ids:
        rows = conn.execute(
            "SELECT food, notes FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,)
        ).fetchall()
        store(conn, recipe_id, rows)
    conn.commit()
    return len(ids)


def backfill() -> int:
    """Classify every unclassified recipe now (the lazy path does the same)."""
    db.migrate()
    with db.connect() as conn:
        return ensure_classified(conn)


def payload(auto: str | None, override: str | None) -> dict:
    """The recipe's kosher block: the effective value and where it came from."""
    if override in USER_VALUES:
        return {"value": override, "source": "user", "suggested": auto or "unknown"}
    return {"value": auto or "unknown", "source": "suggested", "suggested": auto or "unknown"}
