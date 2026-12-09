"""Smart collections: a library filter saved under a name.

A smart collection is a row in ``collections`` whose ``filter`` column holds
the JSON below. It never stores recipe ids: its recipes are the library query
(``recipes.list_recipes``) run with that filter on every read, so it follows
the library as recipes are added, tagged, rated or favourited. Favourites and
minimum rating are the reading user's own, like the library filter they come
from.

The stored shape is the output of ``validate_filter``: every key present, in
canonical form. Input is checked strictly: unknown keys, wrong types and
values outside the bounds below are refused, never coerced or dropped.
"""

from __future__ import annotations

import json
from typing import Any

from kitchen.recipes import SORTS, SOURCE_KINDS, RecipeInvalid

MAX_LIST = 20
MAX_ITEM = 60
MAX_TEXT = 200
MAX_MINUTES = 24 * 60

# Rules that used to exist. A stored or submitted filter may still carry them.
REMOVED_KEYS = ("kosher",)

DEFAULTS: dict[str, Any] = {
    "q": "",
    "tags": [],
    "exclude_tags": [],
    "exclude_ingredients": [],
    "max_minutes": None,
    "min_rating": None,
    "favorites": False,
    "creator": None,
    "source_kind": None,
    "sort": "newest",
}


def _text(key: str, value: Any, limit: int) -> str:
    if not isinstance(value, str):
        raise RecipeInvalid(f"filter.{key} must be a string")
    value = " ".join(value.split())
    if len(value) > limit:
        raise RecipeInvalid(f"filter.{key} is longer than {limit} characters")
    return value


def _names(key: str, value: Any) -> list[str]:
    if not isinstance(value, list):
        raise RecipeInvalid(f"filter.{key} must be a list")
    if len(value) > MAX_LIST:
        raise RecipeInvalid(f"filter.{key} has more than {MAX_LIST} items")
    out: list[str] = []
    for item in value:
        name = _text(key, item, MAX_ITEM)
        if not name:
            raise RecipeInvalid(f"filter.{key} has an empty item")
        if name.casefold() not in (n.casefold() for n in out):
            out.append(name)
    return out


def _int(key: str, value: Any, lo: int, hi: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise RecipeInvalid(f"filter.{key} must be a whole number from {lo} to {hi}")
    return value


def _choice(key: str, value: Any, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if value not in allowed:
        raise RecipeInvalid(f"filter.{key} must be one of: {', '.join(allowed)}")
    return value


def validate_filter(raw: Any) -> dict:
    """The canonical stored form of a smart collection's filter, or RecipeInvalid."""
    if not isinstance(raw, dict):
        raise RecipeInvalid("filter must be an object")
    # Web builds from before kosher was removed still send the key: dropped, not an error.
    raw = {k: v for k, v in raw.items() if k not in REMOVED_KEYS}
    unknown = sorted(str(k) for k in raw if k not in DEFAULTS)
    if unknown:
        raise RecipeInvalid(f"filter has unknown keys: {', '.join(unknown)}")
    merged = {**DEFAULTS, **raw}
    favorites = merged["favorites"]
    if not isinstance(favorites, bool):
        raise RecipeInvalid("filter.favorites must be true or false")
    creator = merged["creator"]
    if creator is not None:
        creator = _text("creator", creator, MAX_TEXT) or None
    sort = merged["sort"]
    if sort not in SORTS:
        raise RecipeInvalid(f"filter.sort must be one of: {', '.join(SORTS)}")
    return {
        "q": _text("q", merged["q"], MAX_TEXT),
        "tags": _names("tags", merged["tags"]),
        "exclude_tags": _names("exclude_tags", merged["exclude_tags"]),
        "exclude_ingredients": _names("exclude_ingredients", merged["exclude_ingredients"]),
        "max_minutes": _int("max_minutes", merged["max_minutes"], 1, MAX_MINUTES),
        "min_rating": _int("min_rating", merged["min_rating"], 1, 5),
        "favorites": favorites,
        "creator": creator,
        "source_kind": _choice("source_kind", merged["source_kind"], SOURCE_KINDS),
        "sort": sort,
    }


def dumps(stored: dict) -> str:
    return json.dumps(stored, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def loads(text: str | None) -> dict | None:
    """The stored filter, or None for a manual collection.

    A stored value that no longer validates (a sort value removed
    since) is read as its valid parts rather than failing the library.
    """
    if text is None:
        return None
    try:
        raw = json.loads(text)
    except ValueError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    clean: dict = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in raw:
            try:
                clean[key] = validate_filter({key: raw[key]})[key]
            except RecipeInvalid:
                pass
    return clean


def list_kwargs(stored: dict) -> dict:
    """``recipes.list_recipes`` keyword arguments for a stored filter, sort excluded."""
    return {
        "q": stored["q"],
        "tags": stored["tags"],
        "exclude_tags": stored["exclude_tags"],
        "exclude_ingredients": stored["exclude_ingredients"],
        "max_minutes": stored["max_minutes"],
        "min_rating": stored["min_rating"],
        "favorites_only": stored["favorites"],
        "creator": stored["creator"],
        "source_kind": stored["source_kind"],
    }
