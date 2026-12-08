"""On-demand translation of a saved recipe, kept beside the original.

Only words are translated: the name, the description, each ingredient's food,
notes and section, and each step's text and section. Quantities and units are
never sent to the model and never stored with the translation, so scaling,
unit conversion, shopping and nutrition keep working from the original.

A translation is stored per target language in ``recipe_translations``. It
records a hash of the original text it was made from; when the recipe is
edited afterwards the translation is reported as stale until it is redone.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict

from kitchen import souschef
from kitchen.db import connect
from kitchen.recipes import RecipeInvalid, RecipeNotFound
from kitchen.step_amounts import scale_step_text

# Target languages offered, with the name the model is told. Kept small on
# purpose: the interface speaks English and Hebrew.
LANGUAGES = {"en": "English", "he": "Hebrew"}
RTL = frozenset({"he", "ar", "fa", "yi"})


class IngredientWords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    food: str
    notes: str
    section: str


class StepWords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    section: str


class RecipeWords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str
    ingredients: list[IngredientWords]
    steps: list[StepWords]


_PROMPT = """You translate recipes into {language}.

Translate every string in the JSON you are given into {language}, as a cook would write it.
Keep the arrays in the same order and with exactly the same number of items. Translate each
item on its own; never merge, split, add or drop items. Keep empty strings empty. Keep any
numbers, times and temperatures that appear inside step text as they are. Do not add
quantities or units to ingredients. Keep brand names. If a string is already in {language},
return it unchanged.
"""


def _words(conn, recipe_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT name, description FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        raise RecipeNotFound(recipe_id)
    ingredients = [
        {"food": r["food"], "notes": r["notes"], "section": r["section"]}
        for r in conn.execute(
            "SELECT food, notes, section FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,)
        )
    ]
    steps = [
        {"text": r["text"], "section": r["section"]}
        for r in conn.execute(
            "SELECT text, section FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (recipe_id,)
        )
    ]
    return {"name": row["name"], "description": row["description"], "ingredients": ingredients, "steps": steps}


def _hash(words: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(words, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _check_lang(lang: str) -> str:
    if lang not in LANGUAGES:
        raise RecipeInvalid(f"lang must be one of {', '.join(LANGUAGES)}")
    return lang


def _clean(text: str, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _out(lang: str, words: dict[str, Any], source_hash: str, current_hash: str, updated_at: str) -> dict:
    return {
        "lang": lang,
        "dir": "rtl" if lang in RTL else "ltr",
        "stale": source_hash != current_hash,
        "updated_at": updated_at,
        **words,
    }


def translate(recipe_id: str, lang: str) -> dict:
    """Translate the recipe into ``lang`` now and store it, replacing an older one."""
    _check_lang(lang)
    with connect() as conn:
        original = _words(conn, recipe_id)
    answer = souschef._ask(_PROMPT.format(language=LANGUAGES[lang]), original, RecipeWords)
    assert isinstance(answer, RecipeWords)
    if len(answer.ingredients) != len(original["ingredients"]) or len(answer.steps) != len(original["steps"]):
        raise souschef.SousChefUnavailable("The translation did not keep the recipe's shape; try again")
    words = {
        "name": _clean(answer.name, 200) or original["name"],
        "description": _clean(answer.description, 4000),
        "ingredients": [
            {"food": _clean(i.food, 200) or o["food"], "notes": _clean(i.notes, 400), "section": _clean(i.section, 120)}
            for i, o in zip(answer.ingredients, original["ingredients"])
        ],
        "steps": [
            {"text": _clean(s.text, 4000) or o["text"], "section": _clean(s.section, 120)}
            for s, o in zip(answer.steps, original["steps"])
        ],
    }
    source_hash = _hash(original)
    with connect() as conn:
        # The recipe may have been edited or deleted while the model worked.
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            raise RecipeNotFound(recipe_id)
        conn.execute(
            "INSERT INTO recipe_translations(recipe_id, lang, payload, source_hash) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(recipe_id, lang) DO UPDATE SET payload = excluded.payload,"
            " source_hash = excluded.source_hash, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (recipe_id, lang, json.dumps(words, ensure_ascii=False), source_hash),
        )
        conn.commit()
    return get_translation(recipe_id, lang)


def get_translation(recipe_id: str, lang: str, servings: float | None = None) -> dict:
    """The stored translation. With ``servings`` the amounts written in its step text are
    scaled from the recipe's own serving count, as ``recipes.get_recipe`` does for the original."""
    _check_lang(lang)
    with connect() as conn:
        row = conn.execute(
            "SELECT payload, source_hash, updated_at FROM recipe_translations WHERE recipe_id = ? AND lang = ?",
            (recipe_id, lang),
        ).fetchone()
        if not row:
            raise RecipeNotFound(f"{recipe_id}/{lang}")
        current = _hash(_words(conn, recipe_id))
        base = conn.execute("SELECT servings FROM recipes WHERE id = ?", (recipe_id,)).fetchone()["servings"]
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,)
        )]
    words = json.loads(row["payload"])
    if servings and servings > 0 and base:
        factor = servings / base
        # Amounts come from the original rows; only the names are the translation's.
        named = [
            {**r, "food": w.get("food") or r["food"]}
            for r, w in zip(rows, words.get("ingredients", []))
        ] or rows
        words["steps"] = [
            {**step, "text": scale_step_text(step["text"], factor, named)} for step in words.get("steps", [])
        ]
    return _out(lang, words, row["source_hash"], current, row["updated_at"])


def list_translations(recipe_id: str) -> list[dict]:
    """The stored languages of a recipe, without their text."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT lang, source_hash, updated_at FROM recipe_translations WHERE recipe_id = ? ORDER BY lang",
            (recipe_id,),
        ).fetchall()
        if not rows:
            return []
        current = _hash(_words(conn, recipe_id))
    return [
        {"lang": r["lang"], "stale": r["source_hash"] != current, "updated_at": r["updated_at"]}
        for r in rows
    ]


def delete_translation(recipe_id: str, lang: str) -> None:
    _check_lang(lang)
    with connect() as conn:
        conn.execute("DELETE FROM recipe_translations WHERE recipe_id = ? AND lang = ?", (recipe_id, lang))
        conn.commit()
