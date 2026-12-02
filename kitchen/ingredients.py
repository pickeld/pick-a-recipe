"""Split a free-text ingredient line into quantity, unit, food and notes.

Extraction already returns structured ingredients. This is for everything
else: Mealie/Tandoor/Paprika imports, Schema.org pages with only
``recipeIngredient`` strings, and lines a person types into the editor.
"""

from __future__ import annotations

import re

from kitchen.quantities import parse_quantity
from units import canonicalize_unit, unit_family

_QTY_TOKEN = re.compile(
    r"^(?:\d+(?:[.,]\d+)?(?:/\d+)?|[½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞]|\d+[½⅓⅔¼¾⅛⅜⅝⅞]"
    r"|[-–]|to|עד|או|ו?חצי|ו?רבע|ו?שליש|a|an|one|two|three|four|five|six|"
    r"half|dozen|אחד|אחת|שתיים|שניים|שתי|שני|שלוש|שלושה|ארבע|ארבעה|חמש|חמישה|כ-?\d+(?:[.,]\d+)?)$",
    re.IGNORECASE,
)

_OPTIONAL = re.compile(r"\b(optional)\b|\(אופציונלי\)|אופציונלי", re.IGNORECASE)


def _is_unit(token: str) -> bool:
    family, _ = unit_family(token)
    return bool(family) or canonicalize_unit(token) != token.strip()


# Recognised in a structured quantity only; the stored unit keeps its spelling.
_GERMAN_UNITS = {
    "el": "tbsp", "esslöffel": "tbsp", "tl": "tsp", "teelöffel": "tsp",
    "zehe": "clove", "zehen": "clove", "prise": "pinch", "prisen": "pinch",
    "stück": "piece", "stk": "piece", "bund": "bunch", "dose": "can", "dosen": "can",
}

_AMOUNT_THEN_UNIT = re.compile(r"^(?P<amount>.*[\d½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞])\s*(?P<unit>[^\d½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞]+)$")


def _unit_key(unit: str) -> str:
    """Canonical, casefolded form of a known unit; "" when it is not one."""
    token = unit.strip().rstrip(".").strip()
    if not token:
        return ""
    folded = token.casefold()
    if folded in _GERMAN_UNITS:
        return _GERMAN_UNITS[folded]
    return canonicalize_unit(token).casefold() if _is_unit(token) else ""


def _unit_word(unit: str) -> str:
    """Casefolded unit with a trailing "." and a plural "s" removed."""
    word = unit.strip().rstrip(".").strip().casefold()
    return word[:-1] if len(word) > 1 and word.endswith("s") else word


def _same_unit(suffix: str, unit: str) -> bool:
    """True when ``suffix`` names the same unit as ``unit``.

    The same word always counts. Otherwise both must map to one canonical unit,
    except for the broad "piece" and "pinch" groups, where "cloves" and "slices"
    share a key but are not the same unit.
    """
    if _unit_word(suffix) == _unit_word(unit):
        return True
    key = _unit_key(suffix)
    return bool(key) and key not in ("piece", "pinch") and key == _unit_key(unit)


def split_quantity_unit(quantity: str, unit: str) -> tuple[str, str]:
    """Move a unit written into ``quantity`` ("300g", "1/3 TL") out of it.

    The suffix is taken only when the rest is a whole amount and the suffix is
    either a known unit or the same word as ``unit``. It fills an empty
    ``unit`` as written and is dropped when it repeats ``unit``. A different
    unit, an unknown word or a unit with no amount leaves both fields as they
    were.
    """
    quantity, unit = " ".join(quantity.split()), " ".join(unit.split())
    if not quantity or parse_quantity(quantity, strict=True).known:
        return quantity, unit
    match = _AMOUNT_THEN_UNIT.match(quantity)
    if not match:
        return quantity, unit
    amount, suffix = match["amount"].strip(), match["unit"].strip()
    if not parse_quantity(amount, strict=True).known:
        return quantity, unit
    if unit:
        return (amount, unit) if _same_unit(suffix, unit) else (quantity, unit)
    if _unit_key(suffix):
        return amount, suffix.rstrip(".")
    return quantity, unit


def parse_ingredient_line(line: str) -> dict:
    """Best-effort split. Anything not understood stays in ``food``."""
    raw = " ".join(str(line or "").split())
    text = raw
    notes_parts: list[str] = []

    for match in re.findall(r"\(([^)]*)\)", text):
        if match.strip():
            notes_parts.append(match.strip())
    text = re.sub(r"\([^)]*\)", " ", text)

    if "," in text:
        head, _, tail = text.partition(",")
        if tail.strip():
            notes_parts.append(tail.strip())
        text = head

    tokens = text.split()
    qty_tokens: list[str] = []
    while tokens and _QTY_TOKEN.match(tokens[0].strip(".")):
        qty_tokens.append(tokens.pop(0))
    # "a" alone is often the article in "a pinch of salt"; keep it as 1.
    unit = ""
    if tokens:
        two = " ".join(tokens[:2])
        if len(tokens) >= 2 and _is_unit(two):
            unit, tokens = two, tokens[2:]
        elif _is_unit(tokens[0].rstrip(".")):
            unit, tokens = tokens[0].rstrip("."), tokens[1:]
    if tokens and tokens[0].casefold() in ("of", "של"):
        tokens = tokens[1:]

    food = " ".join(tokens).strip(" -–,")
    quantity_text = " ".join(qty_tokens)
    if not food:
        food, quantity_text, unit = raw, "", ""

    notes = ", ".join(notes_parts)
    optional = bool(_OPTIONAL.search(raw))
    parsed = parse_quantity(quantity_text)
    return {
        "food": food,
        "quantity": quantity_text if parsed.known else "",
        "unit": canonicalize_unit(unit) if unit else "",
        "notes": notes,
        "raw": raw,
        "optional": optional,
    }
