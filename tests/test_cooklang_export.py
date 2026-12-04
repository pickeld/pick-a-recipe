"""Cooklang (.cook) export: the file, its escaping, and the endpoint's headers and access."""

import os
import re
import shutil
import subprocess
import sys
import textwrap

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app_harness import result as _result, run as _run  # noqa: E402
from kitchen import db, images  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "fixtures", "cooklang", "shakshuka.cook")


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _export(schema: dict) -> tuple[str, dict]:
    from kitchen.cooklang import recipe_to_cooklang
    from kitchen.recipes import get_recipe, save_from_schema

    data = get_recipe(save_from_schema(schema, source_kind="web"))
    return recipe_to_cooklang(data), data


SHAKSHUKA = {
    "name": "Shakshuka for #2",
    "description": "Eggs poached in a spiced tomato sauce.",
    "recipeYield": "2 servings",
    "prepTime": "PT10M",
    "cookTime": "PT1H5M",
    "url": "https://example.com/shakshuka",
    "keywords": ["Breakfast", "Israeli"],
    "recipeIngredients": [
        {"food": "olive oil", "quantity": "2", "unit": "tbsp", "section": "Sauce"},
        {"food": "onion", "quantity": "1", "notes": "diced", "section": "Sauce"},
        {"food": "crushed tomatoes", "quantity": "1 1/2", "unit": "cup", "section": "Sauce"},
        {"food": "smoked paprika", "quantity": "1/3", "unit": "tsp", "section": "Sauce"},
        {"food": "salt", "quantity": "1", "unit": "pinch", "section": "Sauce"},
        {"food": "eggs", "quantity": "4", "section": "Eggs"},
        {"food": "feta", "quantity": "50-75", "unit": "g", "optional": True, "section": "Eggs"},
        {"food": "parsley", "quantity": "1/4", "unit": "cup", "section": "To serve"},
        {"food": "pita", "quantity": "some", "notes": "warm"},
    ],
    "recipeInstructions": [
        {"@type": "HowToSection", "name": "Sauce", "itemListElement": [
            {"@type": "HowToStep", "text": "Heat the olive oil and fry the onions for 5-7 minutes."},
            {"@type": "HowToStep",
             "text": "Add the crushed tomatoes, smoked paprika and salt; simmer 10 minutes. Stir again with the olive oil."},
        ]},
        {"@type": "HowToSection", "name": "Eggs", "itemListElement": [
            {"@type": "HowToStep", "text": "Crack the eggs into the sauce, cover and cook 1,5 hours (low heat)."},
            {"@type": "HowToStep", "text": "Crumble the feta over the top."},
        ]},
    ],
}


# ===== A spec reader for the subset the exporter writes =====

_COMPONENT = re.compile(r"([@#~])(\?)?([^@#~{}\\\n]*)\{([^{}]*)\}(?:\(([^()]*)\))?")


def _strip_comments(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
        elif text.startswith("--", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif text.startswith("[-", i):
            end = text.find("-]", i + 2)
            i = len(text) if end < 0 else end + 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def read_cooklang(source: str) -> dict:
    """``{metadata, sections: [(name, [step items])]}``, per https://cooklang.org/docs/spec/.

    A step's items are ``("text", str)`` and ``(sigil, name, amount, note, optional)``.
    Fails on a sigil the spec would read as a component that this exporter never writes.
    """
    assert source.startswith("---\n")
    front, body = source[4:].split("\n---\n", 1)
    sections: list[tuple[str | None, list]] = [(None, [])]
    for paragraph in re.split(r"\n\s*\n", body.strip("\n")):
        paragraph = _strip_comments(paragraph).strip()
        if not paragraph:
            continue
        if paragraph.startswith("="):
            sections.append((paragraph.strip("= ") or None, []))
            continue
        assert not paragraph.startswith(">"), paragraph
        items: list = []
        text, i = [], 0
        while i < len(paragraph):
            c = paragraph[i]
            if c == "\\" and i + 1 < len(paragraph):
                text.append(paragraph[i + 1])
                i += 2
                continue
            if c in "@#~":
                match = _COMPONENT.match(paragraph, i)
                assert match, f"bare {c!r} would parse as syntax: {paragraph[i:i + 30]!r}"
                if text:
                    items.append(("text", "".join(text)))
                    text = []
                sigil, optional, name, amount, note = match.groups()
                items.append((sigil, name.strip(), amount, note, bool(optional)))
                i = match.end()
                continue
            assert c not in "{}", f"unescaped {c!r} in {paragraph!r}"
            text.append(c)
            i += 1
        if text:
            items.append(("text", "".join(text)))
        sections[-1][1].append(items)
    return {"metadata": yaml.safe_load(front), "sections": [s for s in sections if s[0] or s[1]]}


def _ingredients(parsed: dict) -> list[tuple]:
    return [item for _, steps in parsed["sections"] for step in steps for item in step if item[0] == "@"]


def _plain(step: list) -> str:
    return "".join(item[1] if item[0] == "text" else item[1] for item in step)


# ===== The file =====

def test_golden_file(kitchen):
    text, _ = _export(SHAKSHUKA)
    with open(GOLDEN, encoding="utf-8") as fh:
        assert text == fh.read()


def test_golden_file_reads_back(kitchen):
    parsed = read_cooklang(_export(SHAKSHUKA)[0])
    assert parsed["metadata"] == {
        "title": "Shakshuka for #2",
        "description": "Eggs poached in a spiced tomato sauce.",
        "servings": 2,
        "source": "https://example.com/shakshuka",
        "tags": ["Breakfast", "Israeli"],
        "prep time": "10m",
        "cook time": "1h5m",
        "locale": "en",
    }
    assert [name for name, _ in parsed["sections"]] == [None, "Sauce", "Eggs"]
    by_name = {i[1]: i for i in _ingredients(parsed) if i[2]}
    assert by_name["olive oil"][2] == "2%tbsp"
    assert by_name["crushed tomatoes"][2] == "1 1/2%cup"
    assert by_name["smoked paprika"][2] == "1/3%tsp"
    assert by_name["salt"][2] == "=1%pinch"  # not scaled with servings
    assert by_name["feta"][2:] == ("50-75%g", None, True)
    assert by_name["onion"][3] == "diced"
    timers = [i[2] for _, steps in parsed["sections"] for s in steps for i in s if i[0] == "~"]
    assert timers == ["5-7%minutes", "10%minutes", "1.5%hours"]
    # The second mention of the oil carries no amount: Cooklang would add it twice.
    oils = [i for i in _ingredients(parsed) if i[1] == "olive oil"]
    assert [o[2] for o in oils] == ["2%tbsp", ""]


def test_every_ingredient_appears_once_with_its_amount(kitchen):
    parsed = read_cooklang(_export(SHAKSHUKA)[0])
    with_amount = [i[1] for i in _ingredients(parsed) if i[2] or i[3]]
    assert sorted(with_amount) == sorted(i["food"] for i in SHAKSHUKA["recipeIngredients"])


def test_unmentioned_ingredients_get_a_first_step(kitchen):
    text, _ = _export(SHAKSHUKA)
    first = read_cooklang(text)["sections"][0]
    assert first[0] is None
    assert _plain(first[1][0]) == "To serve: parsley"
    assert _plain(first[1][1]) == "Ingredients: pita"
    # A non-numeric amount is kept as a note.
    assert ("@", "pita", "", "some, warm", False) in first[1][1]


def test_leftovers_join_the_step_section_of_the_same_name(kitchen):
    schema = {**SHAKSHUKA, "recipeIngredients": SHAKSHUKA["recipeIngredients"] + [
        {"food": "cumin", "quantity": "1", "unit": "tsp", "section": "Sauce"},
    ]}
    sauce = dict(read_cooklang(_export(schema)[0])["sections"])["Sauce"]
    assert _plain(sauce[0]) == "Ingredients: cumin"


def test_multi_word_and_hebrew_names_use_braces(kitchen):
    text, data = _export({
        "name": "שקשוקה",
        "inLanguage": "he",
        "recipeIngredient": ["2 כפות שמן זית", "4 ביצים", "1 בצל"],
        "recipeInstructions": [
            "מחממים את שמן הזית ומטגנים בצל חצי שעה.",
            "מוסיפים ביצים ומבשלים 10 דקות.",
        ],
    })
    assert "@שמן זית{2%tbsp}" in text
    assert "@ביצים{4}" in text and "@בצל{1}" in text
    assert "~{1/2%שעה}" in text and "~{10%דקות}" in text
    parsed = read_cooklang(text)
    assert parsed["metadata"] == {"title": "שקשוקה", "locale": "he"}
    # The article on "הזית" goes with the name, not left behind.
    assert _plain(parsed["sections"][0][1][0]) == "מחממים את שמן זית ומטגנים בצל ."
    assert text.encode("utf-8").decode("utf-8") == text

    from kitchen.cooklang import filename
    assert filename(data) == f"{data['id']}.cook"


@pytest.mark.parametrize("step", [
    "Email me@example.com about step #3 ~ish {or not}.",
    "Whisk -- do not stop -- for a while.",
    "Use a [-shaped] cut, then a ---- line and a trailing backslash \\",
    "= not a section",
    "> not a note",
    "--- not front matter",
    "Path C:\\temp\\@x and 50% off",
])
def test_recipe_text_is_escaped(kitchen, step):
    text, _ = _export({"name": "Escapes", "recipeIngredient": ["1 cup water"],
                       "recipeInstructions": [step]})
    parsed = read_cooklang(text)
    steps = [s for _, ss in parsed["sections"] for s in ss]
    assert [_plain(s) for s in steps[1:]] == [step]
    assert all(item[0] == "text" for item in steps[1])


def test_component_names_drop_syntax_characters(kitchen):
    from kitchen.cooklang import recipe_to_cooklang

    data = {
        "name": "x", "language": "en", "steps": [{"section": "", "text": "Add it.", "ingredient_refs": [0]}],
        "ingredients": [{"position": 0, "section": "", "food": "it {really} @odd -- (yes)%", "unit": "c}up",
                         "amount": 0.5, "amount_max": None, "scalable": True, "optional": False,
                         "notes": "a (b) -- c", "quantity": "1/2"}],
    }
    text = recipe_to_cooklang(data)
    assert "Ingredients: @it really odd - yes{1/2%cup}(a b - c)" in text
    read_cooklang(text)


def test_amounts_stay_readable():
    from kitchen.cooklang import format_number

    assert [format_number(v) for v in (2, 0.5, 1.5, 1 / 3, 0.125, 2.75, 0.3)] == [
        "2", "1/2", "1 1/2", "1/3", "1/8", "2 3/4", "0.3",
    ]


def test_filename_is_ascii():
    from kitchen.cooklang import filename

    assert filename({"id": "abc", "name": "Crêpes & Café: Mom's"}) == "crepes-cafe-mom-s.cook"
    assert filename({"id": "abc", "name": "Pad Thai (spicy!)"}) == "pad-thai-spicy.cook"
    assert filename({"id": "abc", "name": "שקשוקה Shakshuka"}) == "shakshuka.cook"
    assert filename({"id": "a1b2", "name": "שקשוקה"}) == "a1b2.cook"
    assert all(ord(c) < 128 for c in filename({"id": "x", "name": "Crêpes Café"}))


@pytest.mark.skipif(not (os.environ.get("COOK_BIN") or shutil.which("cook")),
                    reason="CookCLI (cooklang-rs) is not installed; set COOK_BIN to run")
def test_reference_parser_reads_the_golden_file():
    """Optional: the reference implementation (CookCLI, cooklang-rs) agrees with the reader above."""
    import json

    cook = os.environ.get("COOK_BIN") or shutil.which("cook")
    out = subprocess.run([cook, "recipe", "read", "-f", "json", GOLDEN], capture_output=True, text=True, check=True)
    parsed = json.loads(out.stdout)
    names = sorted({i["name"] for i in parsed["ingredients"]})
    assert names == sorted(i["food"] for i in SHAKSHUKA["recipeIngredients"])
    assert [s["name"] for s in parsed["sections"]] == [None, "Sauce", "Eggs"]


# ===== The endpoint =====

PASSWORD = "a properly long passphrase"

_SCRIPT = f"""
    import database, passwords
    from app import app
    app.config['TESTING'] = True

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login', json={{'username': username, 'password': {PASSWORD!r}}})
        assert resp.status_code == 200, resp.data
        return client

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('cook', passwords.hash_password({PASSWORD!r}), is_admin=False)
    boss, cook = sign_in('boss'), sign_in('cook')
    anon = app.test_client()

    rid = cook.post('/api/kitchen/recipes', json={{
        'name': 'Lentil soup', 'servings': 4,
        'ingredients': ['200 g red lentils', '1 onion'], 'steps': ['Simmer the red lentils 25 minutes.'],
    }}).get_json()['id']
    he = cook.post('/api/kitchen/recipes', json={{
        'name': 'מרק עדשים', 'servings': 4, 'ingredients': ['200 גרם עדשים'], 'steps': ['מבשלים את העדשים.'],
    }}).get_json()['id']

    out = {{}}
    for who, client in (('anon', anon), ('cook', cook), ('boss', boss)):
        out[who + '_json'] = client.get(f'/api/kitchen/recipes/{{rid}}/export').status_code
        resp = client.get(f'/api/kitchen/recipes/{{rid}}/export.cook')
        out[who + '_cook'] = resp.status_code
    resp = boss.get(f'/api/kitchen/recipes/{{rid}}/export.cook')
    out['type'] = resp.headers.get('Content-Type')
    out['disposition'] = resp.headers.get('Content-Disposition')
    out['body'] = resp.get_data(as_text=True)
    by_slug = boss.get('/api/kitchen/recipes/lentil-soup/export.cook')
    out['by_slug'] = by_slug.status_code
    out['missing_json'] = boss.get('/api/kitchen/recipes/nope/export').status_code
    out['missing_cook'] = boss.get('/api/kitchen/recipes/nope/export.cook').status_code
    resp = boss.get(f'/api/kitchen/recipes/{{he}}/export.cook')
    out['he_disposition'] = resp.headers.get('Content-Disposition')
    out['he_bytes'] = resp.get_data().hex()
    out['he_id'] = he
    emit(**out)
"""


@pytest.fixture(scope="module")
def http():
    return _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE="local", KITCHEN_BACKFILL="false"))


def test_endpoint_has_the_json_exports_access(http):
    assert (http["anon_json"], http["cook_json"], http["boss_json"]) == (401, 200, 200)
    assert (http["anon_cook"], http["cook_cook"], http["boss_cook"]) == (401, 200, 200)
    assert http["missing_json"] == http["missing_cook"] == 404
    assert http["by_slug"] == 200


def test_endpoint_headers(http):
    assert http["type"] == "text/plain; charset=utf-8"
    assert http["disposition"] == 'attachment; filename="lentil-soup.cook"'
    assert "@red lentils{200%g}" in http["body"]
    assert "~{25%minutes}" in http["body"]


def test_endpoint_serves_hebrew_as_utf8(http):
    body = bytes.fromhex(http["he_bytes"]).decode("utf-8")
    assert "title: מרק עדשים" in body
    assert "@עדשים{200%g}" in body
    assert http["he_disposition"] == f'attachment; filename="{http["he_id"]}.cook"'
