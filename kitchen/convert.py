"""Convert ingredient amounts and written temperatures between metric and US customary units.

Spoons stay spoons in both systems: they are the same size everywhere a recipe
is likely to be read, and "15 ml salt" helps nobody. Counts and unknown units
are never converted. Sizes come from ``units.py`` (the US label measures: cup
240 ml, ounce 28.35 g), so every path converts the same way.

US amounts are rounded to what a cook measures with, so the returned number is
the displayed number, within half a step: under 14 g and under 0.3125 ml (half of 1/8 tsp) stay metric; ounces go in
steps of 1/8 (under 1 oz), 1/4 (under 8) and 1/2, and a pound (from 0.97 lb)
shows as lb in quarters when within 3%; volume under 15 ml is teaspoons (1/8 up
to 1, then quarters), under 60 ml tablespoons (halves), and from 60 ml cups at
1/4, 1/3, 1/2, 2/3 or 3/4. Below one cup, an amount no measuring cup matches
within 3% reads in tablespoons ("10 tbsp", not "5/8 cup"). Volumes never turn
into quarts or gallons: cups read the same in every recipe. Metric picks g/kg
and ml/l by what the display rounds to, so 998 g reads "1 kg", never "1000 g".
"""

from __future__ import annotations

import math
import re
from fractions import Fraction

from units import canonicalize_unit, unit_family

SYSTEMS = ("original", "metric", "us")

_MASS_OZ = unit_family("oz")[1]
_US_SMALL_MASS_G = 14.0  # under half an ounce, grams read better than "0.2 oz"
_US_UNITS = frozenset({"oz", "lb", "cup", "fl oz", "pint", "quart", "gallon"})
_CUP_FRACTIONS = (0.0, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 3 / 4, 1.0)
_TSP_SMALL = (1 / 8, 1 / 4, 1 / 2, 3 / 4, 1.0)
# Half the smallest spoon measure: below it, 1/8 tsp is further off than the amount itself.
_SPOON_CUTOFF_ML = _TSP_SMALL[0] * unit_family("tsp")[1] / 2
_CUP_TOLERANCE = 0.03  # a measuring cup within 3% stands in for the amount
_LB_TOLERANCE = 0.03


def _nearest(value: float, step: float) -> float:
    return math.floor(value / step + 0.5) * step


def _nearest_in(value: float, choices: tuple[float, ...]) -> float:
    return min(choices, key=lambda c: abs(c - value))


def _snap(value: float, unit: str) -> float:
    """``value`` rounded to the steps a cook measures ``unit`` in."""
    if unit == "tsp":
        return _nearest_in(value, _TSP_SMALL) if value < 1 else _nearest(value, 1 / 4)
    if unit == "tbsp":
        return max(_nearest(value, 1 / 2), 1 / 2)
    if unit == "cup":
        whole = math.floor(value)
        return whole + _nearest_in(value - whole, _CUP_FRACTIONS)
    if unit == "oz":
        return _nearest(value, 1 / 8 if value < 1 else 1 / 4 if value < 8 else 1 / 2)
    if unit == "lb":
        return max(_nearest(value, 1 / 4), 1 / 4)
    return value


def _metric(amount: float, family: str, size: float) -> tuple[float, str]:
    base = amount * size
    # Pick the unit by what format_decimal shows: 998 ml rounds to 1000, which is "1 l".
    big = round(base / 5) * 5 >= 1000
    if family == "mass":
        return (base / 1000, "kg") if big else (base, "g")
    return (base / 1000, "l") if big else (base, "ml")


def _us(amount: float, family: str, size: float) -> tuple[float, str]:
    base = amount * size
    if family == "mass":
        if base < _US_SMALL_MASS_G:
            return base, "g"
        ounces = base / _MASS_OZ
        pounds = ounces / 16
        if pounds >= 1 - _LB_TOLERANCE:
            quarters = max(_nearest(pounds, 1 / 4), 1.0)
            if abs(quarters - pounds) / pounds <= _LB_TOLERANCE:
                return quarters, "lb"
            if ounces >= 32:
                return _nearest(pounds, 1 / 8), "lb"
        return _snap(ounces, "oz"), "oz"
    if base < _SPOON_CUTOFF_ML:  # under half of 1/8 tsp: no spoon measures it
        return base, "ml"
    if base < 15:
        return _snap(base / 5, "tsp"), "tsp"
    if base < 60:
        return _snap(base / 15, "tbsp"), "tbsp"
    cups = base / 240
    if cups < 1:
        cup = _snap(cups, "cup")
        if abs(cup - cups) / cups <= _CUP_TOLERANCE:
            return cup, "cup"
        return _snap(base / 15, "tbsp"), "tbsp"
    return _snap(cups, "cup"), "cup"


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
    if canonical in _US_UNITS:
        return amount, canonical
    return _us(amount, family, size)


# Finer units to try, in order, when both ends of a US range cannot share the lower end's unit.
_FINER = {
    "lb": ("lb", "oz"), "oz": ("oz",),
    "cup": ("cup", "tbsp", "tsp"), "tbsp": ("tbsp", "tsp"), "tsp": ("tsp",),
}


def _shared(base_low: float, base_high: float, target: str) -> tuple[float, float, str] | None:
    """Both ends of a US range in one unit, or None when none of them keeps them apart.

    A coarse unit (pounds, cups) must hold both rounded ends within 3% of the
    amount; every unit must keep the rounded ends distinct.
    """
    for unit in _FINER[target]:
        size = unit_family(unit)[1]
        low, high = _snap(base_low / size, unit), _snap(base_high / size, unit)
        if high <= low:
            continue
        if unit in ("lb", "cup") and not all(
            abs(end * size - base) / base <= _CUP_TOLERANCE
            for end, base in ((low, base_low), (high, base_high))
        ):
            continue
        return low, high, unit
    return None


def convert_range(amount: float, high: float | None, unit: str, system: str) -> tuple[float, float | None, str]:
    """``(low, high, unit)``: both ends of a range in one unit.

    The unit is the one the lower end converts to, unless that squeezes the
    range ("450-500 g" is not "1-1 lb"): then a finer shared unit is used, and
    grams or millilitres when no US unit keeps the ends apart.
    """
    low, target = convert_amount(amount, unit, system)
    if high is None:
        return low, None, target
    top, top_unit = convert_amount(high, unit, system)
    family, size = unit_family(canonicalize_unit(unit))
    base_low, base_high = amount * size, high * size
    if top_unit == target and (top != low or high <= amount):
        return low, top, target
    if system != "us" or target not in _FINER or family not in ("mass", "volume") or base_high <= base_low:
        if target in ("g", "ml", "kg", "l"):
            return low, base_high / unit_family(target)[1], target
        return low, _snap(base_high / unit_family(target)[1], target), target
    if (found := _shared(base_low, base_high, target)) is not None:
        return found
    metric = "g" if family == "mass" else "ml"
    return base_low, base_high, metric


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
    if family in ("mass", "volume"):
        return _metric(amount, family, 1)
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
