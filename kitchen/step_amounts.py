"""Scale the amounts written inside a step's text.

"Add 2 tbsp olive oil" is stored once, for the recipe's own serving count. When
the cook asks for another count the ingredient list is scaled from its parsed
quantities; this scales the numbers inside the step text the same way, so the
two never disagree. Two kinds of amount change, and nothing else:

* a number followed by a mass or volume unit ("200 g", "1½ cups", "2-3 כפות");
* a number followed by the words of a counted ingredient ("3 chopped onions"),
  when it equals that ingredient's own quantity.

Times, temperatures, step numbers and anything else stay as written: guessing
would turn "bake 20 minutes" into "bake 40 minutes".
"""

from __future__ import annotations

import re
from typing import Iterable

from kitchen.quantities import _GLYPHS, format_quantity, parse_quantity, scale
from units import _MASS_G, _VOLUME_ML, canonicalize_unit

_AMOUNT = (
    rf"(?:\d+\s*[{_GLYPHS}]|\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:[.,]\d+)?|[{_GLYPHS}])"
)
_RANGE = rf"{_AMOUNT}(?:\s*[-–]\s*{_AMOUNT})?"
_WORD_EDGE = r"(?![\w\u0590-\u05FF])"
# Not the tail of a longer number, a decimal, a fraction or a word.
_NOT_AFTER = r"(?<![\w.,/])"

_UNIT_ALIASES = sorted({*_VOLUME_ML, *_MASS_G}, key=len, reverse=True)
_UNIT_AMOUNT = re.compile(
    rf"{_NOT_AFTER}(?P<amount>{_RANGE})(?P<gap>\s*)(?P<unit>{'|'.join(re.escape(u) for u in _UNIT_ALIASES)}){_WORD_EDGE}",
    re.IGNORECASE,
)
_WORDS_BETWEEN = r"(?P<between>\s+(?:[^\W\d_]+\s+){0,2}?)"


def _candidates(food: str) -> set[str]:
    """Spellings of an ingredient's name to look for in a step, as recipes._link_ingredients does."""
    folded = food.casefold().strip()
    out = {folded}
    words = [w for w in re.split(r"[\s,]+", folded) if len(w) >= 3]
    if words:
        out.update((words[0], words[-1]))
    return {c for c in out if c}


# Spelled-out units that change with the amount: "1 cup", "1½ cups"; "1 כף", "2 כפות".
_FORMS = [
    ("cup", "cups"), ("teaspoon", "teaspoons"), ("tablespoon", "tablespoons"), ("ounce", "ounces"),
    ("pound", "pounds"), ("gram", "grams"), ("kilogram", "kilograms"), ("liter", "liters"),
    ("litre", "litres"), ("milliliter", "milliliters"), ("millilitre", "millilitres"),
    ("כף", "כפות"), ("כפית", "כפיות"), ("כוס", "כוסות"),
]
_PLURAL = {one: many for one, many in _FORMS}
_SINGULAR = {many: one for one, many in _FORMS}


def _agree(unit: str, value: float) -> str:
    """``unit`` in the singular for an amount up to one, in the plural above it; others unchanged."""
    folded = unit.casefold()
    word = (_SINGULAR if value <= 1 else _PLURAL).get(folded)
    if not word:
        return unit
    return word.capitalize() if unit[:1].isupper() else word


def _scaled_text(amount: str, unit: str, factor: float) -> tuple[str, str] | None:
    """The scaled amount and the unit as it should now be written."""
    quantity = parse_quantity(amount, strict=True)
    if not quantity.known:
        return None
    scaled = scale(quantity, factor)
    text = format_quantity(scaled, canonicalize_unit(unit))
    if not text:
        return None
    top = scaled.max if scaled.max is not None else scaled.value
    return text, _agree(unit, top)  # type: ignore[arg-type]


def scale_step_text(text: str, factor: float, ingredients: Iterable[dict] = ()) -> str:
    """``text`` with its written amounts multiplied by ``factor``.

    ``ingredients`` are the recipe's own rows (``food``, ``quantity_value``, ``unit``,
    ``scalable``) at its stored serving count; they let a count like "3 onions" scale.
    """
    if not text or factor <= 0 or abs(factor - 1) < 1e-9:
        return text
    edits: list[tuple[int, int, str]] = []
    for match in _UNIT_AMOUNT.finditer(text):
        new = _scaled_text(match["amount"], match["unit"], factor)
        if new:
            edits.append((match.start(), match.end(), f"{new[0]}{match['gap']}{new[1]}"))
    taken = [(start, end) for start, end, _ in edits]

    def free(start: int, end: int) -> bool:
        return not any(start < b and a < end for a, b in taken)

    for ing in ingredients:
        base = ing.get("quantity_value")
        if not base or not ing.get("scalable") or canonicalize_unit(ing.get("unit") or "") not in ("", "piece"):
            continue
        names = "|".join(re.escape(c) for c in sorted(_candidates(ing.get("food") or ""), key=len, reverse=True))
        if not names:
            continue
        pattern = re.compile(
            rf"{_NOT_AFTER}(?P<amount>{_AMOUNT})(?![\d.,/]){_WORDS_BETWEEN}(?<![\w\u0590-\u05FF])(?:{names})",
            re.IGNORECASE,
        )
        for match in pattern.finditer(text):
            start, end = match.span("amount")
            value = parse_quantity(match["amount"], strict=True).value
            if value is None or abs(value - base) > 1e-6 or not free(start, match.end()):
                continue
            new = _scaled_text(match["amount"], "", factor)
            if new:
                edits.append((start, end, new[0]))
                taken.append((start, match.end()))
    out, at = [], 0
    for start, end, new in sorted(edits):
        out += [text[at:start], new]
        at = end
    out.append(text[at:])
    return "".join(out)
