"""Outbound copies of a recipe in the account's units: uploads and downloads.

The recipe stays as written in the library, pending approvals and history. A
copy for Mealie, Tandoor, a JSON or a Cooklang download converts each metric
or US amount once, with the same rules for both shapes it comes in: a
Schema.org document (``recipeIngredients`` rows plus the flat
``recipeIngredient`` lines) and a library recipe as ``recipes.get_recipe``
returns it.

A converted row reads "540 ml flour (2 1/4 cups), sifted": the amount as
written goes first in the note. Spoons, counts, pinches, unknown units, words
and amounts already in the target system stay as written. Both ends of a range
use the unit the lower end converts to.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from kitchen.convert import convert_range, convert_temperatures
from kitchen.ingredients import split_quantity_unit
from kitchen.quantities import parse_quantity, plain_number, round_decimal, round_decimal_range
from units import canonicalize_unit, unit_family

_CONVERTED = ("metric", "us")


def account_units(username: str | None) -> str:
    """The account's recipe units setting; ``original`` without an account."""
    if not username:
        return "original"
    from database import get_user_recipe_units

    return get_user_recipe_units(username)


@dataclass(frozen=True)
class _Converted:
    quantity: str
    unit: str
    low: float
    high: float | None
    written: str


def _round(value: float, unit: str) -> float:
    """The value the recipe page shows: display rounding for metric, exact for US steps."""
    if unit in ("g", "ml"):
        return round_decimal(value)
    return value if unit not in ("kg", "l") else round(value, 2)


def _number(value: float) -> str:
    """Plain decimal text the targets parse: a third is 0.3333, never 0.33 and never 0 for a tiny amount."""
    return plain_number(value, 4)


def _as_written(quantity: str, split_quantity: str, unit: str, raw: str) -> str:
    """The amount in the recipe's own words: "2 1/4 cups" when the raw line says so."""
    if split_quantity != quantity:  # "300g": the unit was written into the quantity
        return quantity
    rest = raw[len(quantity):] if raw.startswith(quantity) else ""
    if rest[:1] == " ":
        words = rest.split()
        for count in (2, 1):
            word = " ".join(words[:count]).rstrip(".,")
            if word and canonicalize_unit(word) == canonicalize_unit(unit):
                return f"{quantity} {word}"
    return " ".join(p for p in (quantity, unit) if p)


def _convert(quantity: object, unit: object, raw: object, system: str) -> _Converted | None:
    """The row's amount in ``system``, or None when it stays as written."""
    quantity = " ".join(str(quantity or "").split())
    unit = " ".join(str(unit or "").split())
    raw = " ".join(str(raw or "").split())
    amount_text, amount_unit = split_quantity_unit(quantity, unit)
    parsed = parse_quantity(amount_text, strict=True)
    canonical = canonicalize_unit(amount_unit)
    family, size = unit_family(canonical)
    if not parsed.known or family not in ("mass", "volume") or canonical in ("tsp", "tbsp"):
        return None
    low, high, target = convert_range(parsed.value, parsed.max, amount_unit, system)  # type: ignore[arg-type]
    if target == canonical and abs(low - parsed.value) < 1e-9:  # type: ignore[operator]
        return None
    if high is not None and target in ("g", "ml") and high > low:
        low, high = round_decimal_range(low, high)
    else:
        low = _round(low, target)
        high = _round(high, target) if high is not None else None
    if low <= 0:
        return None
    if high is not None and high <= low:
        high = None
    text = _number(low) + (f"-{_number(high)}" if high is not None else "")
    return _Converted(text, target, low, high, _as_written(quantity, amount_text, amount_unit, raw))


def _note(written: str, notes: object) -> str:
    notes = " ".join(str(notes or "").split())
    return f"({written}), {notes}" if notes else f"({written})"


def _line(*parts: object) -> str:
    return " ".join(str(p) for p in parts if p)


def _converted_line(converted: _Converted, food: object, note: str, raw: object) -> str:
    """The flat ingredient line for a converted row.

    When the raw line begins with the amount as written, everything after it
    stays ("milk, divided"), with the written amount added at the end; a line
    that does not is rebuilt from the amount, food and note.
    """
    raw = " ".join(str(raw or "").split())
    rest = raw[len(converted.written):] if converted.written and raw.startswith(converted.written) else ""
    if rest.strip():
        return f"{_line(converted.quantity, converted.unit)}{rest} ({converted.written})"
    return _line(converted.quantity, converted.unit, " ".join(str(food or "").split()), note)


def _instructions(node: object, system: str) -> object:
    """The same instruction structure with its text converted."""
    if isinstance(node, str):
        return convert_temperatures(node, system) if node.strip() else node
    if isinstance(node, list):
        return [_instructions(item, system) for item in node]
    if isinstance(node, dict):
        out = dict(node)
        if isinstance(out.get("text"), str):
            out["text"] = _instructions(out["text"], system)
        if "itemListElement" in out:
            out["itemListElement"] = _instructions(out["itemListElement"], system)
        return out
    return node


def schema_export_copy(schema: dict, system: str) -> dict:
    """A Schema.org recipe for an external manager or a JSON file, in ``system``."""
    out = copy.deepcopy(schema)
    if system not in _CONVERTED:
        return out
    rows = out.get("recipeIngredients")
    if isinstance(rows, list):
        flat = out.get("recipeIngredient")
        aligned = isinstance(flat, list) and len(flat) == len(rows)
        changed = False
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            converted = _convert(row.get("quantity"), row.get("unit"), row.get("raw"), system)
            if converted is None:
                continue
            notes = _note(converted.written, row.get("notes"))
            line = _converted_line(converted, row.get("food"), notes, row.get("raw"))
            row.update(quantity=converted.quantity, unit=converted.unit, notes=notes, raw=line)
            changed = True
            if aligned:
                flat[index] = line
        if changed and not aligned:
            out["recipeIngredient"] = [
                row.get("raw") or _line(row.get("quantity"), row.get("unit"), row.get("food"), row.get("notes"))
                for row in rows if isinstance(row, dict)
            ]
    if isinstance(out.get("description"), str) and out["description"].strip():
        out["description"] = convert_temperatures(out["description"], system)
    if "recipeInstructions" in out:
        out["recipeInstructions"] = _instructions(out["recipeInstructions"], system)
    return out


def library_export_copy(recipe: dict, system: str) -> dict:
    """A library recipe (``recipes.get_recipe``, unscaled) for a download, in ``system``."""
    out = copy.deepcopy(recipe)
    if system not in _CONVERTED:
        return out
    for ing in out.get("ingredients") or []:
        converted = _convert(ing.get("quantity"), ing.get("unit"), ing.get("raw"), system)
        if converted is None:
            continue
        notes = _note(converted.written, ing.get("notes"))
        ing.update(
            quantity=converted.quantity, unit=converted.unit, notes=notes,
            amount=converted.low, amount_max=converted.high,
            display_quantity=converted.quantity, display_unit=converted.unit,
            raw=_converted_line(converted, ing.get("food"), notes, ing.get("raw")),
        )
    if isinstance(out.get("description"), str) and out["description"].strip():
        out["description"] = convert_temperatures(out["description"], system)
    for step in out.get("steps") or []:
        if isinstance(step.get("text"), str) and step["text"].strip():
            step["text"] = convert_temperatures(step["text"], system)
    out["units"] = system
    return out
