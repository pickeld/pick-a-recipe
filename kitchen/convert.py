"""Convert ingredient amounts and written temperatures between metric and US customary units.

Spoons stay spoons in both systems: they are the same size everywhere a recipe
is likely to be read, and "15 ml salt" helps nobody. Counts and unknown units
are never converted.
"""

from __future__ import annotations

import math
import re
from fractions import Fraction

from units import canonicalize_unit, unit_family

SYSTEMS = ("original", "metric", "us")

_US_SMALL_MASS_G = 14.0  # under half an ounce, grams read better than "0.2 oz"


def _metric(amount: float, family: str, size: float) -> tuple[float, str]:
    base = amount * size
    if family == "mass":
        return (base / 1000, "kg") if base >= 1000 else (base, "g")
    return (base / 1000, "l") if base >= 1000 else (base, "ml")


def _us(amount: float, family: str, size: float) -> tuple[float, str]:
    base = amount * size
    if family == "mass":
        if base < _US_SMALL_MASS_G:
            return base, "g"
        ounces = base / 28.35
        return (ounces / 16, "lb") if ounces >= 16 else (ounces, "oz")
    if base < 15:
        return base / 5, "tsp"
    if base < 60:
        return base / 15, "tbsp"
    return base / 240, "cup"


def convert_amount(amount: float, unit: str, system: str) -> tuple[float, str]:
    """``(amount, unit)`` in ``system``. Leaves anything it cannot convert alone."""
    if system not in ("metric", "us") or amount is None:
        return amount, unit
    canonical = canonicalize_unit(unit)
    family, size = unit_family(canonical)
    if family not in ("mass", "volume"):
        return amount, unit
    if canonical in ("tsp", "tbsp"):
        return amount, canonical
    if system == "metric":
        return _metric(amount, family, size)
    if canonical in ("oz", "lb", "cup", "fl oz", "pint", "quart", "gallon"):
        return amount, canonical
    return _us(amount, family, size)


def to_base(amount: float, unit: str) -> tuple[float, str]:
    """``(amount, family)`` in grams, millilitres or a bare count.

    Used to add up the same food across recipes: "200 g" and "0.5 kg" sum to
    700 g, "1 cup" and "4 tbsp" sum to 300 ml. Unknown units come back as
    family ``"unit:<name>"`` so they only merge with themselves.
    """
    canonical = canonicalize_unit(unit)
    family, size = unit_family(canonical)
    if family in ("mass", "volume"):
        return amount * size, family
    if family == "count" or not canonical:
        return amount, "count"
    return amount, f"unit:{canonical.casefold()}"


def from_base(amount: float, family: str) -> tuple[float, str]:
    """Pick a readable unit for a summed base amount."""
    if family == "mass":
        return (amount / 1000, "kg") if amount >= 1000 else (amount, "g")
    if family == "volume":
        return (amount / 1000, "l") if amount >= 1000 else (amount, "ml")
    if family == "count":
        return amount, ""
    return amount, family.split(":", 1)[1] if ":" in family else ""


# Written temperatures ("Bake at 350°F") follow the same choice on display. A
# number converts only with both a temperature marker and a scale: "350°F",
# "350 degrees F", "350 Fahrenheit", "180 מעלות צלזיוס". "350 F", "180 מעלות"
# and "2 cups" stay as written; guessing would turn a page number into heat.
_DEG = "[°º˚]"
_SCALE_WORD = "fahrenheit|celsius|centigrade|צלזיוס|פרנהייט|פרנהיט"
# A minus sign only when it stands apart: "ל-180" is "to 180" in Hebrew.
# Digits are bounded: a run of thousands of digits is not a temperature, and Python refuses to print it.
_VALUE = r"(?:(?<![^\s(\[])[-−])?(?<![\d.,A-Za-z])\d{1,6}(?:\.\d{1,6})?"
_SUFFIX = (
    rf"\s?{_DEG}\s?(?:{_SCALE_WORD}|[fc])"
    rf"|\s*(?:{_DEG}\s?)?(?:degrees?|deg\.?|מעלות)\s*(?:{_SCALE_WORD}|[fc])"
    rf"|\s?[℉℃]"
    rf"|\s*(?:{_DEG}\s?)?(?:{_SCALE_WORD})"
)
_RANGE_SEP = r"\s*[-–]\s*|\s+(?:to|עד)\s+"
# "between 350 and 375°F", "בין 180 ל-200 מעלות צלזיוס"
_BETWEEN_SEP = r"\s+and\s+|\s+ל-?\s*"
_TEMPERATURE = re.compile(
    rf"(?P<lead>(?<!\w)(?:between|בין)\s+)?"
    rf"(?:(?P<low>{_VALUE})(?:\s?{_DEG})?(?:{_RANGE_SEP}|(?(lead)(?:{_BETWEEN_SEP})|(?!))))?"
    rf"(?P<high>{_VALUE})(?P<suffix>{_SUFFIX})(?![A-Za-z\u0590-\u05FF])",
    re.IGNORECASE,
)
_SCALE_TOKEN = re.compile(rf"(?:{_SCALE_WORD}|[fc℉℃])$", re.IGNORECASE)
# "350°F (175°C)", "180°C / 350°F": the writer already gave both.
_DUAL_GAP = re.compile(
    r"\s*(?:[(\[/|=,;]|or|או)?\s*(?:(?:about|approx\.?|approximately|circa|~|≈)\s*)?", re.IGNORECASE,
)
_FAHRENHEIT = frozenset({"f", "℉", "fahrenheit", "פרנהייט", "פרנהיט"})
_SWAP = {
    "f": "c", "c": "f", "℉": "℃", "℃": "℉", "fahrenheit": "celsius", "celsius": "fahrenheit",
    "centigrade": "fahrenheit", "צלזיוס": "פרנהייט", "פרנהייט": "צלזיוס", "פרנהיט": "צלזיוס",
}


def _scale(match: re.Match) -> tuple[str, re.Match]:
    token = _SCALE_TOKEN.search(match["suffix"])
    assert token
    return ("F" if token[0].casefold() in _FAHRENHEIT else "C"), token


def _round5(value: Fraction) -> int:
    """Nearest 5, ties away from zero."""
    steps = math.floor(abs(value) / 5 + Fraction(1, 2))
    return -steps * 5 if value < 0 else steps * 5


def _degrees(raw: str, to: str) -> str:
    value = Fraction(raw.replace("−", "-"))
    converted = (value - 32) * Fraction(5, 9) if to == "C" else value * Fraction(9, 5) + 32
    return str(_round5(converted))


def _stray_low(low: str, high: str) -> bool:
    """A bare number before a dash that is no plausible low end: "step 2-350°F" is not a range."""
    lo, hi = Fraction(low.replace("−", "-")), Fraction(high.replace("−", "-"))
    return lo > 0 and hi > 3 * lo


def _swap(token: str) -> str:
    new = _SWAP[token.casefold()]
    if token.isupper():
        return new.upper()
    return new.capitalize() if token[:1].isupper() else new


def convert_temperatures(text: str, system: str) -> str:
    """``text`` with Fahrenheit or Celsius temperatures written in ``system``'s scale."""
    if system not in ("metric", "us") or not text:
        return text
    target = "C" if system == "metric" else "F"
    matches = list(_TEMPERATURE.finditer(text))
    dual: set[int] = set()
    for i in range(len(matches) - 1):
        a, b = matches[i], matches[i + 1]
        if _scale(a)[0] != _scale(b)[0] and _DUAL_GAP.fullmatch(text, a.end(), b.start()):
            dual.update((i, i + 1))
    out, at = [], 0
    for i, match in enumerate(matches):
        scale, token = _scale(match)
        if scale == target or i in dual:
            continue
        suffix_at = match.start("suffix")
        edits = [(match.span("high"), _degrees(match["high"], target)),
                 ((suffix_at + token.start(), suffix_at + token.end()), _swap(token[0]))]
        if match["low"] and not _stray_low(match["low"], match["high"]):
            edits.insert(0, (match.span("low"), _degrees(match["low"], target)))
        for (start, end), new in edits:
            out += [text[at:start], new]
            at = end
    out.append(text[at:])
    return "".join(out)


def convert_recipe_text(data: dict, system: str) -> dict:
    """A recipe or translation payload with temperatures in its words converted.

    Only the description, ingredient notes and headings, and step text and
    headings change; names, raw lines, amounts, timers and links stay as written.
    """
    if system not in ("metric", "us"):
        return data

    def words(item: dict, keys: tuple[str, ...]) -> dict:
        return {**item, **{k: convert_temperatures(item[k], system) for k in keys if isinstance(item.get(k), str)}}

    out = words(data, ("description",))
    if isinstance(data.get("ingredients"), list):
        out["ingredients"] = [words(i, ("notes", "section")) for i in data["ingredients"]]
    if isinstance(data.get("steps"), list):
        out["steps"] = [words(s, ("text", "section")) for s in data["steps"]]
    return out
