"""Per-ingredient facts: the validator and the arithmetic (storage is in test_ingredient_facts_storage.py)."""

import math
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from ingredient_facts import (  # noqa: E402
    PER_100G_BOUNDS,
    PER_100G_KEYS,
    check_fact,
    clean_facts,
    estimate_nutrition,
    fact_columns,
    facts_from_row,
)

FLOUR = {"kcal": 364, "protein_g": 10.3, "fat_g": 1, "carbs_g": 76.3, "fiber_g": 2.7,
         "sugar_g": 0.3, "sodium_mg": 2, "cholesterol_mg": 0}
EMPTY = {k: 0 for k in FLOUR}


def fact(**changes):
    out = {"amount": 200, "amount_max": 0, "unit": "g", "grams": 200, "grams_basis": "stated",
           "food_en": "wheat flour", "per_100g": dict(FLOUR), "nutrition_source": "table"}
    out.update(changes)
    return out


# ===== Validator =====

def test_a_valid_fact_is_kept_as_given():
    got = check_fact({**fact(), "index": 3})
    assert got["grams"] == 200 and got["per_100g"]["kcal"] == 364
    assert set(got) == {"amount", "amount_max", "unit", "grams", "grams_basis", "food_en",
                        "per_100g", "nutrition_source"}


def test_every_food_of_the_local_table_is_a_valid_per_100g():
    """The bounds and relations must not reject what the table itself says."""
    for name, meta in nutrition._FOODS.items():
        per_100g = dict(zip(PER_100G_KEYS, meta["n"]))
        assert check_fact(fact(food_en=name, per_100g=per_100g)), name


def test_an_unknown_enum_value_drops_the_fact():
    for field, value in (("unit", "cups"), ("unit", "G"), ("grams_basis", "guess"), ("nutrition_source", "usda")):
        assert check_fact(fact(**{field: value})) is None


@pytest.mark.parametrize("grams", [-1, 20000.1, 10**400, -10**400, math.inf, math.nan, "200", None, True])
def test_grams_outside_zero_to_20000_or_not_a_number_drop_the_fact(grams):
    assert check_fact(fact(unit="none", grams=grams)) is None


@pytest.mark.parametrize("field", ["amount", "amount_max"])
def test_a_huge_int_is_dropped_not_converted(field):
    assert check_fact(fact(**{field: 10**400})) is None


def test_a_huge_int_in_per_100g_is_dropped_not_converted():
    assert check_fact(fact(per_100g={**FLOUR, "kcal": 10**400})) is None


@pytest.mark.parametrize("key", list(PER_100G_BOUNDS))
def test_each_per_100g_value_is_bounded(key):
    low, high = PER_100G_BOUNDS[key]
    # Sugar and fiber are parts of the carbs: give them room.
    room = {"carbs_g": 100} if key in ("sugar_g", "fiber_g") else {}
    base = {**EMPTY, **room}
    assert check_fact(fact(per_100g={**base, key: low}))
    assert check_fact(fact(per_100g={**base, key: high}))
    for bad in (low - 0.01, high + 0.01, math.nan, "5", None):
        assert check_fact(fact(per_100g={**base, key: bad})) is None, (key, bad)


def test_macros_cannot_exceed_a_hundred_grams_together():
    assert check_fact(fact(per_100g={**EMPTY, "protein_g": 60, "fat_g": 60})) is None
    assert check_fact(fact(per_100g={**EMPTY, "protein_g": 30, "fat_g": 30, "carbs_g": 40}))


def test_sugar_and_fiber_are_parts_of_the_carbs():
    assert check_fact(fact(per_100g={**FLOUR, "carbs_g": 10, "sugar_g": 12})) is None
    assert check_fact(fact(per_100g={**FLOUR, "carbs_g": 10, "fiber_g": 12})) is None
    # Rounding slack: a table that says 10.0 carbs and 10.4 sugar is not wrong.
    assert check_fact(fact(per_100g={**FLOUR, "carbs_g": 10, "sugar_g": 10.4}))


@pytest.mark.parametrize("unit,amount,amount_max,grams,ok", [
    ("g", 200, 0, 200, True),
    ("g", 200, 0, 20, False),
    ("g", 200, 0, 0, False),
    ("kg", 1.5, 0, 1500, True),
    ("kg", 1.5, 0, 1.5, False),
    ("oz", 1, 0, 28, True),
    ("oz", 1, 0, 100, False),
    ("lb", 1, 0, 454, True),
    ("lb", 1, 0, 1000, False),
    # A range is weighed at its larger end.
    ("kg", 2, 3, 3000, True),
    ("kg", 2, 3, 2000, False),
    ("g", 0, 0, 0, True),
    # Volumes and pieces depend on the food: not checked here.
    ("cup", 1, 0, 120, True),
    ("piece", 2, 0, 100, True),
])
def test_a_weight_written_in_the_line_must_agree_with_the_grams(unit, amount, amount_max, grams, ok):
    got = check_fact(fact(unit=unit, amount=amount, amount_max=amount_max, grams=grams,
                          grams_basis="stated" if grams else "unknown"))
    assert bool(got) is ok


def test_a_pinch_weighs_a_few_grams_at_most():
    assert check_fact(fact(unit="pinch", amount=1, grams=0.5, grams_basis="estimated"))
    assert check_fact(fact(unit="pinch", amount=1, grams=200, grams_basis="estimated")) is None


# ===== Index handling =====

def test_clean_facts_keeps_valid_entries_by_index():
    got = clean_facts([{**fact(), "index": 0}, {**fact(grams=5, amount=5), "index": 2}], 3)
    assert set(got) == {0, 2} and got[2]["grams"] == 5


@pytest.mark.parametrize("index", [-1, 3, 1.0, "1", None, True, [0]])
def test_an_index_out_of_range_or_not_an_integer_drops_the_entry(index):
    assert clean_facts([{**fact(), "index": index}], 3) == {}


def test_an_index_given_twice_drops_every_entry_for_it():
    got = clean_facts([{**fact(), "index": 1}, {**fact(grams=9, amount=9), "index": 1}, {**fact(), "index": 0}], 2)
    assert set(got) == {0}


# ===== Storage columns =====

def test_columns_round_trip_through_a_stored_row():
    original = check_fact(fact(amount=2, amount_max=3, unit="cup", grams=480, grams_basis="converted"))
    row = dict(zip(("grams", "grams_basis", "food_en", "per_100g", "nutrition_source", "unit_code",
                    "fact_amount", "fact_amount_max"), fact_columns(original)))
    assert facts_from_row(row) == original


# ===== Arithmetic =====

@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    nutrition._off_cache.clear()


def row(food, facts=None, quantity="", unit=""):
    return {"food": food, "quantity": quantity, "unit": unit, "facts": facts}


def test_the_total_is_grams_times_per_100g(offline):
    got = estimate_nutrition([row("flour", check_fact(fact()))], 4)
    assert got["total"]["calories"] == 728
    assert got["per_serving"]["calories"] == 182
    assert got["coverage"] == 1 and got["matched"] == got["usable"] == 1
    assert got["ingredients"][0]["grams"] == 200 and got["ingredients"][0]["source"] == "table"


def test_per_serving_comes_from_the_unrounded_sum(offline):
    # 1.21 kcal over 8 servings is 0.151 each, which rounds to 0.2; the rounded total 1.2 would give 0.1.
    line = row("x", check_fact(fact(unit="piece", grams=100, per_100g={**EMPTY, "kcal": 1.21}, food_en="x")))
    got = estimate_nutrition([line], 8)
    assert got["total"]["calories"] == 1.2 and got["per_serving"]["calories"] == 0.2


def test_unknown_servings_keep_the_total_and_have_no_per_serving(offline):
    got = estimate_nutrition([row("flour", check_fact(fact()))], None)
    assert got["per_serving"] is None and got["servings"] is None
    assert got["total"]["calories"] == 728
    assert estimate_nutrition([row("flour", check_fact(fact()))], 0)["per_serving"] is None


def test_lines_without_facts_fall_back_to_the_table(offline):
    rows = [row("flour", check_fact(fact())), row("sugar", None, "100", "g"), row("unobtainium", None, "5", "g")]
    got = estimate_nutrition(rows, 2)
    assert got["total"]["calories"] == 728 + 387
    assert got["matched"] == 2 and got["usable"] == 3
    # The unknown food has a weight but no nutrition: it lowers coverage. By weight
    # that is 300/305, by line 2/3; coverage is the lower (PAR-077).
    assert got["coverage"] == pytest.approx(2 / 3, abs=0.001)
    assert [b["matched"] for b in got["ingredients"]] == [True, True, False]


def test_coverage_counts_estimated_weights_and_lines_without_nutrition():
    rows = [
        row("a", check_fact(fact(unit="piece", grams=100, grams_basis="package"))),
        row("b", check_fact(fact(unit="piece", grams=100, grams_basis="estimated", nutrition_source="estimate"))),
        row("c", check_fact(fact(unit="piece", grams=200, nutrition_source="none"))),
    ]
    got = estimate_nutrition(rows, 2)
    assert got["coverage"] == 0.5
    assert (got["looked_up"], got["estimated"], got["matched"], got["usable"]) == (1, 1, 2, 3)


def test_a_zero_gram_line_is_not_counted_as_costed():
    # Salt is "negligible" (PAR-077): it neither adds nutrition nor lowers coverage.
    rows = [row("flour", check_fact(fact())), row("pinch of salt", check_fact(
        fact(amount=1, unit="pinch", grams=0, grams_basis="negligible")))]
    got = estimate_nutrition(rows, 1)
    assert got["coverage"] == 1 and got["total"]["calories"] == 728
    assert (got["matched"], got["looked_up"], got["estimated"], got["usable"]) == (1, 1, 0, 2)
    zero = check_fact(fact(unit="none", grams=0, grams_basis="unknown", nutrition_source="estimate"))
    assert estimate_nutrition([row("a", zero), rows[0]], 1)["estimated"] == 0


def test_a_valid_fact_still_validates_when_read_back():
    raw = fact(amount=0.0055, unit="kg", grams=6.5, grams_basis="stated")
    kept = check_fact(raw)
    assert kept is not None
    assert check_fact({**raw, **{k: kept[k] for k in ("amount", "amount_max", "grams")}}) == kept


def _zero_line(food, basis):
    return row(food, check_fact(fact(unit="none", grams=0, grams_basis=basis, nutrition_source="none")))


def test_unweighed_main_lines_lower_coverage_and_hide_the_number():
    # The PAR-077 curry: one weighed line, five mains the model left at 0 g.
    rows = [row("rice", check_fact(fact(grams=200)))] + [
        _zero_line(f, "unknown") for f in ("chicken", "yogurt", "ghee", "tomato paste", "paratha")]
    got = estimate_nutrition(rows, 4)
    assert got["coverage"] == pytest.approx(1 / 6, abs=0.001) and got["coverage"] < 0.4


def test_negligible_lines_do_not_lower_coverage_but_unknown_ones_do():
    base = [row("rice", check_fact(fact(grams=200)))]
    assert estimate_nutrition(base + [_zero_line("salt", "negligible")], 1)["coverage"] == 1
    assert estimate_nutrition(base + [_zero_line("salt", "unknown")], 1)["coverage"] == 0.5


def test_estimated_mains_count_as_covered():
    rows = [row("rice", check_fact(fact(grams=200))), row("chicken", check_fact(
        fact(unit="none", grams=400, grams_basis="estimated", nutrition_source="estimate"))),
        _zero_line("salt", "negligible")]
    assert estimate_nutrition(rows, 4)["coverage"] == 1


def test_a_table_line_that_is_not_weighed_lowers_the_line_share(offline):
    rows = [row("flour", check_fact(fact())), row("sugar", None, "", "")]
    assert estimate_nutrition(rows, 2)["coverage"] == 0.5


def test_negligible_is_valid_only_at_zero_grams():
    assert check_fact(fact(unit="none", grams=0, grams_basis="negligible", nutrition_source="none"))
    assert check_fact(fact(unit="none", grams=5, grams_basis="negligible", nutrition_source="none")) is None
