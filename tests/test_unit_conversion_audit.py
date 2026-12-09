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


def read_back(text):
    """The number and unit a cook reads off a page string like "1½ cup" or "14 g"."""
    from kitchen.quantities import parse_quantity

    number, unit = text.rsplit(" ", 1)
    return parse_quantity(number.replace(",", ".")).value, unit


def formatted(amount, unit, system):
    return shown(amount, unit, system)


@pytest.mark.parametrize("unit", METRIC_UNITS)
@pytest.mark.parametrize("amount", AMOUNTS)
def test_metric_to_us_to_metric_on_formatted_text(unit, amount):
    """What the page shows in US units, converted again, lands near the source."""
    base = amount * unit_family(unit)[1]
    us_amount, us_unit = read_back(formatted(amount, unit, "us"))
    back_amount, back_unit = read_back(formatted(us_amount, us_unit, "metric"))
    back_base = back_amount * unit_family(back_unit)[1]
    us_bound = bound(us_amount, us_unit) if us_unit not in ("g", "ml") else 0.5
    tolerance = us_bound + 0.025 * base + 0.5  # the US step plus the metric display rounding (2.5%)
    assert abs(back_base - base) <= tolerance, (amount, unit, us_amount, us_unit, back_base)
    assert us_amount > 0


US_AMOUNTS = (0.125, 0.25, 0.5, 1, 1.5, 2, 3, 4, 6, 8, 12, 16)


@pytest.mark.parametrize("unit", ("oz", "lb", "cup", "fl oz", "pint", "quart", "gallon", "tsp", "tbsp"))
@pytest.mark.parametrize("amount", US_AMOUNTS)
def test_us_to_metric_to_us_on_formatted_text(unit, amount):
    """The metric page text, converted back to US, reads within the stated bound of the original."""
    base = amount * unit_family(unit)[1]
    metric_amount, metric_unit = read_back(formatted(amount, unit, "metric"))
    metric_base = metric_amount * unit_family(metric_unit)[1]
    assert abs(metric_base - base) <= 0.025 * base + 0.5, (amount, unit, metric_amount, metric_unit)
    if unit in ("tsp", "tbsp"):  # spoons stay spoons
        assert (metric_amount, metric_unit) == (amount, unit)
        return
    us_amount, us_unit = read_back(formatted(metric_amount, metric_unit, "us"))
    us_base = us_amount * unit_family(us_unit)[1]
    # Metric rounding (2.5% of the amount) plus the US step of the unit it lands in.
    tolerance = 0.025 * base + (bound(us_amount, us_unit) if us_unit not in ("g", "ml") else 0.5)
    assert abs(us_base - base) <= tolerance + 1e-6, (amount, unit, us_amount, us_unit)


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
            assert text.split()[0] not in ("16", "15¾", "15⅞") or us_unit != "oz", (base, text)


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


# 8. ranges keep their ends apart ------------------------------------------

from kitchen.convert import convert_range  # noqa: E402
from kitchen.quantities import format_amount, plain_number  # noqa: E402


def shown_range(low, high, unit, system):
    out = _scaled_ingredient(_row(low, unit, high), 1, system)
    return f"{out['display_quantity']} {out['display_unit']}".replace("-", "–")


def exported(low, high, unit, system):
    row = {"food": "x", "quantity": f"{low}-{high}", "unit": unit, "raw": f"{low}-{high} {unit} x"}
    out = export_units.schema_export_copy({"recipeIngredients": [row]}, system)["recipeIngredients"][0]
    return f"{out['quantity']} {out['unit']}"


@pytest.mark.parametrize(
    "low, high, unit, page",
    [(450, 500, "g", "16–17½ oz"), (60, 68, "ml", "4–4½ tbsp"), (450, 460, "g", "450–460 g"),
     (10, 11, "g", "10–11 g")],
)
def test_a_range_never_collapses_to_equal_ends(low, high, unit, page):
    assert shown_range(low, high, unit, "us") == page
    lo, hi = page.rsplit(" ", 1)[0].split("–")
    assert lo != hi


@pytest.mark.parametrize("low, high, unit", [(450, 500, "g"), (60, 68, "ml"), (450, 460, "g"), (200, 250, "ml")])
def test_a_range_export_matches_the_page(low, high, unit):
    page = shown_range(low, high, unit, "us")
    out = exported(low, high, unit, "us")
    out_low, out_high = out.rsplit(" ", 1)[0].split("-")
    assert out.rsplit(" ", 1)[1] == page.rsplit(" ", 1)[1]
    assert out_low != out_high
    from kitchen.quantities import parse_quantity

    page_low, page_high = (parse_quantity(x).value for x in page.rsplit(" ", 1)[0].split("–"))
    assert (float(out_low), float(out_high)) == pytest.approx((page_low, page_high), rel=1e-3)


def test_a_range_that_was_one_number_stays_one_number():
    low, high, _ = convert_range(2, 2, "cup", "metric")
    assert low == high
    low, high, _ = convert_range(450, 450, "g", "us")
    assert low == high


def test_a_shared_coarse_unit_is_kept_when_both_ends_are_close():
    assert convert_range(240, 480, "ml", "us") == (1, 2, "cup")
    assert convert_range(450, 900, "g", "us") == (1, 2, "lb")


# 9. export writes what the page shows -------------------------------------

@pytest.mark.parametrize("ml, glyph, decimal", [(80, "⅓", 0.3333), (160, "⅔", 0.6667), (82.4, "⅓", 0.3333)])
def test_export_keeps_a_third_a_third(ml, glyph, decimal):
    assert shown(ml, "ml", "us") == f"{glyph} cup"
    out = export_units.schema_export_copy(
        {"recipeIngredients": [{"food": "x", "quantity": str(ml), "unit": "ml", "raw": f"{ml} ml x"}]}, "us"
    )["recipeIngredients"][0]
    assert out["unit"] == "cup"
    assert float(out["quantity"]) == pytest.approx(decimal, abs=1e-4)


def test_a_tiny_amount_is_never_zero_on_the_page_or_in_the_export():
    assert shown(0.000004, "kg", "metric") == "0.004 g"
    assert shown(0.0000004, "g", "metric") == "0.0000004 g"
    assert plain_number(4e-7) == "0.0000004"
    assert format_amount(0.0000004, "g") == "0.0000004"
    assert format_amount(0.0000004, "kg") == "0.0000004"
    out = export_units.schema_export_copy(
        {"recipeIngredients": [{"food": "x", "quantity": "0.000004", "unit": "kg", "raw": "0.000004 kg x"}]}, "metric"
    )["recipeIngredients"][0]
    assert (out["quantity"], out["unit"]) == ("0.004", "g")


@pytest.mark.parametrize("amount", (0.000004, 0.003, 0.4, 0.5, 6.4))
def test_export_value_equals_the_page_value(amount):
    page = shown(amount, "g", "metric")
    out = export_units.schema_export_copy(
        {"recipeIngredients": [{"food": "x", "quantity": str(amount), "unit": "g", "raw": f"{amount} g x"}]}, "metric"
    )["recipeIngredients"][0]
    if out["unit"] == "g" and float(out["quantity"]) != amount:
        assert float(out["quantity"]) == pytest.approx(float(page.split()[0]))


# 10. tiny volumes ---------------------------------------------------------

@pytest.mark.parametrize("ml, expected", [(0.3, "0.3 ml"), (0.31, "0.31 ml"), (0.32, "⅛ tsp"), (0.625, "⅛ tsp")])
def test_below_half_the_smallest_spoon_stays_in_ml(ml, expected):
    assert shown(ml, "ml", "us") == expected


# 11. shopping keeps the sum exact -----------------------------------------

def test_a_mixed_unit_sum_keeps_full_precision(tmp_path, monkeypatch):
    from kitchen import db, images, shopping

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "t.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    list_id = shopping.default_list_id()
    item = shopping.add_item(list_id, food="flour", quantity="500", unit="g")
    shopping.add_item(list_id, food="flour", quantity="0.4976", unit="kg")
    with db.connect() as conn:
        row = conn.execute("SELECT quantity_value, unit FROM shopping_items WHERE id = ?", (item,)).fetchone()
    base = row["quantity_value"] * unit_family(row["unit"])[1]
    assert base == pytest.approx(997.6, abs=1e-9)
    shopping.add_item(list_id, food="flour", quantity="2.4", unit="g")
    with db.connect() as conn:
        row = conn.execute("SELECT quantity_value, unit FROM shopping_items WHERE id = ?", (item,)).fetchone()
    assert row["quantity_value"] * unit_family(row["unit"])[1] == pytest.approx(1000.0, abs=1e-9)
    assert (row["unit"], format_amount(row["quantity_value"], row["unit"])) == ("kg", "1")


# 12. nutrition weighs the app's gallon ------------------------------------

def test_a_gallon_of_water_weighs_3840_g_in_nutrition():
    from units import quantity_to_grams

    assert quantity_to_grams("1", "gallon", density_g_per_ml=1.0) == pytest.approx(3840)
    assert quantity_to_grams("1", "cup", density_g_per_ml=1.0) == pytest.approx(240)


@pytest.mark.parametrize("low, high, shown", [
    (451, 452, "451–452"), (450, 500, "450–500"), (1200, 1210, "1200–1210"), (3.04, 3.06, "3–3.1"),
])
def test_display_rounding_never_collapses_a_metric_range(low, high, shown):
    from kitchen.quantities import Quantity, format_quantity

    assert format_quantity(Quantity(low, high), "g") == shown


def test_an_exported_metric_range_keeps_both_ends():
    from kitchen import export_units

    converted = export_units._convert("1-1.01", "lb", "1-1.01 lb", "metric")
    assert (converted.low, converted.high) == (455, 460)
    tight = export_units._convert("16-16.1", "oz", "16-16.1 oz", "metric")
    assert tight.high is not None and tight.high > tight.low
