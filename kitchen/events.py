"""Event menus: a Shabbat or holiday meal planned as one menu.

An event has a name, a date and a guest count, and holds dishes: recipes,
each optionally placed in a course. Every dish is scaled to the guest count
with the library's own scaling (``recipes.get_recipe(servings=)``), and the
whole menu goes to one shopping list through ``shopping``'s merging, like the
meal planner does.

Events are household data, like the meal plan and collections: every
signed-in user sees and edits them, and ``created_by`` only records who made
one.

The kosher check is a warning, never a block. It reads each recipe's
effective category (the user's value, else the suggestion), says which it is,
and flags a menu that has meat and dairy dishes (or a dish already mixed).
"unknown" is reported as unknown and never counts as parve.
"""

from __future__ import annotations

import json
import math
from datetime import date
from typing import Any

from kitchen import kosher
from kitchen.db import connect
from kitchen.recipes import RecipeInvalid, RecipeNotFound, get_recipe

COURSES = ("starter", "fish", "soup", "main", "side", "salad", "dessert", "drinks", "other")
MIN_GUESTS, MAX_GUESTS = 1, 200
MAX_DISHES = 40
MAX_EVENTS_LISTED = 200
NAME_MAX = 120
NOTE_MAX = 1000

# Starting templates. Each gives a name, the course slots and, where the
# occasion asks for it, a note. ``expect`` names the kosher category the meal
# is traditionally kept in: a dish against it adds a soft hint, nothing more.
# Presets never pick recipes.
PRESETS: dict[str, dict[str, Any]] = {
    "shabbat_dinner": {
        "name": {"en": "Shabbat dinner", "he": "ארוחת ליל שבת"},
        "courses": ["starter", "fish", "soup", "main", "side", "dessert"],
        "note": None,
    },
    "shabbat_lunch": {
        "name": {"en": "Shabbat lunch", "he": "ארוחת צהרי שבת"},
        "courses": ["starter", "salad", "main", "side", "dessert"],
        "note": {
            "en": "Hot dishes must be cooked before Shabbat and kept warm (a hot plate or a slow cooker for the cholent).",
            "he": "מנות חמות מבשלים לפני שבת ושומרים חמות (פלטה או סיר בישול איטי לחמין).",
        },
    },
    "rosh_hashana": {
        "name": {"en": "Rosh Hashana dinner", "he": "ארוחת ראש השנה"},
        "courses": ["starter", "fish", "soup", "main", "side", "dessert"],
        "note": {
            "en": "Simanim for the starter: apple in honey, pomegranate, dates, leek, beetroot, pumpkin.",
            "he": "סימנים לפתיחה: תפוח בדבש, רימון, תמרים, כרתי, סלק, דלעת.",
        },
    },
    "yom_kippur_break_fast": {
        "name": {"en": "Yom Kippur break-fast", "he": "שבירת צום יום כיפור"},
        "courses": ["drinks", "starter", "main", "side", "dessert"],
        "note": {
            "en": "Start light: something to drink and a small bite before the main meal.",
            "he": "מתחילים בקלות: משהו לשתות ונשנוש קטן לפני הארוחה.",
        },
    },
    "sukkot": {
        "name": {"en": "Sukkot meal", "he": "ארוחת סוכות"},
        "courses": ["starter", "soup", "main", "side", "dessert"],
        "note": {
            "en": "Served in the sukkah: choose dishes that carry and keep well outside.",
            "he": "מגישים בסוכה: כדאי לבחור מנות שקל להעביר ושמחזיקות מעמד בחוץ.",
        },
    },
    "hanukkah": {
        "name": {"en": "Hanukkah party", "he": "מסיבת חנוכה"},
        "courses": ["starter", "main", "side", "dessert"],
        "note": {
            "en": "Fried foods are the custom: latkes and sufganiyot.",
            "he": "נהוג לאכול מאכלים מטוגנים: לביבות וסופגניות.",
        },
    },
    "purim_seudah": {
        "name": {"en": "Purim seudah", "he": "סעודת פורים"},
        "courses": ["starter", "main", "side", "dessert", "drinks"],
        "note": {
            "en": "Hamantaschen for dessert, and keep some back for mishloach manot.",
            "he": "אוזני המן לקינוח, ולשמור כמה למשלוחי מנות.",
        },
    },
    "pesach_seder": {
        "name": {"en": "Pesach seder", "he": "ליל הסדר"},
        "courses": ["starter", "fish", "soup", "main", "side", "dessert"],
        "note": {
            "en": "Check chametz: every dish and ingredient must be kosher for Pesach.",
            "he": "בדיקת חמץ: כל מנה וכל מרכיב צריכים להיות כשרים לפסח.",
        },
    },
    "shavuot": {
        "name": {"en": "Shavuot (dairy)", "he": "שבועות (חלבי)"},
        "courses": ["starter", "salad", "main", "side", "dessert"],
        "note": {
            "en": "Shavuot meals are traditionally dairy: cheesecake, blintzes, quiche.",
            "he": "בשבועות נוהגים לאכול מאכלי חלב: עוגת גבינה, בלינצ'ס, פשטידה.",
        },
        "expect": "dairy",
    },
}


def presets() -> list[dict]:
    return [
        {"key": key, "name": p["name"], "courses": list(p["courses"]), "note": p["note"],
         "expect": p.get("expect")}
        for key, p in PRESETS.items()
    ]


# ===== Validation =====

def _name(value: Any) -> str:
    name = " ".join(str(value or "").split())[:NAME_MAX]
    if not name:
        raise RecipeInvalid("An event needs a name")
    return name


def _date(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError):
        raise RecipeInvalid("date must be YYYY-MM-DD")


def _guests(value: Any) -> int:
    if isinstance(value, bool):
        raise RecipeInvalid("guests must be a whole number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RecipeInvalid("guests must be a whole number")
    # float() accepts "nan" and "inf", which int() cannot convert.
    if not math.isfinite(number) or number != int(number):
        raise RecipeInvalid("guests must be a whole number")
    if not MIN_GUESTS <= number <= MAX_GUESTS:
        raise RecipeInvalid(f"guests must be between {MIN_GUESTS} and {MAX_GUESTS}")
    return int(number)


def _course(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if value not in COURSES:
        raise RecipeInvalid(f"course must be one of {', '.join(COURSES)}")
    return str(value)


def _courses(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > len(COURSES):
        raise RecipeInvalid("courses must be a list of courses")
    out: list[str] = []
    for item in value:
        course = _course(item)
        if course is None:
            raise RecipeInvalid("courses must be a list of courses")
        if course not in out:
            out.append(course)
    return out


def _preset(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if value not in PRESETS:
        raise RecipeInvalid("Unknown preset")
    return str(value)


def _note(value: Any) -> str:
    return str(value or "")[:NOTE_MAX]


# ===== Events =====

def create_event(data: dict, created_by: str | None = None) -> int:
    preset = _preset(data.get("preset"))
    lang = "he" if data.get("lang") == "he" else "en"
    name = data.get("name")
    if not name and preset:
        name = PRESETS[preset]["name"][lang]
    if "courses" in data:
        courses = _courses(data["courses"])
    else:
        courses = list(PRESETS[preset]["courses"]) if preset else []
    values = (_name(name), _date(data.get("date")), _guests(data.get("guests")), preset,
              json.dumps(courses), _note(data.get("note")), created_by)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO events(name, event_date, guests, preset, courses, note, created_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)", values,
        )
        conn.commit()
        return int(cur.lastrowid)


def list_events() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT e.*, (SELECT COUNT(*) FROM event_dishes d WHERE d.event_id = e.id) AS dish_count"
            " FROM events e ORDER BY e.event_date DESC, e.id DESC LIMIT ?", (MAX_EVENTS_LISTED,),
        ).fetchall()
    return [{**_event_row(r), "dish_count": r["dish_count"]} for r in rows]


def _event_row(r) -> dict:
    return {
        "id": r["id"], "name": r["name"], "date": r["event_date"], "guests": r["guests"],
        "preset": r["preset"], "courses": json.loads(r["courses"] or "[]"), "note": r["note"],
        "created_by": r["created_by"], "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _load(conn, event_id: int):
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if not row:
        raise RecipeNotFound(str(event_id))
    return row


def update_event(event_id: int, patch: dict) -> None:
    sets: dict[str, Any] = {}
    if "name" in patch:
        sets["name"] = _name(patch["name"])
    if "date" in patch:
        sets["event_date"] = _date(patch["date"])
    if "guests" in patch:
        sets["guests"] = _guests(patch["guests"])
    if "courses" in patch:
        sets["courses"] = json.dumps(_courses(patch["courses"]))
    if "note" in patch:
        sets["note"] = _note(patch["note"])
    with connect() as conn:
        _load(conn, event_id)
        if not sets:
            return
        assignments = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(
            f"UPDATE events SET {assignments}, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (*sets.values(), event_id),
        )
        conn.commit()


def delete_event(event_id: int) -> None:
    with connect() as conn:
        cur = conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
        if cur.rowcount == 0:
            raise RecipeNotFound(str(event_id))
        conn.commit()


# ===== Dishes =====

def add_dish(event_id: int, recipe_id: Any, course: Any = None) -> int:
    course = _course(course)
    if not recipe_id or not isinstance(recipe_id, str):
        raise RecipeInvalid("A dish needs a recipe")
    with connect() as conn:
        _load(conn, event_id)
        recipe = conn.execute("SELECT id FROM recipes WHERE id = ? OR slug = ?", (recipe_id, recipe_id)).fetchone()
        if not recipe:
            raise RecipeNotFound(recipe_id)
        count = conn.execute("SELECT COUNT(*) FROM event_dishes WHERE event_id = ?", (event_id,)).fetchone()[0]
        if count >= MAX_DISHES:
            raise RecipeInvalid(f"An event holds at most {MAX_DISHES} dishes")
        position = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM event_dishes WHERE event_id = ?", (event_id,)
        ).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO event_dishes(event_id, recipe_id, course, position) VALUES (?, ?, ?, ?)",
            (event_id, recipe["id"], course, position),
        )
        _touch(conn, event_id)
        conn.commit()
        return int(cur.lastrowid)


def update_dish(event_id: int, dish_id: int, patch: dict) -> None:
    sets: dict[str, Any] = {}
    if "course" in patch:
        sets["course"] = _course(patch["course"])
    if "position" in patch:
        try:
            sets["position"] = max(0, int(patch["position"]))
        except (TypeError, ValueError):
            raise RecipeInvalid("position must be a number")
    with connect() as conn:
        if not conn.execute(
            "SELECT 1 FROM event_dishes WHERE id = ? AND event_id = ?", (dish_id, event_id)
        ).fetchone():
            raise RecipeNotFound(str(dish_id))
        if not sets:
            return
        assignments = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE event_dishes SET {assignments} WHERE id = ?", (*sets.values(), dish_id))
        _touch(conn, event_id)
        conn.commit()


def remove_dish(event_id: int, dish_id: int) -> None:
    with connect() as conn:
        cur = conn.execute("DELETE FROM event_dishes WHERE id = ? AND event_id = ?", (dish_id, event_id))
        if cur.rowcount == 0:
            raise RecipeNotFound(str(dish_id))
        _touch(conn, event_id)
        conn.commit()


def _touch(conn, event_id: int) -> None:
    conn.execute(
        "UPDATE events SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?", (event_id,)
    )


def _dish_rows(conn, event_id: int):
    return conn.execute(
        "SELECT id, recipe_id, course, position FROM event_dishes WHERE event_id = ? ORDER BY position, id",
        (event_id,),
    ).fetchall()


# ===== Kosher check =====

def kosher_check(dishes: list[dict], expect: str | None = None) -> dict:
    """Group dishes by their effective kosher category and flag meat with dairy.

    ``dishes`` carry ``id`` and ``kosher`` (a ``kosher.payload`` block). A
    conflict needs a meat and a dairy dish, or a dish that is already mixed;
    unknown dishes are listed so the UI can say they were not checked.
    """
    groups: dict[str, list[int]] = {v: [] for v in kosher.VALUES}
    for dish in dishes:
        value = dish["kosher"]["value"]
        groups[value if value in groups else "unknown"].append(dish["id"])
    conflict = bool(groups["mixed"]) or (bool(groups["meat"]) and bool(groups["dairy"]))
    against: list[int] = []
    if expect == "dairy":
        against = groups["meat"] + groups["mixed"]
    return {
        "conflict": conflict,
        "suggested": any(d["kosher"]["source"] == "suggested" for d in dishes),
        "expect": expect,
        "against_expect": against,
        **groups,
    }


# ===== Detail =====

def _dish_payload(row, guests: int) -> dict:
    recipe = get_recipe(row["recipe_id"], servings=guests)
    return {
        "id": row["id"],
        "recipe_id": recipe["id"],
        "course": row["course"],
        "position": row["position"],
        "name": recipe["name"],
        "image_url": recipe["image_url"],
        "base_servings": recipe["base_servings"],
        "servings": recipe["servings"],
        # Without a base serving count the recipe can't be scaled; it is shown as written.
        "scaled": bool(recipe["base_servings"]),
        "kosher": {k: recipe["kosher"][k] for k in ("value", "source", "suggested")},
        "ingredients": [
            {
                "food": i["food"], "display_quantity": i["display_quantity"], "display_unit": i["display_unit"],
                "notes": i["notes"], "optional": i["optional"], "section": i["section"],
            }
            for i in recipe["ingredients"]
        ],
    }


def get_event(event_id: int, *, guests: Any = None) -> dict:
    """The event with every dish scaled to its guests (or a ``guests`` preview)."""
    with connect() as conn:
        row = _load(conn, event_id)
        rows = _dish_rows(conn, event_id)
    count = _guests(guests) if guests not in (None, "") else int(row["guests"])
    dishes = [_dish_payload(r, count) for r in rows]
    preset = PRESETS.get(row["preset"] or "")
    return {
        **_event_row(row),
        "preview_guests": count if count != row["guests"] else None,
        "preset_info": {
            "key": row["preset"], "name": preset["name"], "note": preset["note"], "expect": preset.get("expect"),
        } if preset else None,
        "dishes": dishes,
        "kosher_check": kosher_check(dishes, preset.get("expect") if preset else None),
    }


def cooking_list(event_id: int) -> tuple[int, list[str]]:
    """The event's guest count and the recipe of each dish, for shopping."""
    with connect() as conn:
        row = _load(conn, event_id)
        return int(row["guests"]), [r["recipe_id"] for r in _dish_rows(conn, event_id)]

