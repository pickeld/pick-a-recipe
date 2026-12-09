"""Audit of metric <-> US conversion (PAR-077 step 5).

Convention under test (documented in docs/plans/par-077-5-units-audit.md): the
FDA label measures, with every unit built from the one below it. A US spoon
or cup is the metric one rounded the way a label rounds it, so Israeli
recipes (cup = 240 ml) and US labels agree.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitchen import export_units  # noqa: E402
from kitchen.convert import convert_amount, from_base, to_base  # noqa: E402
from kitchen.quantities import Quantity, format_decimal, format_quantity  # noqa: E402
from kitchen.recipes import _scaled_ingredient  # noqa: E402
from units import canonicalize_unit, unit_family  # noqa: E402

CUSTOMARY = {  # real US customary sizes; the convention may differ by at most 2.5%
    "tsp": 4.92892, "tbsp": 14.7868, "cup": 236.588, "fl oz": 29.5735, "pint": 473.176,
    "quart": 946.353, "gallon": 3785.41, "oz": 28.3495, "lb": 453.592,
}
FDA = {"tsp": 5, "tbsp": 15, "cup": 240, "fl oz": 30, "pint": 480, "quart": 960, "gallon": 3840,
       "oz": 28.35, "lb": 453.6}


def shown(amount, unit, system):
    """The recipe page's text for an amount: what a cook reads."""
    value, out_unit = convert_amount(amount, unit, system)
    return f"{format_quantity(Quantity(value), out_unit)} {out_unit}"


# 1. constants -------------------------------------------------------------

@pytest.mark.parametrize("unit", FDA)
def test_constants_follow_the_label_convention(unit):
    assert unit_family(unit)[1] == FDA[unit]


@pytest.mark.parametrize("unit", FDA)
def test_constants_stay_within_2_5_percent_of_customary(unit):
    assert abs(unit_family(unit)[1] / CUSTOMARY[unit] - 1) <= 0.025


def test_every_unit_is_built_from_the_one_below():
    size = lambda u: unit_family(u)[1]  # noqa: E731
    assert size("tbsp") == 3 * size("tsp")
    assert size("cup") == 16 * size("tbsp") == 8 * size("fl oz")
    assert size("pint") == 2 * size("cup")
    assert size("quart") == 2 * size("pint")
    assert size("gallon") == 4 * size("quart")
    assert size("lb") == pytest.approx(16 * size("oz"))


@pytest.mark.parametrize("alias, canonical", [("pints", "pint"), ("Quarts", "quart"), ("gallons", "gallon")])
def test_plural_us_units_are_known(alias, canonical):
    assert canonicalize_unit(alias) == canonical
    assert unit_family(alias)[0] == "volume"


# 2. round trip ------------------------------------------------------------

def half_step(value, unit):
    """Largest error, in the shown unit, that the display may introduce."""
    if unit in ("g", "ml"):  # format_decimal: nearest 5 from 100, whole from 10, then tenths
        return 2.5 if value >= 100 else 0.5 if value >= 10 else 0.05 if value >= 1 else 0.005
    if unit in ("kg", "l"):
        return 0.005
    if unit == "oz":
        return 0.0625 if value < 1 else 0.125 if value < 8 else 0.25
    return {"tsp": 0.125, "tbsp": 0.25, "cup": 0.125, "lb": 0.125,
            "fl oz": 0, "pint": 0, "quart": 0, "gallon": 0}[unit]  # written in US units: kept as is


def bound(value, unit):
    """``half_step`` in grams or millilitres; pounds also allow the 3% they are matched to."""
    size = unit_family(unit)[1]
    err = half_step(value, unit) * size
    return max(err, 0.03 * value * size) if unit == "lb" else err


AMOUNTS = (0.25, 0.5, 1, 1.5, 2, 3, 4.5, 7, 12, 25, 40, 100, 250, 333, 500, 750, 999, 1000, 2500)
METRIC_UNITS = ("g", "kg", "ml", "l")


@pytest.mark.parametrize("unit", METRIC_UNITS)
@pytest.mark.parametrize("amount", AMOUNTS)
def test_metric_to_us_to_metric(unit, amount):
    base = amount * unit_family(unit)[1]
    us_amount, us_unit = convert_amount(amount, unit, "us")
    back, back_unit = convert_amount(us_amount, us_unit, "metric")
    back_base = back * unit_family(back_unit)[1]
    tolerance = bound(us_amount, us_unit) + (2.5 if base >= 100 else 0.5)
    if us_unit in ("g", "ml"):  # spoons-and-small-masses fall-through stay in the same unit
        tolerance = 0.5
    assert abs(back_base - base) <= tolerance + 1e-6, (amount, unit, us_amount, us_unit, back_base)
    assert us_amount > 0


@pytest.mark.parametrize("unit", ("oz", "lb", "cup", "fl oz", "pint", "quart", "gallon", "tsp", "tbsp"))
def test_us_to_metric_to_us_keeps_the_amount(unit):
    for amount in (0.5, 1, 2, 4):
        ml, metric_unit = convert_amount(amount, unit, "metric")
        base = ml * unit_family(metric_unit)[1]
        assert base == pytest.approx(amount * unit_family(unit)[1], rel=1e-9) or unit in ("tsp", "tbsp")


def test_a_pint_is_two_cups():
    assert convert_amount(1, "pint", "metric") == (480, "ml")
    assert convert_amount(1, "quart", "metric") == (960, "ml")
    assert convert_amount(1, "gallon", "metric") == (3.84, "l")


# 3. scaling commutes ------------------------------------------------------

@pytest.mark.parametrize("system", ("metric", "us"))
@pytest.mark.parametrize("unit", ("g", "kg", "ml", "l", "cup", "oz", "lb", "fl oz", "pint"))
@pytest.mark.parametrize("amount", (1, 2.5, 120, 450, 1500))
@pytest.mark.parametrize("factor", (0.5, 1.5, 2, 3))
def test_scale_then_convert_equals_convert_then_scale(system, unit, amount, factor):
    size = unit_family(unit)[1]
    a_amount, a_unit = convert_amount(amount * factor, unit, system)
    b_amount, b_unit = convert_amount(amount, unit, system)
    a, b = a_amount * unit_family(a_unit)[1], b_amount * unit_family(b_unit)[1] * factor
    exact = amount * factor * size
    allowance = bound(a_amount, a_unit) + factor * bound(b_amount, b_unit) + 1e-6
    assert abs(a - exact) <= bound(a_amount, a_unit) + 1e-6 or a_unit in ("g", "ml", "kg", "l")
    assert abs(a - b) <= allowance + 0.01 * exact, (a, b)


# 4. readable US output ----------------------------------------------------

@pytest.mark.parametrize(
    "grams, expected",
    [(450, "1 lb"), (453.6, "1 lb"), (454, "1 lb"), (225, "8 oz"), (340, "12 oz"), (100, "3½ oz"),
     (900, "2 lb"), (1000, "2¼ lb"), (14, "½ oz"), (13, "13 g"), (5, "5 g"), (110, "4 oz")],
)
def test_us_mass_reads_like_a_cook_writes_it(grams, expected):
    assert shown(grams, "g", "us") == expected


@pytest.mark.parametrize(
    "ml, expected",
    [(5, "1 tsp"), (2, "½ tsp"), (30, "2 tbsp"), (45, "3 tbsp"), (60, "¼ cup"), (80, "⅓ cup"),
     (90, "6 tbsp"), (120, "½ cup"), (150, "10 tbsp"), (160, "⅔ cup"), (180, "¾ cup"),
     (210, "14 tbsp"), (240, "1 cup"), (355, "1½ cup"), (480, "2 cup"), (960, "4 cup")],
)
def test_us_volume_never_uses_eighths_of_a_cup(ml, expected):
    assert shown(ml, "ml", "us") == expected


def test_us_output_has_no_unnatural_fractions():
    for base in range(14, 4000, 7):
        for unit in ("g", "ml"):
            text = shown(base, unit, "us")
            us_unit = text.rsplit(" ", 1)[1]
            if us_unit == "cup":
                assert not any(g in text for g in "⅜⅝⅞"), (base, text)
            assert not (us_unit == "oz" and text.startswith("15")), (base, text)
            assert not (us_unit == "oz" and text.split()[0] in ("16", "16½")), (base, text)


# 5. readable metric output ------------------------------------------------

@pytest.mark.parametrize(
    "amount, unit, expected",
    [(1, "cup", "240 ml"), (4, "cup", "960 ml"), (4.5, "cup", "1.08 l"), (2, "lb", "905 g"),
     (2.2, "lb", "1 kg"), (4.2, "cup", "1.01 l"), (1, "oz", "28 g"), (0.25, "oz", "7.1 g"), (1, "gallon", "3.84 l")],
)
def test_metric_output(amount, unit, expected):
    assert shown(amount, unit, "metric") == expected


def test_metric_never_shows_1000_of_the_small_unit():
    for ml in range(990, 1010):
        for unit in ("ml", "g"):
            assert not shown(ml, unit, "metric").startswith("1000 "), ml


def test_metric_rounding_error_is_bounded_and_never_zero():
    for tenth in range(1, 40000):
        value = tenth / 10
        text = format_decimal(value)
        assert float(text) > 0, value
        err = abs(float(text) - value) / value
        if value >= 100:
            assert err <= 0.025 + 1e-9, (value, text)
        elif value >= 1:
            assert err <= 0.05 + 1e-9, (value, text)
    assert float(format_decimal(0.004)) > 0


# 6. ranges, original units, Hebrew ---------------------------------------

def _row(quantity, unit, high=None):
    return {"id": 1, "position": 1, "section": "", "food": "x", "quantity": str(quantity) if high is None else f"{quantity}-{high}", "unit": unit,
            "notes": "", "raw": "", "optional": 0, "scalable": 1, "quantity_value": quantity,
            "quantity_max": high}


@pytest.mark.parametrize(
    "low, high, unit, system, text",
    [(3, 5, "cup", "metric", "720–1200 ml"), (1, 5, "cup", "metric", "240–1200 ml"),
     (400, 600, "g", "us", "14–21 oz"), (240, 960, "ml", "us", "1–4 cup"),
     (2, 3, "tbsp", "metric", "2-3 tbsp"), (2, 3, "cup", "us", "2-3 cup")],
)
def test_ranges_convert_both_ends_into_one_unit(low, high, unit, system, text):
    out = _scaled_ingredient(_row(low, unit, high), 1, system)
    assert f"{out['display_quantity']} {out['display_unit']}" == text


def test_target_system_units_and_spoons_stay_as_written():
    for unit in ("oz", "lb", "cup", "fl oz", "pint", "quart", "gallon", "tsp", "tbsp"):
        assert convert_amount(2, unit, "us") == (2, canonicalize_unit(unit))
    assert convert_amount(2, "tsp", "metric") == (2, "tsp")
    for unit in ("piece", "clove", "pinch", "can", "", "קורט"):
        assert convert_amount(2, unit, "us") == (2, unit if unit != "piece" else unit)
        assert convert_amount(2, unit, "metric") == (2, unit)


@pytest.mark.parametrize(
    "hebrew, english",
    [("כוס", "cup"), ("כוסות", "cups"), ("כף", "tbsp"), ("כפית", "tsp"), ("גרם", "g"), ('ק"ג', "kg"),
     ('מ"ל', "ml"), ("ליטר", "l")],
)
@pytest.mark.parametrize("system", ("metric", "us"))
@pytest.mark.parametrize("amount", (0.5, 2, 250))
def test_hebrew_units_behave_like_english(hebrew, english, system, amount):
    assert convert_amount(amount, hebrew, system) == convert_amount(amount, english, system)


# 7. one function for every path ------------------------------------------

@pytest.mark.parametrize("system", ("metric", "us"))
@pytest.mark.parametrize("amount, unit", [(2, "cup"), (450, "g"), (1, "lb"), (700, "ml"), (3, "oz"), (1, "pint")])
def test_recipe_page_matches_convert_amount(system, amount, unit):
    value, out_unit = convert_amount(amount, unit, system)
    out = _scaled_ingredient(_row(amount, unit), 1, system)
    assert (out["amount"], out["display_unit"]) == (value, out_unit)
    assert out["display_quantity"] == format_quantity(Quantity(value), out_unit)


@pytest.mark.parametrize("amount, unit", [(2, "cup"), (450, "g"), (1, "lb"), (700, "ml"), (3, "oz"), (1, "pint"),
                                          (1500, "g"), (999, "ml")])
def test_shopping_list_matches_metric_page(amount, unit):
    page = convert_amount(amount, unit, "metric")
    base = from_base(*to_base(amount, unit))
    assert page[1] == base[1] and page[0] == pytest.approx(base[0])


@pytest.mark.parametrize("system", ("metric", "us"))
@pytest.mark.parametrize("amount, unit", [(2, "cup"), (450, "g"), (1, "lb"), (700, "ml"), (3, "oz")])
def test_export_matches_recipe_page(system, amount, unit):
    page = _scaled_ingredient(_row(amount, unit), 1, system)
    out = export_units.schema_export_copy(
        {"recipeIngredients": [{"food": "x", "quantity": str(amount), "unit": unit, "raw": f"{amount} {unit} x"}]},
        system,
    )["recipeIngredients"][0]
    assert out["unit"] == page["display_unit"]
    assert float(out["quantity"]) == pytest.approx(
        float(format_quantity(Quantity(page["amount"]), page["display_unit"]).replace(",", ".")
              if page["display_unit"] in ("g", "ml") else page["amount"]), rel=0.006)
