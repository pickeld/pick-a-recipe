"""The recipe library: save, read, scale, search and edit recipes.

A recipe is stored as rows (ingredients, steps, tags, nutrition) so it can be
searched, scaled and planned, plus the Schema.org document it came from so an
export never loses a field we did not model.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import uuid
from datetime import date
from typing import Any, Iterable
from urllib.parse import urlsplit

from helpers import parse_iso_duration, setup_logger
from ingredient_facts import FACT_COLUMNS, check_fact, estimate_nutrition, fact_columns, facts_from_row
from kitchen import images
from kitchen.convert import convert_range, convert_recipe_text
from kitchen.db import connect
from kitchen.ingredients import parse_ingredient_line
from kitchen.quantities import Quantity, format_quantity, is_scalable, parse_quantity, scale
from kitchen.step_amounts import scale_step_text
from kitchen.timers import detect_timers
from recipe_schema import valid_servings
from units import canonicalize_unit

logger = setup_logger(__name__)

SORTS = ("newest", "name", "rating", "quickest", "recently_cooked", "least_recent", "random")
SOURCE_KINDS = ("video", "web", "import", "manual", "ai", "upload")


class RecipeNotFound(LookupError):
    pass


class RecipeInvalid(ValueError):
    pass


class RecipeConflict(ValueError):
    """The request is valid but the target's state refuses it (HTTP 409).

    ``code`` tells a client why, when it needs to react to the reason.
    """

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


# ===== Normalising incoming recipes =====

_SERVINGS = re.compile(r"(\d+(?:[.,]\d+)?)")
_HEBREW = re.compile(r"[\u0590-\u05FF]")
_LATIN = re.compile(r"[A-Za-z]")


def parse_servings(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) if 0 < value <= 500 else None
    if isinstance(value, list):
        for item in value:
            found = parse_servings(item)
            if found:
                return found
        return None
    match = _SERVINGS.search(str(value or ""))
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    return number if 0 < number <= 500 else None


def detect_language(*texts: str) -> str:
    sample = " ".join(t for t in texts if t)
    hebrew = len(_HEBREW.findall(sample))
    latin = len(_LATIN.findall(sample))
    if hebrew == 0 and latin == 0:
        return ""
    return "he" if hebrew >= latin else "en"


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "").casefold()
    text = re.sub(r"[^\w\u0590-\u05FF]+", "-", text).strip("-")
    return text[:80] or "recipe"


def _as_list(value: Any) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    return [value]


def _tag_names(schema: dict) -> list[str]:
    names: list[str] = []
    for key in ("keywords", "recipeCategory", "recipeCuisine"):
        for item in _as_list(schema.get(key)):
            if isinstance(item, dict):
                item = item.get("name") or ""
            # Entries of a list are atomic; only a legacy single string is comma separated.
            for part in ([str(item)] if isinstance(schema.get(key), list) else str(item).split(",")):
                part = " ".join(part.split()).strip()
                if part and len(part) <= 60:
                    names.append(part)
    for item in _as_list(schema.get("tags")):
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
    seen: dict[str, str] = {}
    for n in names:
        seen.setdefault(n.casefold(), n)
    return list(seen.values())[:30]


def _first_text(value: Any) -> str:
    for item in _as_list(value):
        if isinstance(item, dict):
            item = item.get("name") or ""
        if str(item).strip():
            return str(item).strip()
    return ""


def normalize_ingredient(
    item: Any, position: int, section: str = "", *, trusted_facts: bool = False,
) -> dict | None:
    if isinstance(item, str):
        parsed = parse_ingredient_line(item)
    elif isinstance(item, dict):
        parsed = {
            "food": " ".join(str(item.get("food") or "").split()),
            "quantity": " ".join(str(item.get("quantity") or "").split()),
            "unit": " ".join(str(item.get("unit") or "").split()),
            "notes": " ".join(str(item.get("notes") or "").split()),
            "raw": " ".join(str(item.get("raw") or "").split()),
            "optional": bool(item.get("optional")),
        }
        if not parsed["food"] and parsed["raw"]:
            reparsed = parse_ingredient_line(parsed["raw"])
            # A bare {raw, section} row (editor line under a heading) reads like a plain line.
            parsed.update({k: v for k, v in reparsed.items() if k != "optional" or "optional" not in item})
        section = str(item.get("section") or section or "")
    else:
        return None
    if not parsed["food"]:
        return None
    unit = canonicalize_unit(parsed["unit"]) if parsed["unit"] else ""
    quantity = parse_quantity(parsed["quantity"])
    if "scalable" in (item if isinstance(item, dict) else {}):
        scalable = bool(item["scalable"]) and quantity.known  # type: ignore[index]
    else:
        scalable = is_scalable(quantity, unit, parsed["notes"], parsed["food"])
    raw = parsed["raw"] or " ".join(
        p for p in (parsed["quantity"], unit, parsed["food"], parsed["notes"]) if p
    )
    # The facts are the server's (ingredient_facts.py): a client may send any
    # key, so only a caller that holds server-made rows asks to keep them, and
    # they are checked again.
    facts = check_fact(item.get("facts")) if trusted_facts and isinstance(item, dict) else None
    return {
        "position": position,
        "section": section[:120],
        "food": parsed["food"][:200],
        "quantity": parsed["quantity"][:40],
        "quantity_value": quantity.value,
        "quantity_max": quantity.max,
        "unit": unit[:40],
        "notes": parsed["notes"][:300],
        "raw": raw[:400],
        "optional": 1 if parsed.get("optional") else 0,
        "scalable": 1 if scalable else 0,
        "facts": facts,
    }


def _is_heading_line(item: str, items: list[Any], start: int) -> bool:
    """A plain "For the sauce:" line heads the rows after it.

    It must have no quantity ("2 cups flour:" is an ingredient) and be followed by
    a real row, so a lone "Water:" or a trailing "Garnish:" stays an ingredient.
    """
    if not _looks_like_heading(item):
        return False
    for index in range(start, len(items)):
        nxt = items[index]
        text = nxt.get("raw") or nxt.get("food") if isinstance(nxt, dict) else nxt
        if " ".join(str(text or "").split()):
            return not (isinstance(nxt, str) and _looks_like_heading(nxt))
    return False


def _looks_like_heading(item: str) -> bool:
    line = " ".join(str(item or "").split())
    # A line that starts with a number is an amount even when the parser can't
    # read it ("2-3 cups flour:", "1-1/2 cups:").
    if not line.endswith(":") or len(line) < 2 or _NUMBER_START.match(line):
        return False
    return not parse_ingredient_line(line)["quantity"]


_NUMBER_START = re.compile(r"[\d\u00bc-\u00be\u2150-\u215e]")


def normalize_ingredients(schema: dict, *, trusted_facts: bool = False) -> list[dict]:
    structured = schema.get("recipeIngredients")
    source: Iterable[Any]
    if isinstance(structured, list) and structured:
        source = structured
    else:
        # Only the server's own structured rows carry facts; Schema.org's list never does.
        source = _as_list(schema.get("recipeIngredient"))
        trusted_facts = False
    out: list[dict] = []
    section = ""
    items = list(source)
    for index, item in enumerate(items):
        if isinstance(item, str) and _is_heading_line(item, items, index + 1):
            section = " ".join(item.split())[:-1].strip()[:120]
            continue
        norm = normalize_ingredient(item, len(out), section, trusted_facts=trusted_facts)
        if norm:
            out.append(norm)
    return out[:200]


def normalize_steps(schema: dict) -> list[dict]:
    from recipe_schema import is_step_section, valid_start_s

    steps: list[dict] = []

    def add(text: str, section: str = "", start: Any = None) -> None:
        text = " ".join(str(text or "").split())
        if text:
            steps.append({"position": len(steps), "section": section[:120], "text": text[:4000],
                          "start_s": valid_start_s(start)})

    instructions = schema.get("recipeInstructions")
    if isinstance(instructions, str):
        for line in re.split(r"\n+", instructions):
            add(re.sub(r"^\s*\d+[.)]\s*", "", line))
    for item in _as_list(instructions) if not isinstance(instructions, str) else []:
        if isinstance(item, str):
            add(item)
        elif isinstance(item, dict):
            # A HowToStep with HowToDirection/HowToTip children keeps its own text.
            if is_step_section(item):
                section = str(item.get("name") or "")
                for sub in _as_list(item.get("itemListElement")):
                    if isinstance(sub, dict):
                        add(sub.get("text"), section, sub.get("start_s"))
                    else:
                        add(sub, section)
            else:
                add(item.get("text") or item.get("name") or "", str(item.get("section") or ""),
                    item.get("start_s"))
    return steps[:200]


def _minutes(*durations: str) -> int | None:
    total = 0
    for d in durations:
        if d:
            try:
                total += int(parse_iso_duration(d) or 0)
            except Exception:
                continue
    return total or None


# ===== Nutrition =====

def _quantity_for_nutrition(ing: dict) -> str:
    value = ing.get("quantity_value")
    return repr(value) if value else ""


def compute_nutrition(ingredients: list[dict], servings: float | None) -> dict | None:
    rows = [
        {"food": i["food"], "quantity": _quantity_for_nutrition(i), "unit": i["unit"],
         "facts": i.get("facts") or facts_from_row(i)}
        for i in ingredients
    ]
    from nutrition import local_only

    try:
        # A grounded recipe costs its rows without facts from the local table only, as its preview did.
        with local_only(any(r["facts"] for r in rows)):
            return estimate_nutrition(rows, servings)
    except Exception as exc:
        logger.info("[Kitchen] nutrition estimate skipped: %s", exc)
        return None


def _schema_nutrition_numbers(schema: dict) -> dict | None:
    from helpers import parse_nutrition_value
    from nutrition import NUTRIENT_KEYS

    raw = schema.get("nutrition")
    if not isinstance(raw, dict):
        return None
    values = {}
    for key in NUTRIENT_KEYS:
        if raw.get(key):
            try:
                values[key] = float(parse_nutrition_value(str(raw[key])))
            except Exception:
                continue
    return values or None


def _write_nutrition(conn: sqlite3.Connection, recipe_id: str, ingredients: list[dict],
                     servings: float | None, schema: dict | None = None,
                     keep_manual: bool = True) -> None:
    """Estimate from the ingredients; failing that, the numbers the imported page gave.

    ``schema`` defaults to the stored one, so an edit keeps an imported nutrition block.
    """
    if keep_manual:
        row = conn.execute(
            "SELECT source FROM recipe_nutrition WHERE recipe_id = ?", (recipe_id,)
        ).fetchone()
        if row and row["source"] == "manual":
            return
    estimate = compute_nutrition(ingredients, servings)
    if estimate:
        conn.execute(
            "INSERT INTO recipe_nutrition(recipe_id, per_serving, total, matched, usable, servings,"
            " source, breakdown, coverage, looked_up, estimated, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'auto', ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"
            " ON CONFLICT(recipe_id) DO UPDATE SET per_serving = excluded.per_serving,"
            " total = excluded.total, matched = excluded.matched, usable = excluded.usable,"
            " servings = excluded.servings, source = 'auto', breakdown = excluded.breakdown,"
            " coverage = excluded.coverage, looked_up = excluded.looked_up,"
            " estimated = excluded.estimated, updated_at = excluded.updated_at",
            (
                # Unknown servings: no per-serving figures (the column cannot be NULL), the total stays.
                recipe_id, json.dumps(estimate["per_serving"] or {}), json.dumps(estimate["total"]),
                estimate["matched"], estimate["usable"], estimate["servings"],
                json.dumps(estimate["ingredients"]),
                estimate["coverage"], estimate["looked_up"], estimate["estimated"],
            ),
        )
        return
    if schema is None:
        stored = conn.execute("SELECT schema_json FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        schema = json.loads(stored["schema_json"] or "{}") if stored else {}
    fallback = _schema_nutrition_numbers(schema or {})
    if fallback:
        count = servings or 1
        conn.execute(
            "INSERT OR REPLACE INTO recipe_nutrition(recipe_id, per_serving, total, matched, usable,"
            " servings, source, breakdown) VALUES (?, ?, ?, 0, ?, ?, 'source', '[]')",
            (
                recipe_id, json.dumps(fallback),
                json.dumps({k: round(v * count, 1) for k, v in fallback.items()}),
                len(ingredients), servings,
            ),
        )
    else:
        conn.execute("DELETE FROM recipe_nutrition WHERE recipe_id = ?", (recipe_id,))


def set_manual_nutrition(recipe_id: str, per_serving: dict | None) -> None:
    """Pin nutrition to user-entered values, or clear the pin and recalculate."""
    from nutrition import NUTRIENT_KEYS

    with connect() as conn:
        row = conn.execute("SELECT servings FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not row:
            raise RecipeNotFound(recipe_id)
        if per_serving is None:
            ingredients = [dict(r) for r in conn.execute(
                "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,)
            )]
            _write_nutrition(conn, recipe_id, ingredients, row["servings"], keep_manual=False)
        else:
            values = {}
            for key in NUTRIENT_KEYS:
                if key in per_serving and per_serving[key] not in (None, ""):
                    try:
                        number = float(per_serving[key])
                    except (TypeError, ValueError):
                        raise RecipeInvalid(f"{key} must be a number")
                    if number < 0 or number > 20000:
                        raise RecipeInvalid(f"{key} is out of range")
                    values[key] = number
            count = row["servings"] or 1
            conn.execute(
                "INSERT OR REPLACE INTO recipe_nutrition(recipe_id, per_serving, total, matched,"
                " usable, servings, source, breakdown) VALUES (?, ?, ?, 0, 0, ?, 'manual', '[]')",
                (recipe_id, json.dumps(values),
                 json.dumps({k: round(v * count, 1) for k, v in values.items()}), row["servings"]),
            )
        _touch(conn, recipe_id)
        conn.commit()


# ===== Writing =====

def _unique_slug(conn: sqlite3.Connection, name: str, recipe_id: str | None = None) -> str:
    base = slugify(name)
    slug = base
    n = 2
    while True:
        row = conn.execute("SELECT id FROM recipes WHERE slug = ?", (slug,)).fetchone()
        if not row or row["id"] == recipe_id:
            return slug
        slug = f"{base}-{n}"
        n += 1


def _set_tags(conn: sqlite3.Connection, recipe_id: str, names: list[str]) -> None:
    conn.execute("DELETE FROM recipe_tags WHERE recipe_id = ?", (recipe_id,))
    for name in names:
        name = " ".join(str(name).split())[:60]
        if not name:
            continue
        conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (name,))
        tag = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
        conn.execute(
            "INSERT OR IGNORE INTO recipe_tags(recipe_id, tag_id) VALUES (?, ?)", (recipe_id, tag["id"])
        )
    conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM recipe_tags)")


def _write_ingredients(conn: sqlite3.Connection, recipe_id: str, ingredients: list[dict]) -> None:
    conn.execute("DELETE FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,))
    for i in ingredients:
        conn.execute(
            "INSERT INTO recipe_ingredients(recipe_id, position, section, food, quantity,"
            " quantity_value, quantity_max, unit, notes, raw, optional, scalable, "
            + ", ".join(FACT_COLUMNS) + ") VALUES (" + ", ".join("?" * (12 + len(FACT_COLUMNS))) + ")",
            (recipe_id, i["position"], i["section"], i["food"], i["quantity"], i["quantity_value"],
             i["quantity_max"], i["unit"], i["notes"], i["raw"], i["optional"], i["scalable"],
             *fact_columns(i.get("facts") or facts_from_row(i))),
        )


def _editor_line(item: Any) -> tuple[str, str] | None:
    """The (text, section) of a line as the browser editor sends it, else None.

    The editor sends plain strings, or ``{raw, section}`` once the recipe has
    sections. A structured row (with a ``food``) is not an editor line.
    """
    if isinstance(item, str):
        return " ".join(item.split()), ""
    if isinstance(item, dict) and not item.get("food") and item.get("raw"):
        return " ".join(str(item["raw"]).split()), str(item.get("section") or "")
    return None


def _match_unchanged_lines(items: list[Any], stored: list[dict]) -> list[dict | None]:
    """For each editor line, the stored row it still is, one to one.

    First the rows with the same text and section. Then a line whose heading
    alone changed: the one stored row left with its text, when exactly one
    line left has that text too; the row comes back under the line's section.
    """
    def text(row: dict) -> str:
        return " ".join(str(row["raw"] or "").split())

    lines = [_editor_line(item) for item in items]
    pool = list(stored)
    out: list[dict | None] = []
    for line in lines:
        found = next((r for r in pool if line and (text(r), r["section"] or "") == line), None)
        if found is not None:
            pool.remove(found)
        out.append(found)
    left = [line[0] for line, found in zip(lines, out) if line and found is None]
    for n, (line, found) in enumerate(zip(lines, out)):
        if not line or found is not None or left.count(line[0]) != 1:
            continue
        candidates = [r for r in pool if text(r) == line[0]]
        if len(candidates) == 1:
            pool.remove(candidates[0])
            out[n] = {**candidates[0], "section": line[1][:120]}
    return out


def _stored_row(row: dict, position: int) -> dict:
    """A stored ingredient row as a normalized one, structure and facts kept."""
    keys = ("section", "food", "quantity", "quantity_value", "quantity_max", "unit", "notes",
            "raw", "optional", "scalable")
    return {"position": position, **{k: row[k] for k in keys}, "facts": facts_from_row(row)}


def carry_facts(previous: list[tuple[dict, dict | None]], rows: list[dict]) -> None:
    """Give each of ``rows`` the facts of the ``(row, facts)`` of ``previous`` it still is.

    A row is unchanged when its food, quantity, unit and notes are; any other
    row gets no facts. One to one: first within the same section, rows
    without facts included, so a row never takes the facts of its removed
    twin under another heading; then across sections only when one row on
    each side has those fields (a line moved under another heading).
    """
    pool = list(previous)
    waiting = []
    for row in rows:
        n = next((i for i, (old, _) in enumerate(pool)
                  if _line_key(old) == _line_key(row) and _section(old) == _section(row)), None)
        if n is None:
            waiting.append(row)
        elif facts := pool.pop(n)[1]:
            row["facts"] = facts
    for row in waiting:
        key = _line_key(row)
        found = [i for i, (old, _) in enumerate(pool) if _line_key(old) == key]
        if len(found) == 1 and sum(_line_key(r) == key for r in waiting) == 1:
            if facts := pool.pop(found[0])[1]:
                row["facts"] = facts


def reattach_facts(previous: list, rows: list) -> list:
    """``rows`` from a client, without any ``facts`` it sent, plus the facts of ``previous``.

    ``previous`` is a server-held list of rows (a staged import). A row of
    ``rows`` gets the facts of the unchanged row there (``carry_facts``);
    every other row gets none.
    """
    clean = [{k: v for k, v in r.items() if k != "facts"} if isinstance(r, dict) else r for r in rows]
    carry_facts([(r, check_fact(r.get("facts"))) for r in previous if isinstance(r, dict)],
                [r for r in clean if isinstance(r, dict)])
    return clean


def _line_key(row: dict) -> tuple[str, ...]:
    return tuple(" ".join(str(row.get(k) or "").split()) for k in ("food", "quantity", "unit", "notes"))


def _section(row: dict) -> str:
    return " ".join(str(row.get("section") or "").split())


_HEBREW_PREFIXES = "והבלכמש"


def _hebrew_stems(word: str) -> set[str]:
    """A Hebrew word without its one-letter prefixes (ה, ו, ב, ל, כ, מ, ש) and plural ending.

    "הבצל" and "בצלים" both give "בצל". Words that are not Hebrew give nothing: the
    English match is a plain prefix match.
    """
    if not _HEBREW.search(word):
        return set()
    forms = {word}
    current = word
    for _ in range(2):
        if len(current) > 3 and current[0] in _HEBREW_PREFIXES:
            current = current[1:]
            forms.add(current)
    for form in list(forms):
        if len(form) > 4 and form.endswith(("ים", "ות")):
            forms.add(form[:-2])
    return {f for f in forms if len(f) >= 3}


def _food_words(food: str) -> list[str]:
    return [w for w in re.split(r"[\s,]+", food.casefold()) if len(w) >= 3]


def _link_ingredients(step_text: str, ingredients: list[dict]) -> list[int]:
    """Positions of ingredients whose food name appears in the step text.

    The whole name always counts. A single word of it counts too, unless another
    ingredient has the same word ("beef" in "beef broth" and "diced beef"):
    then that word alone says nothing about which one the step means.
    """
    folded = step_text.casefold()
    step_stems: set[str] = set()
    for word in re.split(r"[^\w\u0590-\u05FF]+", folded):
        step_stems |= _hebrew_stems(word)

    def found(candidate: str) -> bool:
        return bool(candidate) and (
            re.search(rf"(?<![\w\u0590-\u05FF]){re.escape(candidate)}", folded) is not None
            or bool(_hebrew_stems(candidate) & step_stems)
        )

    owners: dict[str, int] = {}
    for ing in ingredients:
        for word in set(_food_words(ing["food"])):
            owners[word] = owners.get(word, 0) + 1
    refs = []
    for ing in ingredients:
        food = ing["food"].casefold()
        words = _food_words(food)
        candidates = {w for w in (words[0], words[-1]) if owners.get(w, 0) == 1} if words else set()
        if found(food) or any(found(c) for c in candidates):
            refs.append(ing["position"])
    return refs


def _write_steps(conn: sqlite3.Connection, recipe_id: str, steps: list[dict],
                 ingredients: list[dict]) -> None:
    from recipe_schema import valid_start_s

    conn.execute("DELETE FROM recipe_steps WHERE recipe_id = ?", (recipe_id,))
    for s in steps:
        refs = s.get("ingredient_refs")
        if not isinstance(refs, list):
            refs = _link_ingredients(s["text"], ingredients)
        conn.execute(
            "INSERT INTO recipe_steps(recipe_id, position, section, text, timers, ingredient_refs, start_s)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (recipe_id, s["position"], s.get("section", ""), s["text"],
             json.dumps(detect_timers(s["text"]), ensure_ascii=False),
             json.dumps([int(r) for r in refs if isinstance(r, int)]),
             valid_start_s(s.get("start_s"))),
        )


def _refresh_fts(conn: sqlite3.Connection, recipe_id: str) -> None:
    conn.execute("DELETE FROM recipes_fts WHERE recipe_id = ?", (recipe_id,))
    row = conn.execute("SELECT name, description FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        return
    foods = " ".join(r["food"] for r in conn.execute(
        "SELECT food FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,)
    ))
    tags = " ".join(r["name"] for r in conn.execute(
        "SELECT t.name FROM tags t JOIN recipe_tags rt ON rt.tag_id = t.id WHERE rt.recipe_id = ?",
        (recipe_id,),
    ))
    conn.execute(
        "INSERT INTO recipes_fts(recipe_id, name, description, ingredients, tags) VALUES (?, ?, ?, ?, ?)",
        (recipe_id, row["name"], row["description"], foods, tags),
    )


def _touch(conn: sqlite3.Connection, recipe_id: str) -> None:
    conn.execute(
        "UPDATE recipes SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
        " revision = COALESCE(revision, 0) + 1 WHERE id = ?",
        (recipe_id,),
    )


def bump_revision(conn: sqlite3.Connection, recipe_id: str) -> None:
    """Move the recipe's revision on, for a write that leaves ``updated_at`` alone."""
    conn.execute("UPDATE recipes SET revision = COALESCE(revision, 0) + 1 WHERE id = ?", (recipe_id,))


def add_image(conn: sqlite3.Connection, recipe_id: str, filename: str, *, first: bool = False) -> str:
    image_id = uuid.uuid4().hex
    if first:
        conn.execute("UPDATE recipe_images SET position = position + 1 WHERE recipe_id = ?", (recipe_id,))
        position = 0
    else:
        row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM recipe_images WHERE recipe_id = ?",
            (recipe_id,),
        ).fetchone()
        position = row["p"]
    conn.execute(
        "INSERT INTO recipe_images(id, recipe_id, filename, position) VALUES (?, ?, ?, ?)",
        (image_id, recipe_id, filename, position),
    )
    bump_revision(conn, recipe_id)
    return image_id


def _http_url(value: Any, limit: int = 500) -> str:
    text = " ".join(str(value or "").split())[:limit]
    return text if re.match(r"^https?://[^\s/?#]+", text, re.IGNORECASE) else ""


def schema_creator(schema: dict) -> tuple[str | None, str | None, str | None]:
    """(name, url, upload_date) of a video's creator, from ``author`` and
    ``video.uploadDate`` as video_downloader.apply_creator writes them."""
    author = schema.get("author")
    if isinstance(author, list):
        author = author[0] if author else None
    name = url = None
    if isinstance(author, dict):
        name = " ".join(str(author.get("name") or "").split())[:100] or None
        url = _http_url(author.get("url")) or None
    elif isinstance(author, str):
        name = " ".join(author.split())[:100] or None
    video = schema.get("video")
    upload = video.get("uploadDate") if isinstance(video, dict) else None
    upload_date = str(upload)[:10] if isinstance(upload, str) and re.match(r"^\d{4}-\d{2}-\d{2}", upload) else None
    if not name:
        url = None
    return name, url, upload_date


def _upload_file_name(schema: dict) -> str | None:
    """The display file name pipeline.py records for an uploaded video."""
    upload = schema.get("uploadedVideo")
    name = upload.get("fileName") if isinstance(upload, dict) else None
    if not isinstance(name, str):
        return None
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    return " ".join(name.split())[:200] or None


def _plain_text(value: Any, limit: int) -> str:
    """One line of display text: line breaks become spaces; control and
    format characters (bidi overrides included) are removed."""
    text = "".join(" " if ch.isspace() else ch for ch in str(value or "")
                   if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(text.split())[:limit]


def _link_url(value: Any, limit: int = 2000) -> str | None:
    """``value`` when it is a whole http(s) URL with a host and no
    credentials, else None. Never shortened: a cut URL would point elsewhere."""
    if not isinstance(value, str) or not value or len(value) > limit:
        return None
    if any(ch.isspace() or unicodedata.category(ch)[0] == "C" for ch in value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password:
        return None
    return value


def schema_based_on(schema: dict) -> tuple[str | None, str | None]:
    """(url, name) of the creator's written recipe a video recipe was based
    on, from the ``linkedRecipe`` marker pipeline.py adds when it used one.
    (None, None) without the marker or when its URL is not http(s)."""
    linked = schema.get("linkedRecipe")
    if not isinstance(linked, dict):
        return None, None
    url = _link_url(linked.get("url"))
    if not url:
        return None, None
    return url, _plain_text(linked.get("name"), 200) or None


def based_on_payload(row: sqlite3.Row) -> dict | None:
    """The ``based_on`` object of the recipe API, or None."""
    url = row["based_on_url"] if "based_on_url" in row.keys() else None
    if not url:
        return None
    return {"url": url, "name": row["based_on_name"] or ""}


def creator_payload(row: sqlite3.Row) -> dict | None:
    """The ``creator`` object of the recipe API, or None."""
    keys = row.keys()
    name = row["creator_name"] if "creator_name" in keys else None
    if not name:
        return None
    return {"name": name, "url": row["creator_url"] or "", "upload_date": row["upload_date"] or ""}


def find_existing(source_url: str = "", name: str = "") -> str | None:
    """A recipe already in the library with this source URL (or exact name)."""
    with connect() as conn:
        if source_url:
            row = conn.execute(
                "SELECT id FROM recipes WHERE source_url = ? AND source_url != '' LIMIT 1", (source_url,)
            ).fetchone()
            if row:
                return row["id"]
        if name:
            row = conn.execute(
                "SELECT id FROM recipes WHERE name = ? COLLATE NOCASE LIMIT 1", (name.strip(),)
            ).fetchone()
            if row:
                return row["id"]
    return None


def save_from_schema(
    schema: dict,
    *,
    image_path: str | None = None,
    image_bytes: bytes | None = None,
    created_by: str | None = None,
    source_kind: str = "video",
    history_id: int | None = None,
    replace_recipe_id: str | None = None,
    trusted_facts: bool = False,
) -> str:
    """Store a Schema.org recipe in the library and return its id.

    ``trusted_facts`` keeps the ``facts`` of its ingredient rows (re-checked).
    Only a caller whose rows the server made itself (a pipeline extraction, a
    staged import) sets it; a schema from the browser never does.

    When ``replace_recipe_id`` is given, that recipe's content is replaced
    (keeping its id, favorites, plan entries and cook history).
    """
    if not isinstance(schema, dict):
        raise RecipeInvalid("Recipe must be an object")
    name = " ".join(str(schema.get("name") or "").split())[:200]
    if not name:
        raise RecipeInvalid("Recipe needs a name")
    ingredients = normalize_ingredients(schema, trusted_facts=trusted_facts)
    steps = normalize_steps(schema)
    if not ingredients and not steps:
        raise RecipeInvalid("Recipe needs ingredients or steps")

    description = " ".join(str(schema.get("description") or "").split())[:4000]
    yield_value = schema.get("recipeYield")
    yield_text = _first_text(yield_value) if not isinstance(yield_value, (int, float)) else str(yield_value)
    given = schema.get("servings")
    if isinstance(given, bool) or (given == 0 and "servings" in schema):
        # The model's explicit unknown: never parse its display text.
        servings = None
    elif valid_servings(given):
        servings = float(given)
    else:
        # Imported documents (our own export, other apps) may carry any count.
        servings = parse_servings(given) or parse_servings(yield_value)
    prep, cook, total = (str(schema.get(k) or "") for k in ("prepTime", "cookTime", "totalTime"))
    total_minutes = _minutes(total) or _minutes(prep, cook)
    source_url = str(schema.get("url") or "")[:2000]
    if source_kind not in SOURCE_KINDS:
        source_kind = "import"
    language = str(schema.get("inLanguage") or "")[:10] or detect_language(
        name, description, " ".join(s["text"] for s in steps[:5])
    )
    stored_schema = {k: v for k, v in schema.items() if k not in ("image", "uploadedVideo", "linkedRecipe")}
    # The facts live in their own columns; the document stays what exports expect.
    if isinstance(stored_schema.get("recipeIngredients"), list):
        stored_schema["recipeIngredients"] = [
            {k: v for k, v in row.items() if k != "facts"} if isinstance(row, dict) else row
            for row in stored_schema["recipeIngredients"]
        ]
    file_name = _upload_file_name(schema) if source_kind == "upload" else None
    # Only a video carries a creator; web pages keep their current source
    # behavior (the page's own author stays in schema_json, as before).
    creator = schema_creator(schema) if source_kind == "video" else (None, None, None)
    # Only the video pipeline follows a linked written recipe.
    based_on = schema_based_on(schema) if source_kind in ("video", "upload") else (None, None)

    stored_image = None
    if image_bytes:
        try:
            stored_image = images.store_image_bytes(image_bytes)
        except images.ImageError as exc:
            logger.info("[Kitchen] image ignored for %r: %s", name, exc)
    elif image_path:
        stored_image = images.store_image_file(image_path)

    with connect() as conn:
        if replace_recipe_id:
            existing = conn.execute("SELECT id FROM recipes WHERE id = ?", (replace_recipe_id,)).fetchone()
            if not existing:
                raise RecipeNotFound(replace_recipe_id)
            recipe_id = replace_recipe_id
            conn.execute(
                "UPDATE recipes SET name = ?, slug = ?, description = ?, servings = ?, yield_text = ?,"
                " prep_time = ?, cook_time = ?, total_time = ?, total_minutes = ?, source_url = ?,"
                " language = ?, cuisine = ?, category = ?, schema_json = ?,"
                # A re-extraction that could not read the creator keeps the old one.
                " creator_name = COALESCE(?, creator_name),"
                " creator_url = CASE WHEN ? IS NULL THEN creator_url ELSE ? END,"
                " upload_date = COALESCE(?, upload_date),"
                # Likewise one that did not reach the linked written recipe.
                " based_on_url = COALESCE(?, based_on_url),"
                " based_on_name = CASE WHEN ? IS NULL THEN based_on_name ELSE ? END,"
                " revision = COALESCE(revision, 0) + 1,"
                " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                (name, _unique_slug(conn, name, recipe_id), description, servings, yield_text,
                 prep, cook, total, total_minutes, source_url, language,
                 _first_text(schema.get("recipeCuisine"))[:80], _first_text(schema.get("recipeCategory"))[:80],
                 json.dumps(stored_schema, ensure_ascii=False),
                 creator[0], creator[0], creator[1], creator[2],
                 based_on[0], based_on[0], based_on[1], recipe_id),
            )
        else:
            recipe_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO recipes(id, slug, name, description, servings, yield_text, prep_time,"
                " cook_time, total_time, total_minutes, source_url, source_kind, language, cuisine,"
                " category, history_id, schema_json, created_by, creator_name, creator_url, upload_date,"
                " source_file_name, based_on_url, based_on_name)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (recipe_id, _unique_slug(conn, name), name, description, servings, yield_text,
                 prep, cook, total, total_minutes, source_url, source_kind, language,
                 _first_text(schema.get("recipeCuisine"))[:80], _first_text(schema.get("recipeCategory"))[:80],
                 history_id, json.dumps(stored_schema, ensure_ascii=False), created_by, *creator, file_name,
                 *based_on),
            )
        _write_ingredients(conn, recipe_id, ingredients)
        _write_steps(conn, recipe_id, steps, ingredients)
        _set_tags(conn, recipe_id, _tag_names(schema))
        _write_nutrition(conn, recipe_id, ingredients, servings, schema)
        if stored_image:
            add_image(conn, recipe_id, stored_image, first=True)
        _refresh_fts(conn, recipe_id)
        conn.commit()
    logger.info("[Kitchen] saved %r (%d ingredients, %d steps)", name, len(ingredients), len(steps))
    return recipe_id


_EDITABLE = {
    "name": 200, "description": 4000, "yield_text": 200, "prep_time": 20, "cook_time": 20,
    "total_time": 20, "source_url": 2000, "cuisine": 80, "category": 80, "language": 10,
}


def update_recipe(recipe_id: str, patch: dict) -> None:
    """Apply an editor patch. Only the fields listed here can change."""
    if not isinstance(patch, dict):
        raise RecipeInvalid("Patch must be an object")
    with connect() as conn:
        row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not row:
            raise RecipeNotFound(recipe_id)
        sets: dict[str, Any] = {}
        for key, limit in _EDITABLE.items():
            if key in patch:
                sets[key] = " ".join(str(patch[key] or "").split())[:limit]
        if "name" in sets:
            if not sets["name"]:
                raise RecipeInvalid("Recipe needs a name")
            sets["slug"] = _unique_slug(conn, sets["name"], recipe_id)
        servings = row["servings"]
        if "servings" in patch:
            servings = parse_servings(patch["servings"])
            sets["servings"] = servings
            if "yield_text" not in sets and servings:
                sets["yield_text"] = f"{servings:g}"
        if any(k in sets for k in ("prep_time", "cook_time", "total_time")):
            prep = sets.get("prep_time", row["prep_time"])
            cook = sets.get("cook_time", row["cook_time"])
            total = sets.get("total_time", row["total_time"])
            sets["total_minutes"] = _minutes(total) or _minutes(prep, cook)
        if sets:
            assignments = ", ".join(f"{k} = ?" for k in sets)
            conn.execute(f"UPDATE recipes SET {assignments} WHERE id = ?", (*sets.values(), recipe_id))

        ingredients = None
        if "ingredients" in patch:
            if not isinstance(patch["ingredients"], list):
                raise RecipeInvalid("Ingredients must be a list")
            stored = [dict(r) for r in conn.execute(
                "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,)
            )]
            # The editor sends each line's text back. A line whose text and section are
            # unchanged is the stored row, whatever the parser would make of its words.
            same = _match_unchanged_lines(patch["ingredients"], stored)
            ingredients = []
            reused: set[int] = set()
            for item, same_row in zip(patch["ingredients"], same):
                if same_row:
                    reused.add(len(ingredients))
                    ingredients.append(_stored_row(same_row, len(ingredients)))
                else:
                    norm = normalize_ingredient(item, len(ingredients))
                    if norm:
                        ingredients.append(norm)
            used = {m["id"] for m in same if m}
            left = [r for r in stored if r["id"] not in used]
            carry_facts([(r, facts_from_row(r)) for r in left],
                        [i for n, i in enumerate(ingredients) if n not in reused])
            _write_ingredients(conn, recipe_id, ingredients)
        if ingredients is None:
            ingredients = [dict(r) for r in conn.execute(
                "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,)
            )]
        if "steps" in patch:
            if not isinstance(patch["steps"], list):
                raise RecipeInvalid("Steps must be a list")
            from recipe_schema import carry_step_times

            steps = []
            for item in patch["steps"]:
                text = item.get("text") if isinstance(item, dict) else item
                text = " ".join(str(text or "").split())
                if text:
                    steps.append({
                        "position": len(steps), "text": text[:4000],
                        "section": " ".join(str(item.get("section") or "").split())[:120]
                        if isinstance(item, dict) else "",
                        "start_s": item.get("start_s") if isinstance(item, dict) else None,
                    })
            # The editor sends text and section only: unchanged steps keep their video time.
            stored = [dict(r) for r in conn.execute(
                "SELECT text, start_s FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (recipe_id,),
            )]
            _write_steps(conn, recipe_id, carry_step_times(stored, steps), ingredients)
        elif "ingredients" in patch:
            steps = [dict(r) for r in conn.execute(
                "SELECT position, section, text, start_s FROM recipe_steps WHERE recipe_id = ? ORDER BY position",
                (recipe_id,),
            )]
            _write_steps(conn, recipe_id, steps, ingredients)
        if "tags" in patch:
            if not isinstance(patch["tags"], list):
                raise RecipeInvalid("Tags must be a list")
            _set_tags(conn, recipe_id, [str(t) for t in patch["tags"]][:30])
        if "ingredients" in patch or "servings" in patch:
            _write_nutrition(conn, recipe_id, ingredients, servings)
        _touch(conn, recipe_id)
        _refresh_fts(conn, recipe_id)
        conn.commit()


_SWAP_TEXT = ("food", "quantity", "unit", "notes", "section", "raw")
_SWAP_FLAGS = ("optional", "scalable")
SWAP_UNDO_TTL_S = 600
_SWAP_UNDO_MAX = 500

# Undo snapshots of swaps, by token. In memory: the server is one process, an undo only
# lives a few minutes, and a restart losing one is acceptable.
_swap_undo: dict[str, dict] = {}
_swap_undo_lock = threading.Lock()


def _reset_swap_undo() -> None:
    with _swap_undo_lock:
        _swap_undo.clear()


def _swap_undo_entry(token: str) -> dict | None:
    with _swap_undo_lock:
        now = time.monotonic()
        for key in [k for k, v in _swap_undo.items() if v["expires"] <= now]:
            del _swap_undo[key]
        return _swap_undo.get(token)


def _drop_swap_undo(token: str) -> None:
    with _swap_undo_lock:
        _swap_undo.pop(token, None)


def _expected_row(value: Any) -> dict:
    if not isinstance(value, dict):
        raise RecipeInvalid("expected must be an object")
    for key in _SWAP_TEXT:
        if not isinstance(value.get(key), str):
            raise RecipeInvalid(f"expected.{key} must be text")
    for key in _SWAP_FLAGS:
        if not isinstance(value.get(key), bool):
            raise RecipeInvalid(f"expected.{key} must be true or false")
    return {k: value[k] for k in (*_SWAP_TEXT, *_SWAP_FLAGS)}


def _replacement_row(value: Any) -> dict:
    if not isinstance(value, dict):
        raise RecipeInvalid("replacement must be an object")
    for key in ("food", "quantity", "unit", "notes", *(k for k in ("section",) if k in value)):
        if not isinstance(value.get(key), str):
            raise RecipeInvalid(f"replacement.{key} must be text")
    return value


def _revision(conn: sqlite3.Connection, recipe_id: str) -> int:
    return conn.execute("SELECT COALESCE(revision, 0) FROM recipes WHERE id = ?", (recipe_id,)).fetchone()[0]


def swap_ingredient(recipe_id: str, ingredient_id: int, expected: Any, replacement: Any, *,
                    username: str) -> dict:
    """Replace one ingredient row if it still reads ``expected``; else RecipeConflict.

    ``expected`` is every field the swap overwrites (food, quantity, unit, notes, section,
    raw, optional, scalable). One transaction: compare, update the row in place (its id and
    position stay), re-link steps for this ingredient only (other links, AI ones included,
    are kept), recompute nutrition as an edit does and refresh the search index. The row,
    every step's links and the nutrition row as they were are kept for ``undo_swap``.

    Returns ``{"id": recipe id, "token": undo token, "revision": the recipe's new revision}``.
    """
    if isinstance(ingredient_id, bool) or not isinstance(ingredient_id, int):
        raise RecipeInvalid("ingredient id must be a number")
    expected = _expected_row(expected)
    replacement = _replacement_row(replacement)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        recipe = conn.execute("SELECT id, servings FROM recipes WHERE id = ? OR slug = ?",
                              (recipe_id, recipe_id)).fetchone()
        if not recipe:
            raise RecipeNotFound(recipe_id)
        rid = recipe["id"]
        row = conn.execute("SELECT * FROM recipe_ingredients WHERE id = ? AND recipe_id = ?",
                           (ingredient_id, rid)).fetchone()
        if not row:
            raise RecipeConflict("That ingredient is no longer in the recipe", "ingredient_gone")
        if any(row[k] != expected[k] for k in _SWAP_TEXT) or any(bool(row[k]) != expected[k] for k in _SWAP_FLAGS):
            raise RecipeConflict("That ingredient changed since it was read", "ingredient_changed")
        norm = normalize_ingredient(
            {**replacement, "section": replacement.get("section", row["section"]), "optional": row["optional"]},
            row["position"],
        )
        if not norm:
            raise RecipeInvalid("Replacement needs a food")
        steps = [dict(r) for r in conn.execute(
            "SELECT id, position, text, ingredient_refs FROM recipe_steps WHERE recipe_id = ? ORDER BY position",
            (rid,),
        )]
        nutrition = conn.execute("SELECT * FROM recipe_nutrition WHERE recipe_id = ?", (rid,)).fetchone()
        snapshot = {"row": dict(row), "links": {s["id"]: s["ingredient_refs"] for s in steps},
                    "nutrition": dict(nutrition) if nutrition else None}
        conn.execute(
            "UPDATE recipe_ingredients SET section = ?, food = ?, quantity = ?, quantity_value = ?,"
            " quantity_max = ?, unit = ?, notes = ?, raw = ?, scalable = ? WHERE id = ?",
            (norm["section"], norm["food"], norm["quantity"], norm["quantity_value"], norm["quantity_max"],
             norm["unit"], norm["notes"], norm["raw"], norm["scalable"], ingredient_id),
        )
        ingredients = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (rid,)
        )]
        pos = row["position"]
        for step in steps:
            refs = [r for r in json.loads(step["ingredient_refs"] or "[]") if isinstance(r, int)]
            # A step with no saved links shows the ones its words name, new food included.
            if not refs:
                continue
            linked = pos in _link_ingredients(step["text"], ingredients)
            updated = sorted({*(r for r in refs if r != pos), *([pos] if linked else [])})
            if updated != refs:
                conn.execute("UPDATE recipe_steps SET ingredient_refs = ? WHERE id = ?",
                             (json.dumps(updated), step["id"]))
        _write_nutrition(conn, rid, ingredients, recipe["servings"])
        _touch(conn, rid)
        _refresh_fts(conn, rid)
        revision = _revision(conn, rid)
        conn.commit()
    token = secrets.token_urlsafe(18)
    with _swap_undo_lock:
        while len(_swap_undo) >= _SWAP_UNDO_MAX:
            del _swap_undo[next(iter(_swap_undo))]
        _swap_undo[token] = {**snapshot, "recipe_id": rid, "username": username, "revision": revision,
                             "expires": time.monotonic() + SWAP_UNDO_TTL_S}
    return {"id": rid, "token": token, "revision": revision}


def undo_swap(recipe_id: str, ingredient_id: int, token: str, *, username: str) -> dict:
    """Put back exactly what ``swap_ingredient`` replaced, if nothing changed since.

    RecipeConflict ``undo_expired`` for a token that is unknown, expired, used, or not this
    user's swap of this row; ``recipe_changed`` when any write moved the revision on since.
    Returns ``{"id": recipe id, "revision": the recipe's new revision}``.
    """
    entry = _swap_undo_entry(token)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        recipe = conn.execute("SELECT id FROM recipes WHERE id = ? OR slug = ?",
                              (recipe_id, recipe_id)).fetchone()
        if not recipe:
            raise RecipeNotFound(recipe_id)
        rid = recipe["id"]
        if not entry or (entry["recipe_id"], entry["row"]["id"], entry["username"]) != (rid, ingredient_id, username):
            raise RecipeConflict("This swap can no longer be undone", "undo_expired")
        if _revision(conn, rid) != entry["revision"]:
            _drop_swap_undo(token)
            raise RecipeConflict("The recipe changed since the swap", "recipe_changed")
        row = entry["row"]
        columns = [k for k in row if k != "id"]
        conn.execute(
            f"UPDATE recipe_ingredients SET {', '.join(f'{k} = ?' for k in columns)} WHERE id = ? AND recipe_id = ?",
            (*(row[k] for k in columns), row["id"], rid),
        )
        for step_id, refs in entry["links"].items():
            conn.execute("UPDATE recipe_steps SET ingredient_refs = ? WHERE id = ? AND recipe_id = ?",
                         (refs, step_id, rid))
        conn.execute("DELETE FROM recipe_nutrition WHERE recipe_id = ?", (rid,))
        if entry["nutrition"]:
            nutrition = entry["nutrition"]
            conn.execute(
                f"INSERT INTO recipe_nutrition({', '.join(nutrition)}) VALUES ({', '.join('?' for _ in nutrition)})",
                tuple(nutrition.values()),
            )
        _touch(conn, rid)
        _refresh_fts(conn, rid)
        revision = _revision(conn, rid)
        conn.commit()
    _drop_swap_undo(token)
    return {"id": rid, "revision": revision}


def delete_recipe(recipe_id: str) -> None:
    with connect() as conn:
        files = [r["filename"] for r in conn.execute(
            "SELECT filename FROM recipe_images WHERE recipe_id = ?", (recipe_id,)
        )]
        cur = conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
        if cur.rowcount == 0:
            raise RecipeNotFound(recipe_id)
        conn.execute("DELETE FROM recipes_fts WHERE recipe_id = ?", (recipe_id,))
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM recipe_tags)")
        conn.commit()
    for f in files:
        images.delete_image(f)


def remove_image(recipe_id: str, image_id: str) -> None:
    with connect() as conn:
        row = conn.execute(
            "SELECT filename FROM recipe_images WHERE id = ? AND recipe_id = ?", (image_id, recipe_id)
        ).fetchone()
        if not row:
            raise RecipeNotFound(image_id)
        conn.execute("DELETE FROM recipe_images WHERE id = ?", (image_id,))
        _touch(conn, recipe_id)
        conn.commit()
    images.delete_image(row["filename"])


def set_cover_image(recipe_id: str, image_id: str) -> None:
    with connect() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM recipe_images WHERE recipe_id = ? ORDER BY position", (recipe_id,)
        )]
        if image_id not in ids:
            raise RecipeNotFound(image_id)
        ordered = [image_id] + [i for i in ids if i != image_id]
        for pos, iid in enumerate(ordered):
            conn.execute("UPDATE recipe_images SET position = ? WHERE id = ?", (pos, iid))
        bump_revision(conn, recipe_id)
        conn.commit()


# ===== Reading =====

def image_url(image_id: str | None) -> str | None:
    return f"/api/kitchen/images/{image_id}" if image_id else None


def _scaled_ingredient(row: sqlite3.Row | dict, factor: float, units: str) -> dict:
    quantity = Quantity(row["quantity_value"], row["quantity_max"])
    unit = row["unit"]
    scaled = bool(row["scalable"]) and quantity.known and abs(factor - 1) > 1e-9
    if scaled:
        quantity = scale(quantity, factor)
    amount, amount_max, display_unit = quantity.value, quantity.max, unit
    converted = False
    if quantity.known and units in ("metric", "us"):
        amount, amount_max, display_unit = convert_range(quantity.value, quantity.max, unit, units)  # type: ignore[arg-type]
        converted = display_unit != unit or amount != quantity.value
    if quantity.known and (scaled or converted):
        display = format_quantity(Quantity(amount, amount_max), display_unit)
    else:
        display = row["quantity"]
    return {
        "id": row["id"],
        "position": row["position"],
        "section": row["section"],
        "food": row["food"],
        "quantity": row["quantity"],
        "unit": unit,
        "notes": row["notes"],
        "raw": row["raw"],
        "optional": bool(row["optional"]),
        "scalable": bool(row["scalable"]),
        "amount": amount,
        "amount_max": amount_max,
        "display_quantity": display,
        "display_unit": display_unit,
    }


# Nutrition typed per serving (by hand, or by the source document): its total
# follows the serving count. Computed ('auto') nutrition is a sum of the
# ingredients: its stored total is the fact, and a per-serving figure needs
# known servings. A row saved before 4a1 for a recipe without servings counted
# the whole recipe as one serving; this condition hides those figures.
PER_SERVING_SOURCES = ("manual", "source")
PER_SERVING_KNOWN_SQL = "(n.source <> 'auto' OR r.servings > 0)"


# Display thresholds, mirrored in ui/frontend/src/lib/nutrition-display.ts: below
# MIN_SHARE the figures are not shown, exported or sent on at all; from MIN_SHARE
# up to FULL_SHARE they carry an "Incomplete estimate" label where the UI has one.
NUTRITION_MIN_SHARE = 0.4
NUTRITION_FULL_SHARE = 0.8


def nutrition_share(source: str | None, coverage: float | None, matched: int | None,
                    usable: int | None) -> float | None:
    """Share of a computed estimate that was counted, for the display thresholds.

    The weighed-gram coverage when stored, else matched/usable lines. None for
    figures entered by hand or taken from the source (always shown) and for an
    estimate with nothing to count.
    """
    if source != "auto":
        return None
    if coverage is not None:
        return float(coverage)
    return (matched or 0) / usable if usable else 0.0


def _nutrition_payload(row: sqlite3.Row | None, base: float | None, target: float | None) -> dict | None:
    if not row:
        return None
    pinned = row["source"] in PER_SERVING_SOURCES
    known = bool(base and base > 0)
    # {} when the servings are unknown: only the total means something then.
    per_serving = json.loads(row["per_serving"] or "{}") if pinned or known else {}
    if pinned:
        total = {k: round(v * target, 1) for k, v in per_serving.items()} if target else {}
    else:
        # The stored total is the sum; only a view at another serving count scales it.
        total = json.loads(row["total"] or "{}")
        if known and target and target != base:
            total = {k: round(v * target / base, 1) for k, v in total.items()}
    return {
        "per_serving": per_serving,
        "total": total,
        "matched": row["matched"],
        "usable": row["usable"],
        "source": row["source"],
        "breakdown": json.loads(row["breakdown"] or "[]"),
        # Share of the weighed grams with nutrition, and how the lines were costed;
        # None for nutrition saved before grounding or entered by hand.
        "servings": base if known else None,
        "coverage": row["coverage"],
        "looked_up": row["looked_up"],
        "estimated": row["estimated"],
    }


def user_meta(conn: sqlite3.Connection, username: str | None, recipe_id: str) -> dict:
    meta = {"favorite": False, "rating": None, "note": "", "cook_count": 0, "last_cooked": None}
    if not username:
        return meta
    row = conn.execute(
        "SELECT favorite, rating, note FROM user_recipe_meta WHERE username = ? AND recipe_id = ?",
        (username, recipe_id),
    ).fetchone()
    if row:
        meta.update(favorite=bool(row["favorite"]), rating=row["rating"], note=row["note"])
    log = conn.execute(
        "SELECT COUNT(*) AS n, MAX(cooked_on) AS last FROM cook_log WHERE username = ? AND recipe_id = ?",
        (username, recipe_id),
    ).fetchone()
    meta.update(cook_count=log["n"], last_cooked=log["last"])
    return meta


def get_recipe(recipe_id: str, *, username: str | None = None, servings: float | None = None,
               units: str = "original") -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM recipes WHERE id = ? OR slug = ?", (recipe_id, recipe_id)
        ).fetchone()
        if not row:
            raise RecipeNotFound(recipe_id)
        rid = row["id"]
        base = row["servings"]
        target = servings if servings and servings > 0 else base
        factor = (target / base) if (base and target) else 1.0
        raw_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (rid,)
        )]
        ingredients = [_scaled_ingredient(r, factor, units) for r in raw_rows]
        steps = [
            {
                "position": r["position"], "section": r["section"],
                # Amounts written in the words follow the serving count like the ingredient list.
                "text": scale_step_text(r["text"], factor, raw_rows),
                "timers": json.loads(r["timers"] or "[]"),
                # A step nobody linked still shows the ingredients its words name.
                "ingredient_refs": json.loads(r["ingredient_refs"] or "[]") or _link_ingredients(r["text"], raw_rows),
                # Second of the source video where the step starts; None when unknown.
                "start_s": r["start_s"],
            }
            for r in conn.execute(
                "SELECT * FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (rid,)
            )
        ]
        tags = [r["name"] for r in conn.execute(
            "SELECT t.name FROM tags t JOIN recipe_tags rt ON rt.tag_id = t.id"
            " WHERE rt.recipe_id = ? ORDER BY t.name COLLATE NOCASE", (rid,)
        )]
        imgs = [
            {"id": r["id"], "url": image_url(r["id"])}
            for r in conn.execute(
                "SELECT id FROM recipe_images WHERE recipe_id = ? ORDER BY position", (rid,)
            )
        ]
        nutrition = _nutrition_payload(
            conn.execute("SELECT * FROM recipe_nutrition WHERE recipe_id = ?", (rid,)).fetchone(), base, target
        )
        collections = [
            {"id": r["id"], "name": r["name"]}
            for r in conn.execute(
                "SELECT c.id, c.name FROM collections c JOIN collection_recipes cr"
                " ON cr.collection_id = c.id WHERE cr.recipe_id = ? ORDER BY c.name", (rid,)
            )
        ]
        meta = user_meta(conn, username, rid)
    return convert_recipe_text({
        "id": rid,
        "slug": row["slug"],
        "name": row["name"],
        "description": row["description"],
        "servings": target,
        "base_servings": base,
        "yield_text": row["yield_text"],
        "prep_time": row["prep_time"],
        "cook_time": row["cook_time"],
        "total_time": row["total_time"],
        "total_minutes": row["total_minutes"],
        "source_url": row["source_url"],
        "source_kind": row["source_kind"],
        "source_file_name": row["source_file_name"],
        "creator": creator_payload(row),
        # The written recipe a video recipe was based on (schema.org isBasedOn).
        "based_on": based_on_payload(row),
        "language": row["language"],
        "cuisine": row["cuisine"],
        "category": row["category"],
        "tags": tags,
        "images": imgs,
        "image_url": imgs[0]["url"] if imgs else None,
        "ingredients": ingredients,
        "steps": steps,
        "nutrition": nutrition,
        "collections": collections,
        "user": meta,
        "units": units,
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }, units)


def _fts_query(text: str) -> str:
    terms = [t for t in re.split(r"[^\w\u0590-\u05FF]+", text or "") if t]
    return " ".join(f'"{t}"*' for t in terms[:10])


_ORDER = {
    "newest": "r.created_at DESC",
    "name": "r.name COLLATE NOCASE ASC",
    "rating": "COALESCE(m.rating, 0) DESC, r.name COLLATE NOCASE",
    "quickest": "r.total_minutes IS NULL, r.total_minutes ASC",
    "recently_cooked": "cl.last_cooked IS NULL, cl.last_cooked DESC",
    "least_recent": "cl.last_cooked IS NOT NULL, cl.last_cooked ASC",
    "random": "RANDOM()",
}

# Joined into every library query: the reader's favourite and rating (m) and
# cook history (cl). Its two parameters are the username, twice.
_META_JOIN = (
    " LEFT JOIN user_recipe_meta m ON m.recipe_id = r.id AND m.username = ?"
    " LEFT JOIN (SELECT recipe_id, MAX(cooked_on) AS last_cooked, COUNT(*) AS cook_count"
    " FROM cook_log WHERE username = ? GROUP BY recipe_id) cl ON cl.recipe_id = r.id"
)


def _filter_clauses(
    *,
    q: str = "",
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    exclude_ingredients: list[str] | None = None,
    include_ingredients: list[str] | None = None,
    max_minutes: int | None = None,
    favorites_only: bool = False,
    min_rating: int | None = None,
    creator: str | None = None,
    source_kind: str | None = None,
) -> tuple[list[str], list[Any]]:
    """WHERE conditions over ``recipes r`` joined with ``_META_JOIN``."""
    where: list[str] = []
    params: list[Any] = []
    fts = _fts_query(q)
    if fts:
        where.append("r.id IN (SELECT recipe_id FROM recipes_fts WHERE recipes_fts MATCH ?)")
        params.append(fts)
    for tag in tags or []:
        where.append(
            "r.id IN (SELECT rt.recipe_id FROM recipe_tags rt JOIN tags t ON t.id = rt.tag_id"
            " WHERE t.name = ? COLLATE NOCASE)"
        )
        params.append(tag)
    for tag in exclude_tags or []:
        where.append(
            "r.id NOT IN (SELECT rt.recipe_id FROM recipe_tags rt JOIN tags t ON t.id = rt.tag_id"
            " WHERE t.name = ? COLLATE NOCASE)"
        )
        params.append(tag)
    for food in exclude_ingredients or []:
        where.append("r.id NOT IN (SELECT recipe_id FROM recipe_ingredients WHERE food LIKE ? ESCAPE '\\')")
        params.append(f"%{_like_escape(food)}%")
    for food in include_ingredients or []:
        where.append("r.id IN (SELECT recipe_id FROM recipe_ingredients WHERE food LIKE ? ESCAPE '\\')")
        params.append(f"%{_like_escape(food)}%")
    if max_minutes:
        where.append("r.total_minutes IS NOT NULL AND r.total_minutes <= ?")
        params.append(int(max_minutes))
    if favorites_only:
        where.append("m.favorite = 1")
    if min_rating:
        where.append("m.rating >= ?")
        params.append(int(min_rating))
    if creator:
        where.append("r.creator_name = ? COLLATE NOCASE")
        params.append(creator)
    if source_kind:
        where.append("r.source_kind = ?")
        params.append(source_kind)
    return where, params


def _library_query(
    conn: sqlite3.Connection, *, username: str | None, filters: dict,
    collection_id: int | None, sort: str | None, extra_where: tuple[str, ...] = (),
) -> tuple[str, list[Any], str]:
    """(FROM ... WHERE sql, its parameters, ORDER BY sql) for a library read.

    A manual collection narrows to its members; a smart one adds its stored
    filter to ``filters`` (both apply) and lends its sort when none is given.
    """
    where, params = _filter_clauses(**filters)
    joins = ""
    join_params: list[Any] = []
    if collection_id:
        stored = _collection_filter(conn, int(collection_id))
        if stored is None:
            joins = " JOIN collection_recipes cr ON cr.recipe_id = r.id AND cr.collection_id = ?"
            join_params.append(int(collection_id))
        else:
            from kitchen import smart
            more_where, more_params = _filter_clauses(**smart.list_kwargs(stored))
            where += more_where
            params += more_params
            sort = sort or stored["sort"]
    where += list(extra_where)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    base_sql = f"FROM recipes r{_META_JOIN}{joins}{where_sql}"
    all_params = [username or "", username or ""] + join_params + params
    return base_sql, all_params, _ORDER.get(sort or "newest", _ORDER["newest"])


def list_recipes(
    *,
    username: str | None = None,
    q: str = "",
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    exclude_ingredients: list[str] | None = None,
    include_ingredients: list[str] | None = None,
    max_minutes: int | None = None,
    favorites_only: bool = False,
    collection_id: int | None = None,
    min_rating: int | None = None,
    creator: str | None = None,
    source_kind: str | None = None,
    sort: str | None = None,
    limit: int = 60,
    offset: int = 0,
) -> dict:
    filters = {
        "q": q, "tags": tags, "exclude_tags": exclude_tags,
        "exclude_ingredients": exclude_ingredients, "include_ingredients": include_ingredients,
        "max_minutes": max_minutes, "favorites_only": favorites_only,
        "min_rating": min_rating, "creator": creator, "source_kind": source_kind,
    }
    with connect() as conn:
        base_sql, all_params, order = _library_query(
            conn, username=username, filters=filters, collection_id=collection_id, sort=sort,
        )
        total = conn.execute(f"SELECT COUNT(*) {base_sql}", all_params).fetchone()[0]
        rows = conn.execute(
            "SELECT r.id, r.slug, r.name, r.description, r.servings, r.total_minutes, r.created_at,"
            " r.source_kind, r.language,"
            " m.favorite, m.rating, cl.last_cooked, cl.cook_count,"
            " (SELECT id FROM recipe_images i WHERE i.recipe_id = r.id ORDER BY position LIMIT 1) AS image_id,"
            " (SELECT per_serving FROM recipe_nutrition n WHERE n.recipe_id = r.id"
            f" AND {PER_SERVING_KNOWN_SQL}) AS per_serving,"
            " (SELECT json_array(n.source, n.coverage, n.matched, n.usable) FROM recipe_nutrition n"
            " WHERE n.recipe_id = r.id) AS n_meta"
            f" {base_sql} ORDER BY {order} LIMIT ? OFFSET ?",
            all_params + [max(1, min(int(limit), 200)), max(0, int(offset))],
        ).fetchall()
        ids = [r["id"] for r in rows]
        tag_map: dict[str, list[str]] = {i: [] for i in ids}
        if ids:
            marks = ",".join("?" * len(ids))
            for t in conn.execute(
                f"SELECT rt.recipe_id, t.name FROM recipe_tags rt JOIN tags t ON t.id = rt.tag_id"
                f" WHERE rt.recipe_id IN ({marks}) ORDER BY t.name COLLATE NOCASE", ids
            ):
                tag_map[t["recipe_id"]].append(t["name"])
    items = []
    for r in rows:
        per_serving = json.loads(r["per_serving"]) if r["per_serving"] else {}
        share = nutrition_share(*json.loads(r["n_meta"])) if r["n_meta"] else None
        items.append({
            "id": r["id"],
            "slug": r["slug"],
            "name": r["name"],
            "description": r["description"][:240],
            "servings": r["servings"],
            "total_minutes": r["total_minutes"],
            "image_url": image_url(r["image_id"]),
            "tags": tag_map.get(r["id"], []),
            "favorite": bool(r["favorite"]),
            "rating": r["rating"],
            "last_cooked": r["last_cooked"],
            "cook_count": r["cook_count"] or 0,
            "calories": per_serving.get("calories"),
            # Share of the estimate that was counted; None when entered by hand or absent.
            "nutrition_coverage": share,
            "source_kind": r["source_kind"],
            "language": r["language"],
            "created_at": r["created_at"],
        })
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def _like_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").strip()


def list_tags(limit: int | None = None) -> list[dict]:
    with connect() as conn:
        if limit is not None and limit <= 0:
            return []
        return [
            {"name": r["name"], "count": r["n"]}
            for r in conn.execute(
                "SELECT t.name, COUNT(rt.recipe_id) AS n FROM tags t JOIN recipe_tags rt"
                " ON rt.tag_id = t.id GROUP BY t.id ORDER BY n DESC, t.name COLLATE NOCASE LIMIT ?",
                (limit if limit is not None else -1,),
            )
        ]


def list_creators() -> list[dict]:
    """Video creators in the library, for the creator filter."""
    with connect() as conn:
        return [
            {"name": r["name"], "count": r["n"]}
            for r in conn.execute(
                "SELECT MIN(creator_name) AS name, COUNT(*) AS n FROM recipes"
                " WHERE creator_name IS NOT NULL AND creator_name != ''"
                " GROUP BY creator_name COLLATE NOCASE ORDER BY n DESC, name COLLATE NOCASE LIMIT 200"
            )
        ]


# ===== Per-user data =====

def set_user_meta(username: str, recipe_id: str, *, favorite: bool | None = None,
                  rating: int | None | str = "unset", note: str | None = None) -> dict:
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            raise RecipeNotFound(recipe_id)
        conn.execute(
            "INSERT OR IGNORE INTO user_recipe_meta(username, recipe_id) VALUES (?, ?)",
            (username, recipe_id),
        )
        if favorite is not None:
            conn.execute(
                "UPDATE user_recipe_meta SET favorite = ? WHERE username = ? AND recipe_id = ?",
                (1 if favorite else 0, username, recipe_id),
            )
        if rating != "unset":
            if rating is not None:
                rating = int(rating)  # type: ignore[arg-type]
                if not 1 <= rating <= 5:
                    raise RecipeInvalid("Rating must be between 1 and 5")
            conn.execute(
                "UPDATE user_recipe_meta SET rating = ? WHERE username = ? AND recipe_id = ?",
                (rating, username, recipe_id),
            )
        if note is not None:
            conn.execute(
                "UPDATE user_recipe_meta SET note = ? WHERE username = ? AND recipe_id = ?",
                (str(note)[:4000], username, recipe_id),
            )
        conn.execute(
            "UPDATE user_recipe_meta SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
            " WHERE username = ? AND recipe_id = ?", (username, recipe_id),
        )
        conn.commit()
        return user_meta(conn, username, recipe_id)


def log_cook(username: str, recipe_id: str, *, cooked_on: str | None = None,
             servings: float | None = None, note: str = "") -> int:
    day = cooked_on or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise RecipeInvalid("cooked_on must be YYYY-MM-DD")
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            raise RecipeNotFound(recipe_id)
        cur = conn.execute(
            "INSERT INTO cook_log(username, recipe_id, cooked_on, servings, note) VALUES (?, ?, ?, ?, ?)",
            (username, recipe_id, day, servings, str(note or "")[:1000]),
        )
        conn.commit()
        return int(cur.lastrowid)


def cook_history(username: str, recipe_id: str | None = None, limit: int = 100) -> list[dict]:
    sql = (
        "SELECT c.id, c.recipe_id, r.name, c.cooked_on, c.servings, c.note FROM cook_log c"
        " JOIN recipes r ON r.id = c.recipe_id WHERE c.username = ?"
    )
    params: list[Any] = [username]
    if recipe_id:
        sql += " AND c.recipe_id = ?"
        params.append(recipe_id)
    sql += " ORDER BY c.cooked_on DESC, c.id DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def delete_cook_entry(username: str, entry_id: int) -> None:
    with connect() as conn:
        cur = conn.execute("DELETE FROM cook_log WHERE id = ? AND username = ?", (entry_id, username))
        if cur.rowcount == 0:
            raise RecipeNotFound(str(entry_id))
        conn.commit()


def cook_stats(username: str, year: int | None = None) -> dict:
    year = year or date.today().year
    prefix = f"{year:04d}-"
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM cook_log WHERE username = ? AND cooked_on LIKE ?", (username, prefix + "%")
        ).fetchone()[0]
        distinct = conn.execute(
            "SELECT COUNT(DISTINCT recipe_id) FROM cook_log WHERE username = ? AND cooked_on LIKE ?",
            (username, prefix + "%"),
        ).fetchone()[0]
        top = [dict(r) for r in conn.execute(
            "SELECT c.recipe_id, r.name, COUNT(*) AS times FROM cook_log c JOIN recipes r ON r.id = c.recipe_id"
            " WHERE c.username = ? AND c.cooked_on LIKE ? GROUP BY c.recipe_id ORDER BY times DESC LIMIT 10",
            (username, prefix + "%"),
        )]
        by_month = {m: 0 for m in range(1, 13)}
        for r in conn.execute(
            "SELECT CAST(substr(cooked_on, 6, 2) AS INTEGER) AS m, COUNT(*) AS n FROM cook_log"
            " WHERE username = ? AND cooked_on LIKE ? GROUP BY m", (username, prefix + "%"),
        ):
            by_month[r["m"]] = r["n"]
        library = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        new_this_year = conn.execute(
            "SELECT COUNT(*) FROM recipes WHERE created_at LIKE ?", (prefix + "%",)
        ).fetchone()[0]
    return {
        "year": year, "times_cooked": total, "distinct_recipes": distinct, "top": top,
        "by_month": [by_month[m] for m in range(1, 13)],
        "library_size": library, "added_this_year": new_this_year,
    }


# ===== Collections =====
#
# Collections are shared by the household, like the library: everyone signed
# in lists, renames and deletes them; created_by is only a record. A row with
# a filter is a smart collection (kitchen/smart.py): no members, its recipes
# are the library query for that filter, evaluated for the reader.

def _collection_filter(conn: sqlite3.Connection, collection_id: int) -> dict | None:
    from kitchen import smart
    row = conn.execute("SELECT filter FROM collections WHERE id = ?", (collection_id,)).fetchone()
    return smart.loads(row["filter"]) if row else None


def list_collections(username: str | None = None) -> list[dict]:
    from kitchen import smart
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT c.id, c.name, c.description, c.filter, COUNT(cr.recipe_id) AS count,"
            " (SELECT i.id FROM collection_recipes x JOIN recipe_images i ON i.recipe_id = x.recipe_id"
            "  WHERE x.collection_id = c.id ORDER BY x.position, i.position LIMIT 1) AS image_id"
            " FROM collections c LEFT JOIN collection_recipes cr ON cr.collection_id = c.id"
            " GROUP BY c.id ORDER BY c.name COLLATE NOCASE"
        )]
        for r in rows:
            stored = smart.loads(r.pop("filter"))
            r["smart"] = stored is not None
            r["filter"] = stored
            if stored is None:
                continue
            base_sql, params, order = _library_query(
                conn, username=username, filters={}, collection_id=r["id"], sort=None,
            )
            r["count"] = conn.execute(f"SELECT COUNT(*) {base_sql}", params).fetchone()[0]
            base_sql, params, order = _library_query(
                conn, username=username, filters={}, collection_id=r["id"], sort=None,
                extra_where=("EXISTS (SELECT 1 FROM recipe_images i WHERE i.recipe_id = r.id)",),
            )
            first = conn.execute(
                "SELECT (SELECT id FROM recipe_images i WHERE i.recipe_id = r.id ORDER BY position LIMIT 1)"
                f" {base_sql} ORDER BY {order} LIMIT 1", params,
            ).fetchone()
            r["image_id"] = first[0] if first else None
        return rows


def _collection_name(name: str | None) -> str:
    name = " ".join(str(name or "").split())[:120]
    if not name:
        raise RecipeInvalid("Collection needs a name")
    return name


def create_collection(name: str, description: str = "", created_by: str | None = None,
                      filter: Any = None) -> int:
    """A manual collection, or a smart one when ``filter`` is given (validated)."""
    from kitchen import smart
    name = _collection_name(name)
    stored = None if filter is None else smart.dumps(smart.validate_filter(filter))
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO collections(name, description, created_by, filter) VALUES (?, ?, ?, ?)",
            (name, str(description or "")[:1000], created_by, stored),
        )
        conn.commit()
        return int(cur.lastrowid)


_UNSET: Any = object()


def update_collection(collection_id: int, *, name: str | None = None, description: str | None = None,
                      filter: Any = _UNSET) -> None:
    """Rename or describe any collection; replace a smart collection's filter.

    A collection stays the kind it was made as: a manual one can't take a
    filter (its members would be left behind) and a smart one can't drop it.
    """
    from kitchen import smart
    with connect() as conn:
        row = conn.execute("SELECT filter FROM collections WHERE id = ?", (collection_id,)).fetchone()
        if not row:
            raise RecipeNotFound(str(collection_id))
        stored = None
        if filter is not _UNSET:
            if filter is None:
                raise RecipeInvalid("filter can't be removed from a smart collection")
            if row["filter"] is None:
                raise RecipeConflict("A manual collection can't take a filter")
            stored = smart.dumps(smart.validate_filter(filter))
        if name is not None:
            name = _collection_name(name)
        if name is not None:
            conn.execute("UPDATE collections SET name = ? WHERE id = ?", (name, collection_id))
        if description is not None:
            conn.execute("UPDATE collections SET description = ? WHERE id = ?", (str(description)[:1000], collection_id))
        if stored is not None:
            conn.execute("UPDATE collections SET filter = ? WHERE id = ?", (stored, collection_id))
        conn.commit()


def delete_collection(collection_id: int) -> None:
    with connect() as conn:
        cur = conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
        if cur.rowcount == 0:
            raise RecipeNotFound(str(collection_id))
        conn.commit()


def set_collection_membership(collection_id: int, recipe_id: str, member: bool) -> None:
    with connect() as conn:
        row = conn.execute("SELECT filter FROM collections WHERE id = ?", (collection_id,)).fetchone()
        if not row:
            raise RecipeNotFound(str(collection_id))
        if row["filter"] is not None:
            raise RecipeConflict("A smart collection's recipes come from its rules; edit the rules instead")
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            raise RecipeNotFound(recipe_id)
        if member:
            conn.execute(
                "INSERT OR IGNORE INTO collection_recipes(collection_id, recipe_id, position)"
                " VALUES (?, ?, (SELECT COALESCE(MAX(position), -1) + 1 FROM collection_recipes"
                " WHERE collection_id = ?))", (collection_id, recipe_id, collection_id),
            )
        else:
            conn.execute(
                "DELETE FROM collection_recipes WHERE collection_id = ? AND recipe_id = ?",
                (collection_id, recipe_id),
            )
        conn.commit()


# ===== Export =====

def _iso_or_empty(value: str) -> str:
    return value or ""


def _schema_steps(steps: list[dict]) -> list[dict]:
    """HowToSteps, with each run of sectioned steps wrapped in a Schema.org HowToSection."""
    out: list[dict] = []
    for step in steps:
        item = {"@type": "HowToStep", "text": step["text"]}
        section = step.get("section") or ""
        if not section:
            out.append(item)
        elif out and out[-1].get("@type") == "HowToSection" and out[-1]["name"] == section:
            out[-1]["itemListElement"].append(item)
        else:
            out.append({"@type": "HowToSection", "name": section, "itemListElement": [item]})
    return out


def recipe_to_schema(recipe_id: str, *, units: str = "original") -> dict:
    """Schema.org Recipe for export, merged over the document we stored, in ``units``."""
    data = get_recipe(recipe_id)
    with connect() as conn:
        row = conn.execute("SELECT schema_json FROM recipes WHERE id = ?", (data["id"],)).fetchone()
    try:
        schema = json.loads(row["schema_json"] or "{}")
    except (TypeError, ValueError):
        schema = {}
    schema.update({
        "@context": "https://schema.org",
        "@type": "Recipe",
        "name": data["name"],
        "description": data["description"],
        "recipeYield": data["yield_text"] or (f"{data['base_servings']:g}" if data["base_servings"] else ""),
        "prepTime": _iso_or_empty(data["prep_time"]),
        "cookTime": _iso_or_empty(data["cook_time"]),
        "totalTime": _iso_or_empty(data["total_time"]),
        "url": data["source_url"],
        "keywords": ", ".join(data["tags"]),
        "recipeIngredient": [i["raw"] for i in data["ingredients"]],
        "recipeIngredients": [
            {"food": i["food"], "quantity": i["quantity"], "unit": i["unit"], "notes": i["notes"],
             "raw": i["raw"], "optional": i["optional"], "section": i["section"]}
            for i in data["ingredients"]
        ],
        "recipeInstructions": _schema_steps(data["steps"]),
    })
    # The row is current: a count the user changed after the import wins over the stored document.
    base = data["base_servings"]
    if base and float(base).is_integer():
        schema["servings"] = int(base)
    else:
        schema.pop("servings", None)
    if data["language"]:
        schema["inLanguage"] = data["language"]
    if data["creator"]:
        author = {"@type": "Person", "name": data["creator"]["name"]}
        if data["creator"]["url"]:
            author["url"] = data["creator"]["url"]
        schema["author"] = author
        if data["creator"]["upload_date"]:
            video = schema.get("video") if isinstance(schema.get("video"), dict) else {"@type": "VideoObject"}
            schema["video"] = {**video, "uploadDate": data["creator"]["upload_date"]}
    # Without servings there is no per-serving figure: an empty object is not a set of zeros,
    # and the document's own (older) nutrition would be stale.
    schema.pop("nutrition", None)
    schema.pop("nutritionIncomplete", None)
    exported = data["nutrition"]
    if exported and exported["per_serving"]:
        share = nutrition_share(exported["source"], exported.get("coverage"), exported["matched"], exported["usable"])
        # Below the cutoff the estimate is not exported; hand-entered and source figures always are.
        if share is None or share >= NUTRITION_MIN_SHARE:
            from nutrition import schema_nutrition
            schema["nutrition"] = schema_nutrition(exported["per_serving"])
    for key in [k for k, v in schema.items() if v in ("", None, [])]:
        schema.pop(key)
    if units == "original":
        return schema
    from kitchen.export_units import schema_export_copy
    return schema_export_copy(schema, units)
