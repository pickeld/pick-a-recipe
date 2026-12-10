"""The grounding call: tools bound to the prompted row, values from the lookups, retries, imports, approval."""

import copy
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_providers  # noqa: E402
import chef_tools  # noqa: E402
import ingredient_grounding as grounding  # noqa: E402
import llm_resilience  # noqa: E402
import nutrition  # noqa: E402
from ai_providers import AiProvider, AiSession, DeadlineExceeded, _ToolLog  # noqa: E402
from ingredient_grounding import MAX_GROUNDED, ground_ingredients  # noqa: E402
from kitchen import db, images, importers, recipes  # noqa: E402

ZERO = {"kcal": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "fiber_g": 0, "sugar_g": 0,
        "sodium_mg": 0, "cholesterol_mg": 0}
CHEESE = {"kcal": 300, "protein_g": 20, "fat_g": 25, "carbs_g": 2, "fiber_g": 0,
          "sugar_g": 1, "sodium_mg": 600, "cholesterol_mg": 90}


def fact(index, **changes):
    """A table claim for 200 g; its per_100g is the model's, which a table claim never uses."""
    out = {"index": index, "amount": 200, "amount_max": 0, "unit": "g", "grams": 200,
           "grams_basis": "stated", "food_en": "flour", "per_100g": dict(ZERO),
           "nutrition_source": "table"}
    out.update(changes)
    return out


def estimate(index, **changes):
    return fact(index, **{"unit": "none", "food_en": "cheese", "nutrition_source": "estimate",
                          "per_100g": CHEESE, "grams_basis": "estimated", **changes})


def lookup(index, food):
    return ("lookup_food_nutrition", {"index": index, "food": food})


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No test here reaches Open Food Facts."""
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    nutrition._off_cache.clear()


def _recipe():
    return {
        "servings": 4,
        "recipeIngredients": [
            {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g flour", "section": ""},
            {"food": "כבינה", "quantity": "200", "unit": "", "notes": "", "raw": "200 כבינה", "section": ""},
            {"food": "", "quantity": "", "unit": "", "notes": "", "raw": "", "section": ""},
        ],
    }


class ToolSession:
    """A session whose tool turn runs scripted calls through the real handlers and _ToolLog."""

    def __init__(self, answers, calls=(lookup(0, "flour"), lookup(1, "unobtainium paste"))):
        self.calls = list(calls)
        self.complete_json = Mock(side_effect=answers if isinstance(answers, list) else [answers])
        self.run_kwargs = {}
        self.records = []

    def run_tools(self, system, user, tools, handlers, **kwargs):
        self.run_kwargs = {**kwargs, "tools": tools}
        log = _ToolLog(handlers, kwargs["max_calls"])
        for name, args in self.calls:
            log.execute(name, args)
        self.records = log.finish()
        return self.records

    def payload(self):
        return json.loads(self.complete_json.call_args.args[1])


def _answer(*facts):
    return json.dumps({"facts": list(facts)})


# ===== Tools bound to the prompted row =====

def test_the_grounding_tools_take_an_index_and_the_yield_tools_do_not():
    for tool in chef_tools.GROUNDING_TOOLS:
        assert tool["input_schema"]["required"][0] == "index"
        assert tool["input_schema"]["properties"]["index"]["type"] == "integer"
    assert all("index" not in t["input_schema"]["properties"] for t in chef_tools.CHEF_TOOLS)
    session = ToolSession(_answer())
    ground_ingredients(_recipe(), session)
    assert session.run_kwargs["tools"] is chef_tools.GROUNDING_TOOLS


def test_a_table_claim_takes_the_lookups_values_not_the_models():
    """The flour lookup returned 364 kcal; the model's 100 is ignored."""
    recipe = _recipe()
    session = ToolSession(_answer(fact(0, per_100g={**ZERO, "kcal": 100})))
    assert ground_ingredients(recipe, session) == 1
    assert recipe["recipeIngredients"][0]["facts"]["per_100g"]["kcal"] == 364
    assert recipe["recipeIngredients"][0]["facts"]["per_100g"]["protein_g"] == 10.3


@pytest.mark.parametrize("claim,calls", [
    (fact(0), [lookup(1, "cheese")]),                                 # cheese was looked up for row 1, not row 0
    (fact(0, nutrition_source="open_food_facts"), [lookup(0, "flour")]),  # the table found it: not relabelled
    (fact(1, unit="none"), [lookup(1, "unobtainium paste")]),         # the lookup found nothing
    (fact(0), []),                                                    # no tool ran
])
def test_a_looked_up_source_needs_a_successful_lookup_of_its_own_row(claim, calls):
    assert ground_ingredients(_recipe(), ToolSession(_answer(claim), calls=calls)) == 0


def test_two_lookups_of_the_same_food_that_disagree_back_nothing():
    run = chef_tools.ToolRun(foods={1: "כבינה"})
    run.found = {1: {"open_food_facts": [{"food_names": {"cheese"}, "per_100g": {"calories": v}} for v in (300, 402)]}}
    claim = fact(1, food_en="cheese", nutrition_source="open_food_facts")
    assert grounding._with_lookup_values(claim, run)["per_100g"] is None


def test_a_lookup_for_a_row_the_table_knows_must_be_for_that_food():
    """Row 0 is flour: a cheese lookup for it is refused, so it can never back the flour claim."""
    session = ToolSession(_answer(fact(0)), calls=[lookup(0, "cheese")])
    assert ground_ingredients(_recipe(), session) == 0
    assert session.records[0]["result"] == {"error": "wrong food for this ingredient", "food": "flour"}
    # Another name the table resolves to flour is the same food.
    recipe = _recipe()
    assert ground_ingredients(recipe, ToolSession(_answer(fact(0)), calls=[lookup(0, "all-purpose flour")])) == 1
    assert recipe["recipeIngredients"][0]["facts"]["per_100g"]["kcal"] == 364


def test_a_row_the_table_does_not_know_takes_the_models_generic_name():
    """"כבינה" is misspelled: the model's "cheese" is looked up, and the claim must name that food."""
    recipe = _recipe()
    claim = fact(1, unit="none", food_en=" Cheese ")
    assert ground_ingredients(recipe, ToolSession(_answer(claim), calls=[lookup(1, "cheese")])) == 1
    assert recipe["recipeIngredients"][1]["facts"]["per_100g"]["kcal"] == 402


@pytest.mark.parametrize("claim,calls", [
    (fact(1, unit="none", food_en="cheddar"), [lookup(1, "cheese")]),   # a food that was not looked up
    (fact(0, food_en="rye flour"), [lookup(0, "flour")]),               # the table's flour, named otherwise
])
def test_a_looked_up_claim_names_the_food_that_was_looked_up(claim, calls):
    assert ground_ingredients(_recipe(), ToolSession(_answer(claim), calls=calls)) == 0


def test_each_lookup_keeps_its_food_with_its_values():
    """Two lookups for row 1 found different foods: the claim takes the one it names."""
    recipe = _recipe()
    calls = [lookup(1, "sugar"), lookup(1, "cheese")]
    assert ground_ingredients(recipe, ToolSession(_answer(fact(1, unit="none", food_en="cheese")), calls=calls)) == 1
    assert recipe["recipeIngredients"][1]["facts"]["per_100g"]["kcal"] == 402


def test_a_long_line_is_bound_by_index_not_by_its_text():
    """The adapter trims text arguments to 120 characters; the index survives."""
    recipe = _recipe()
    recipe["recipeIngredients"][0]["notes"] = "sifted twice, " * 20
    session = ToolSession(_answer(fact(0)))
    assert ground_ingredients(recipe, session) == 1


def test_a_call_for_an_index_that_was_not_prompted_is_refused():
    # Row 2 has no food and is not prompted; "x" and 9 are no rows at all.
    session = ToolSession(_answer(), calls=[lookup(2, "flour"), lookup("x", "flour"), lookup(9, "flour")])
    ground_ingredients(_recipe(), session)
    assert [r["result"] for r in session.records] == [{"error": "unknown index"}] * 3


def test_the_tool_session_is_sized_to_the_recipe_and_given_deadlines(monkeypatch):
    monkeypatch.setattr(grounding.time, "monotonic", lambda: 1000.0)
    session = ToolSession(_answer())
    ground_ingredients(_recipe(), session)
    assert session.run_kwargs["max_calls"] == 4
    assert session.run_kwargs["deadline"] == 1000.0 + grounding.TOOLS_SECONDS
    assert session.complete_json.call_args.kwargs["deadline"] == 1000.0 + grounding.TOTAL_SECONDS


def test_the_lookup_cap_follows_the_ingredient_count_up_to_the_limit():
    foods = ["food " + "x" * (i + 1) for i in range(40)]  # plain words: lookup targets may not hold digits
    recipe = {"recipeIngredients": [{"food": food, "quantity": "1", "unit": "g"} for food in foods]}
    session = ToolSession(_answer(), calls=[lookup(i, food) for i, food in enumerate(foods)])
    ground_ingredients(recipe, session)
    assert sum(1 for r in session.records if r["result"].get("error") == "limit reached") == 40 - MAX_GROUNDED


# ===== The call =====

def test_grounding_never_changes_the_text_and_counts_only_prompted_rows():
    recipe = _recipe()
    before = copy.deepcopy(recipe)
    # Index 2 has no food: it is not prompted, so its valid estimate is not attached or counted.
    session = ToolSession(_answer(fact(0), fact(1, grams=-1), estimate(2)))
    assert ground_ingredients(recipe, session) == 1
    assert recipe["recipeIngredients"][0]["facts"]["grams"] == 200
    assert "facts" not in recipe["recipeIngredients"][1] and "facts" not in recipe["recipeIngredients"][2]
    for new, old in zip(recipe["recipeIngredients"], before["recipeIngredients"]):
        assert {k: v for k, v in new.items() if k != "facts"} == old


def test_failing_tools_still_get_the_structured_call():
    session = ToolSession(_answer(estimate(1)))
    session.run_tools = Mock(side_effect=RuntimeError("no tools"))
    assert ground_ingredients(_recipe(), session) == 1
    assert session.payload()["tool_results"] == []


def test_the_prompts_bind_every_call_and_claim_to_the_index():
    tools, answer = grounding.get_grounding_prompt(with_tools=True), grounding.get_grounding_prompt()
    assert "no unit was written, even when an amount was" in tools and "top of it" in tools
    assert "index" in grounding.TOOLS_ADDENDUM and "taken from" in answer


# ===== Retries and errors =====

def test_the_retry_note_names_only_schema_fields_never_model_text():
    secret = "SECRET-MODEL-TEXT"
    bad = json.dumps({"facts": [fact(0), {**fact(1), "grams": secret, secret: 1},
                                {**fact(0), "per_100g": {**ZERO, "kcal": secret}}]})
    session = ToolSession([bad, _answer(fact(0))])
    assert ground_ingredients(_recipe(), session) == 1
    assert session.complete_json.call_count == 2
    note = session.payload()["previous_attempt_error"]
    assert "facts[1].grams: wrong type" in note and "facts[1]: not in the schema" in note
    assert "facts[2].per_100g.kcal: wrong type" in note
    assert secret not in note


def test_the_retry_note_never_names_a_path_the_schema_does_not_have():
    """Model keys that are field names at another level: kcal on a fact, grams in per_100g."""
    bad = json.dumps({"facts": [{**fact(0), "kcal": 1}, {**fact(1), "per_100g": {**ZERO, "grams": 1}}]})
    session = ToolSession([bad, _answer(fact(0))])
    ground_ingredients(_recipe(), session)
    note = session.payload()["previous_attempt_error"]
    assert note == ("The answer did not match the schema (facts[0]: not in the schema; "
                    "facts[1].per_100g: not in the schema). Return JSON that matches it exactly.")


@pytest.mark.parametrize("answer", ["not json SECRET", '{"facts": "x"}', '{"SECRET": []}'])
def test_two_malformed_answers_leave_the_recipe_alone(answer):
    session = ToolSession([answer, answer])
    recipe = _recipe()
    before = copy.deepcopy(recipe)
    assert ground_ingredients(recipe, session) == 0
    assert session.complete_json.call_count == 2 and recipe == before
    assert "SECRET" not in session.payload()["previous_attempt_error"]


@pytest.mark.parametrize("error", [RuntimeError("provider down"), DeadlineExceeded("deadline passed")])
def test_a_provider_error_or_the_deadline_is_not_retried(error):
    session = ToolSession(error)
    assert ground_ingredients(_recipe(), session) == 0
    assert session.complete_json.call_count == 1


def test_an_answer_after_the_deadline_is_a_failed_grounding(monkeypatch):
    """A real session: the tool turn asks for nothing, the structured answer comes at 140 s of 90."""
    now = [0.0]
    for module in (ai_providers, llm_resilience, grounding):
        monkeypatch.setattr(module.time, "monotonic", lambda: now[0])

    def create(**kwargs):
        if "tools" in kwargs:
            return SimpleNamespace(output=[])
        now[0] = 140.0
        return SimpleNamespace(output_text=_answer(estimate(1)))

    client = SimpleNamespace(responses=SimpleNamespace(create=create), with_options=lambda **_: client)
    session = AiSession(AiProvider(id="p", name="P", api_type=ai_providers.OPENAI, api_key="k", model="m"), "m")
    session._client = client
    recipe = _recipe()
    assert ground_ingredients(recipe, session) == 0
    assert "facts" not in recipe["recipeIngredients"][1]


# ===== Imports =====

def test_an_imported_extraction_is_grounded_and_its_facts_are_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    schema = importers.clean_schema({**_recipe(), "name": "Cake", "recipeInstructions": ["Mix."]})
    importers._grounded(schema, ToolSession(_answer(fact(0))))
    assert schema["recipeIngredients"][0]["facts"]["grams"] == 200
    recipe_id = recipes.save_from_schema(schema, trusted_facts=True)
    assert recipes.get_recipe(recipe_id)["nutrition"]["breakdown"][0]["source"] == "table"


# ===== Chef: extraction and approval =====

def _chef(session):
    from chef import Chef

    chef = Chef(source_url="https://example.com", description="", transcription="")
    chef.session = session
    return chef


def _grounded_recipe(servings=4, rows=None, answer=None, calls=(lookup(0, "flour"),)):
    from chef import postprocess_recipe

    recipe = postprocess_recipe({
        "name": "Cake", "servings": servings,
        "recipeIngredients": rows or [{"food": "flour", "quantity": "800", "unit": "g", "notes": "", "raw": "800 g flour"}],
        "recipeInstructions": [{"text": "Mix."}],
    }, "https://example.com/cake")
    # 800 g of flour at an estimated 100 kcal per 100 g: 800 kcal for the recipe.
    answer = answer or _answer(estimate(0, amount=800, grams=800, unit="g", grams_basis="stated",
                                        per_100g={**CHEESE, "kcal": 100}))
    return _chef(ToolSession(answer, calls=calls))._ground_ingredients(recipe)


def test_grounded_nutrition_survives_an_approval_edit():
    from chef import apply_confirmed_recipe

    recipe = _grounded_recipe()
    assert recipe["nutrition"]["calories"] == "200 kcal"
    # The browser sends the rows back as it showed them, and may add keys of its own.
    rows = [{**r, "facts": fact(0, grams=1, amount=1)} for r in recipe["recipeIngredients"]]
    for patch in ({"name": "Better cake"}, {"name": "Better cake", "recipeIngredients": rows}):
        approved = apply_confirmed_recipe(recipe, patch)
        assert approved["nutrition"]["calories"] == "200 kcal"
        assert approved["recipeIngredients"][0]["facts"]["grams"] == 800


def test_an_edited_line_loses_its_facts_and_a_new_yield_rescales():
    from chef import apply_confirmed_recipe

    recipe = _grounded_recipe()
    assert apply_confirmed_recipe(recipe, {"recipeYield": "8"})["nutrition"]["calories"] == "100 kcal"
    rows = [{**r, "quantity": "400", "raw": ""} for r in recipe["recipeIngredients"]]
    edited = apply_confirmed_recipe(recipe, {"recipeIngredients": rows})
    assert "facts" not in edited["recipeIngredients"][0]
    # Back on the table path: flour is 364 kcal per 100 g, 400 g over 4 servings.
    assert edited["nutrition"]["calories"] == "364 kcal"


def test_removing_one_of_two_identical_lines_keeps_the_others_own_facts():
    """Filling and Frosting both have "1 package sugar", 250 g and 500 g; the Filling row is removed."""
    from chef import apply_confirmed_recipe

    sugar = {"food": "sugar", "quantity": "1", "unit": "package", "notes": ""}
    package = dict(unit="piece", amount=1, food_en="sugar", grams_basis="package")
    recipe = _grounded_recipe(
        rows=[{**sugar, "section": "Filling"}, {**sugar, "section": "Frosting"}],
        answer=_answer(estimate(0, grams=250, **package), estimate(1, grams=500, **package)), calls=[])
    assert [r["facts"]["grams"] for r in recipe["recipeIngredients"]] == [250, 500]
    frosting = [{k: v for k, v in recipe["recipeIngredients"][1].items() if k != "facts"}]
    approved = apply_confirmed_recipe(recipe, {"recipeIngredients": frosting})
    assert [(r["section"], r["facts"]["grams"]) for r in approved["recipeIngredients"]] == [("Frosting", 500)]


@pytest.mark.parametrize("grounding_works", [True, False])
def test_unknown_servings_give_no_per_serving_nutrition_whether_or_not_grounding_works(grounding_works):
    """Servings 0: the extraction's whole-recipe 728 kcal must not stay on as a serving."""
    from chef import apply_confirmed_recipe, postprocess_recipe

    recipe = postprocess_recipe({"name": "Cake", "servings": 0, "recipeInstructions": [{"text": "Mix."}],
                                 "recipeIngredients": _recipe()["recipeIngredients"][:1]}, "https://example.com/c")
    recipe["nutrition"] = {"@type": "NutritionInformation", "calories": "728 kcal"}
    session = ToolSession(_answer(fact(0)) if grounding_works else RuntimeError("down"))
    grounded = _chef(session)._ground_ingredients(recipe)
    assert "nutrition" not in grounded
    assert "nutrition" not in apply_confirmed_recipe(grounded, {"name": "Cake again"})


def test_removing_a_weighed_line_gives_its_unweighed_twin_nothing_on_approval():
    """Filling (250 g) is weighed, the same Frosting line is not; the Filling row is removed."""
    from chef import apply_confirmed_recipe

    sugar = {"food": "sugar", "quantity": "1", "unit": "package", "notes": ""}
    package = dict(unit="piece", amount=1, food_en="sugar", grams_basis="package")
    recipe = _grounded_recipe(rows=[{**sugar, "section": "Filling"}, {**sugar, "section": "Frosting"}],
                              answer=_answer(estimate(0, grams=250, **package)), calls=[])
    assert "facts" not in recipe["recipeIngredients"][1]
    approved = apply_confirmed_recipe(recipe, {"recipeIngredients": recipe["recipeIngredients"][1:]})
    assert [r["section"] for r in approved["recipeIngredients"]] == ["Frosting"]
    assert "facts" not in approved["recipeIngredients"][0]


@pytest.fixture
def off_searches(monkeypatch):
    """Open Food Facts is on; every search that reaches the request budget is recorded and skipped."""
    searched = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", SimpleNamespace(take=lambda: searched.append(1) and False))
    return searched


@pytest.mark.parametrize("servings", [4, 0])
@pytest.mark.parametrize("outcome", ["grounded", "failed", "timed out"])
def test_nutrition_after_grounding_makes_no_open_food_facts_request(off_searches, servings, outcome):
    """Row 1 is unknown to the table: after grounding it is costed from the table only, or not at all."""
    answers = {"grounded": _answer(fact(0)), "failed": RuntimeError("down"),
               "timed out": DeadlineExceeded("deadline passed")}
    recipe = {**_recipe(), "servings": servings}
    recipe["recipeIngredients"][1] = {**recipe["recipeIngredients"][1], "food": "unobtainium paste"}
    session = ToolSession(answers[outcome], calls=[lookup(0, "flour")])
    grounded = _chef(session)._ground_ingredients(recipe)
    assert off_searches == []
    if servings == 0:
        assert "nutrition" not in grounded


def test_grounding_that_fails_leaves_known_servings_extraction_nutrition_alone():
    recipe = _recipe()
    recipe["nutrition"] = {"@type": "NutritionInformation", "calories": "50 kcal"}
    assert _chef(ToolSession(RuntimeError("down")))._ground_ingredients(recipe)["nutrition"]["calories"] == "50 kcal"


def test_a_cached_lookup_never_reaches_a_grounded_recipe_on_approval_or_save(tmp_path, monkeypatch, off_searches):
    """Row 1 has no facts and a cached Open Food Facts entry: preview, approval and storage agree."""
    from chef import apply_confirmed_recipe

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    rows = [{"food": "flour", "quantity": "800", "unit": "g", "notes": "", "raw": "800 g flour"},
            {"food": "unobtainium paste", "quantity": "100", "unit": "g", "notes": "", "raw": "100 g unobtainium paste"}]
    nutrition._off_cache[nutrition._fold_food("unobtainium paste")] = (300, 0, 0, 0, 0, 0, 0, 0)
    try:
        recipe = _grounded_recipe(rows=rows)
        preview = recipe["nutrition"]["calories"]
        approved = apply_confirmed_recipe(recipe, {"name": "Cake again"})
        assert approved["nutrition"]["calories"] == preview == "200 kcal"
        stored = recipes.get_recipe(recipes.save_from_schema(approved, trusted_facts=True))
        assert stored["nutrition"]["per_serving"]["calories"] == 200
        assert off_searches == []
    finally:
        nutrition._off_cache.clear()


def test_approval_with_unknown_servings_looks_nothing_up(off_searches):
    from chef import apply_confirmed_recipe

    rows = [{"food": "unobtainium paste", "quantity": "100", "unit": "g", "notes": "", "raw": "100 g unobtainium paste"}]
    recipe = {"name": "Cake", "servings": 0, "recipeIngredients": rows, "recipeInstructions": [{"text": "Mix."}]}
    assert "nutrition" not in apply_confirmed_recipe(recipe, {"name": "Cake again"})
    assert off_searches == []


def test_prompt_asks_for_estimates_on_amountless_mains_and_negligible_seasonings():
    from ingredient_grounding import INGREDIENT_FACTS_JSON_SCHEMA, get_grounding_prompt
    for tools in (True, False):
        prompt = get_grounding_prompt(with_tools=tools)
        assert "negligible" in prompt and "main ingredient" in prompt and "realistic amount" in prompt
    assert "negligible" in str(INGREDIENT_FACTS_JSON_SCHEMA)
