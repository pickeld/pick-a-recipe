"""Recipe LLM output schemas, validation, and post-parse guardrails.

Chef used to ask the model for JSON in prose and then json.loads whatever came
back. These models are the contract: structured-output requests on the provider
side, and fail-closed validation on ours.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

# ISO-8601 durations that actually show up on recipes (PT15M, PT1H30M, P1DT2H).
_ISO8601_DURATION = re.compile(
    r"^P(?!$)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?$",
    re.IGNORECASE,
)

_AMOUNT = re.compile(r"[-+]?\d+(?:\.\d+)?")

NUTRITION_BOUNDS: dict[str, tuple[float, float]] = {
    "calories": (0, 5000),
    "proteinContent": (0, 500),
    "fatContent": (0, 500),
    "carbohydrateContent": (0, 1000),
    "fiberContent": (0, 200),
    "sugarContent": (0, 500),
    "sodiumContent": (0, 10_000),
    "cholesterolContent": (0, 2000),
}

SERVINGS_MIN = 1
SERVINGS_MAX = 50


class NotARecipeError(ValueError):
    """The source was not a recipe; Chef must not invent one."""


class WrongLanguageError(ValueError):
    """Chef JSON is not in the configured target language."""


_MIN_LANGUAGE_LETTERS = 20
_MIN_SCRIPT_RATIO = 0.35

_LANG_SCRIPT = {
    "he": "hebrew",
    "iw": "hebrew",
    "hebrew": "hebrew",
    "ar": "arabic",
    "arabic": "arabic",
    "ru": "cyrillic",
    "russian": "cyrillic",
    "en": "latin",
    "english": "latin",
    "de": "latin",
    "german": "latin",
    "fr": "latin",
    "french": "latin",
    "es": "latin",
    "spanish": "latin",
    "it": "latin",
    "italian": "latin",
    "pt": "latin",
    "portuguese": "latin",
    "nl": "latin",
    "dutch": "latin",
    "pl": "latin",
    "polish": "latin",
    "tr": "latin",
    "turkish": "latin",
    "zh": "cjk",
    "chinese": "cjk",
    "ja": "cjk",
    "japanese": "cjk",
    "ko": "cjk",
    "korean": "cjk",
}


def _require_every_property(schema: dict[str, Any]) -> None:
    """Advertise every field as required while validation keeps its defaults."""
    props = schema.get("properties") or {}
    schema["required"] = list(props.keys())
    for value in props.values():
        if isinstance(value, dict):
            value.pop("default", None)


def valid_servings(value: Any) -> int | None:
    """The model's portion count when it is a real integer from 1 to 50, else None (unknown)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= 50 else None


def _servings_or_unknown(value: Any) -> int:
    """A wrong type or an out-of-range count is unknown (0), never coerced (true, "4", 4.0)."""
    return valid_servings(value) or 0


# 0 = unknown. The JSON schema still says integer.
Servings = Annotated[int, BeforeValidator(_servings_or_unknown)]


# A step's start_s is unknown. The extraction schema uses -1 rather than null:
# providers disagree on nullable types in structured output, and every other
# field here is a plain type. Our side turns it into None (valid_start_s).
NO_START = -1

# Upper bound for a start second when the video's length is unknown: 12 hours.
MAX_START_S = 12 * 60 * 60


class HowToStep(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra=_require_every_property)
    text: str
    section: str = ""
    # Second of the source video where this step starts, NO_START when unknown.
    start_s: int = NO_START


class Ingredient(BaseModel):
    # The section default only helps providers that don't enforce the schema
    # (Anthropic tools, OpenAI-compatible backends); every schema still requires it.
    model_config = ConfigDict(extra="forbid", json_schema_extra=_require_every_property)
    food: str
    quantity: str
    unit: str
    notes: str
    raw: str
    section: str = ""


class RecipeExtraction(BaseModel):
    """Structured payload from the recipe-normalization LLM call."""

    # Like Ingredient.section: the defaults on servings and keywords only help
    # providers that don't enforce the schema; every schema still requires them.
    model_config = ConfigDict(extra="forbid", json_schema_extra=_require_every_property)
    is_recipe: bool
    rejection_reason: str
    name: str
    description: str
    datePublished: str
    recipeYield: str
    servings: Servings = 0
    recipeInstructions: list[HowToStep]
    recipeIngredients: list[Ingredient]
    keywords: list[str] = Field(default_factory=list)


class NutritionEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calories: str
    proteinContent: str
    fatContent: str
    carbohydrateContent: str
    fiberContent: str
    sugarContent: str
    sodiumContent: str
    cholesterolContent: str


class YieldNutritionEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    servings: Servings
    recipeYield: str
    prepTime: str
    cookTime: str
    totalTime: str
    nutrition: NutritionEstimate


class VisualTextExtraction(BaseModel):
    """On-screen OCR payload from the vision LLM."""

    model_config = ConfigDict(extra="forbid")
    title: str
    ingredients_text: str
    instructions_text: str
    other_text: str

    def as_plain_text(self) -> str:
        parts = []
        if self.title.strip():
            parts.append(self.title.strip())
        if self.ingredients_text.strip():
            parts.append(self.ingredients_text.strip())
        if self.instructions_text.strip():
            parts.append(self.instructions_text.strip())
        if self.other_text.strip():
            parts.append(self.other_text.strip())
        return "\n\n".join(parts)


class FrameSelection(BaseModel):
    """Index of the best dish frame among vision candidates."""

    model_config = ConfigDict(extra="forbid")
    index: int


def extract_json(text: str) -> str:
    """Strip markdown fences so a JSON object remains."""
    if not text:
        return text
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    return text


def _strictify(node: dict) -> dict:
    """Make a Pydantic JSON schema acceptable to OpenAI strict json_schema."""
    if node.get("type") == "object" or "properties" in node:
        props = node.get("properties") or {}
        node["additionalProperties"] = False
        node["required"] = list(props.keys())
        for value in props.values():
            if isinstance(value, dict):
                _strip_openai_noise(value)
                _strictify(value)
    items = node.get("items")
    if isinstance(items, dict):
        _strip_openai_noise(items)
        _strictify(items)
    for key in ("anyOf", "oneOf", "allOf"):
        for item in node.get(key) or []:
            if isinstance(item, dict):
                _strictify(item)
    for key in ("$defs", "definitions"):
        defs = node.get(key)
        if isinstance(defs, dict):
            for value in defs.values():
                if isinstance(value, dict):
                    _strictify(value)
    _strip_openai_noise(node)
    return node


def _strip_openai_noise(node: dict) -> None:
    node.pop("default", None)
    node.pop("title", None)
    node.pop("description", None)


def to_openai_json_schema(model: type[BaseModel]) -> dict:
    """JSON Schema for OpenAI Responses API `text.format` (strict)."""
    schema = model.model_json_schema()
    schema.pop("$schema", None)
    return _strictify(schema)


def _strip_additional_properties(node: Any) -> Any:
    """Recursively drop ``additionalProperties`` from a JSON schema.

    Pydantic's ``extra="forbid"`` emits ``additionalProperties: false``, which the
    Gemini Developer API rejects with ``400 INVALID_ARGUMENT`` (``Unknown name
    "additional_properties"``). The SDK forwards it verbatim, so we scrub it before
    the model is handed to the Gemini structured-output path (issue #29).
    """
    if isinstance(node, dict):
        node.pop("additionalProperties", None)
        for value in node.values():
            _strip_additional_properties(value)
    elif isinstance(node, list):
        for value in node:
            _strip_additional_properties(value)
    return node


def to_gemini_json_schema(model: type[BaseModel]) -> dict:
    """JSON Schema for Gemini ``response_schema`` (no ``additionalProperties``)."""
    schema = model.model_json_schema()
    schema.pop("$schema", None)
    return _strip_additional_properties(schema)


RECIPE_JSON_SCHEMA = to_openai_json_schema(RecipeExtraction)
NUTRITION_JSON_SCHEMA = to_openai_json_schema(YieldNutritionEstimate)
VISUAL_JSON_SCHEMA = to_openai_json_schema(VisualTextExtraction)
FRAME_JSON_SCHEMA = to_openai_json_schema(FrameSelection)


def parse_model(text: str, model: type[BaseModel]) -> BaseModel:
    """Parse LLM text as JSON and validate against ``model``."""
    raw = extract_json(text)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise
    if not isinstance(data, dict):
        raise ValueError("LLM response is not a JSON object")
    return model.model_validate(data)


def parse_recipe_extraction(text: str) -> RecipeExtraction:
    extraction = parse_model(text, RecipeExtraction)
    assert isinstance(extraction, RecipeExtraction)
    return extraction


def parse_yield_nutrition(text: str) -> YieldNutritionEstimate:
    estimate = parse_model(text, YieldNutritionEstimate)
    assert isinstance(estimate, YieldNutritionEstimate)
    return estimate


def parse_visual_text(text: str) -> VisualTextExtraction:
    extraction = parse_model(text, VisualTextExtraction)
    assert isinstance(extraction, VisualTextExtraction)
    return extraction


def parse_frame_selection(text: str, max_idx: int) -> int | None:
    try:
        selection = parse_model(text, FrameSelection)
    except (json.JSONDecodeError, ValidationError, ValueError):
        return None
    assert isinstance(selection, FrameSelection)
    if 0 <= selection.index < max_idx:
        return selection.index
    return None


def clean_section(value: Any) -> str:
    return " ".join(str(value or "").split())[:120]


def group_ingredients_by_section(items: list[Any]) -> list[Any]:
    """Make each section's rows contiguous, keeping source order.

    Unsectioned rows go first: consumers print a heading only when the section
    changes, so an unsectioned row after a heading would read as part of it.
    """
    order: list[str] = []
    groups: dict[str, list[Any]] = {}
    spelling: dict[str, str] = {}
    for item in items:
        section = clean_section(item.get("section")) if isinstance(item, dict) else ""
        # "Sauce" and "sauce" are one block (the merge key casefolds too); the first spelling wins.
        key = section.casefold()
        if key not in groups:
            groups[key] = []
            order.append(key)
            spelling[key] = section
        if isinstance(item, dict) and item.get("section", "") != spelling[key]:
            item = {**item, "section": spelling[key]}
        groups[key].append(item)
    if "" in groups:
        order.remove("")
        order.insert(0, "")
    return [item for key in order for item in groups[key]]


def is_step_section(item: Any) -> bool:
    # A HowToStep may list HowToDirection/HowToTip children and keep its own text.
    if not isinstance(item, dict):
        return False
    if item.get("@type") == "HowToSection":
        return True
    return isinstance(item.get("itemListElement"), list) and not str(item.get("text") or "").strip()


def valid_start_s(value: Any, duration: float | None = None) -> int | None:
    """``value`` as a step's start second, or None when it is not a usable one.

    A usable start is an integer (a whole float such as 12.0 counts) from 0 up
    to ``duration`` when the video's length is known, else up to MAX_START_S.
    Anything else (NO_START, a bool, a string, a fraction) is None: a bad
    timing is dropped, never an error.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or value < 0:
        return None
    limit = duration if duration and duration > 0 else MAX_START_S
    return value if value <= limit else None


def _step_key(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def carry_step_times(previous: Any, steps: list[Any]) -> list[Any]:
    """Give each edited step without a start the start of an unchanged one.

    Editors send steps back as text and section only. A step whose text is
    the same as a stored step's (ignoring spacing and case) keeps that step's
    start second; each stored start is used once. A changed step has none.
    """
    pool: dict[str, list[int]] = {}
    for item in previous if isinstance(previous, list) else []:
        if isinstance(item, dict):
            start = valid_start_s(item.get("start_s"))
            if start is not None:
                pool.setdefault(_step_key(item.get("text")), []).append(start)
    out: list[Any] = []
    for step in steps:
        if isinstance(step, str):
            step = {"text": step}
        if isinstance(step, dict) and not is_step_section(step) and valid_start_s(step.get("start_s")) is None:
            times = pool.get(_step_key(step.get("text")))
            if times:
                step = {**step, "start_s": times.pop(0)}
        out.append(step)
    return out


def bound_step_times(steps: list[dict], duration: float | None, *, timed: bool) -> list[dict]:
    """Keep each step's start only when the transcript had timings and it fits the video.

    ``timed`` is False when the model saw no time markers (a remote
    transcript, no speech, a web page): any start it gave is a guess.
    """
    out = []
    for step in steps:
        start = valid_start_s(step.get("start_s"), duration) if timed else None
        step = {k: v for k, v in step.items() if k != "start_s"}
        if start is not None:
            step["start_s"] = start
        out.append(step)
    return out


def clean_steps(steps: Any) -> list[dict[str, Any]]:
    """Normalize recipeInstructions to flat HowToSteps with an optional section.

    Accepts strings, {text, section, start_s} dicts and Schema.org HowToSection groups
    (flattened, each child taking the section name). Steps are never reordered:
    a section that returns later stays a separate run. A single section that
    covers every step is no section. The "section" key is omitted when empty, so
    recipes without step sections keep their exact shape. "start_s" (the
    step's second in the source video) is likewise kept only when valid.
    """
    flat: list[tuple[str, str]] = []
    starts: list[int | None] = []

    def add(item: Any, section: str) -> None:
        start = None
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            if not section:
                section = clean_section(item.get("section"))
            start = valid_start_s(item.get("start_s"))
        elif isinstance(item, str):
            text = item.strip()
        else:
            return
        if text:
            flat.append((text, section))
            starts.append(start)

    for step in steps if isinstance(steps, list) else []:
        if is_step_section(step):
            name = clean_section(step.get("name"))
            children = step.get("itemListElement")
            for child in children if isinstance(children, list) else []:
                add(child, name)
        else:
            add(step, "")

    previous = ""
    for index, (text, section) in enumerate(flat):
        # "Sauce" then "sauce" is one run; the first spelling wins.
        if section and previous and section.casefold() == previous.casefold():
            section = previous
            flat[index] = (text, section)
        previous = section

    sections = {section for _, section in flat}
    if len(sections) == 1:
        flat = [(text, "") for text, _ in flat]

    out: list[dict[str, Any]] = []
    for (text, section), start in zip(flat, starts):
        step: dict[str, Any] = {"@type": "HowToStep", "text": text}
        if section:
            step["section"] = section
        if start is not None:
            step["start_s"] = start
        out.append(step)
    return out


def recipe_dict_from_extraction(extraction: RecipeExtraction) -> dict[str, Any]:
    """Drop guardrail fields; Chef postprocess adds Schema.org chrome."""
    data = extraction.model_dump()
    data.pop("is_recipe", None)
    data.pop("rejection_reason", None)
    return data


def ensure_is_recipe(extraction: RecipeExtraction) -> None:
    """Raise NotARecipeError when the model (or our checks) say it is not a recipe."""
    if not extraction.is_recipe:
        reason = (extraction.rejection_reason or "").strip() or "Source is not a recipe"
        raise NotARecipeError(f"This doesn't look like a recipe: {reason}")
    name = extraction.name.strip()
    has_ingredients = any(i.food.strip() for i in extraction.recipeIngredients)
    has_steps = any(s.text.strip() for s in extraction.recipeInstructions)
    if not name or not (has_ingredients or has_steps):
        raise NotARecipeError(
            "This doesn't look like a recipe: "
            + (extraction.rejection_reason.strip() or "Source did not contain a usable recipe")
        )


def _letter_script(ch: str) -> str | None:
    if not ch.isalpha():
        return None
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    if name.startswith("HEBREW"):
        return "hebrew"
    if name.startswith("ARABIC"):
        return "arabic"
    if name.startswith("CYRILLIC"):
        return "cyrillic"
    if name.startswith("GREEK"):
        return "greek"
    if (
        name.startswith("HIRAGANA")
        or name.startswith("KATAKANA")
        or name.startswith("HANGUL")
        or "CJK UNIFIED" in name
        or name.startswith("CJK ")
    ):
        return "cjk"
    if name.startswith("LATIN"):
        return "latin"
    return "other"


def extraction_language_text(extraction: RecipeExtraction) -> str:
    """Name, description, and steps — not ingredient nouns, which stay international."""
    parts = [extraction.name, extraction.description]
    parts.extend(step.text for step in extraction.recipeInstructions)
    return " ".join(parts)


def target_script(language: str) -> str | None:
    key = " ".join((language or "").strip().casefold().split())
    return _LANG_SCRIPT.get(key)


def ensure_target_language(extraction: RecipeExtraction, language: str) -> None:
    """Raise WrongLanguageError when visible recipe text is not in ``language``.

    Skips the check when the language is unknown or the sample is too short.
    """
    expected = target_script(language)
    if expected is None:
        return
    counts: Counter[str] = Counter()
    for ch in extraction_language_text(extraction):
        script = _letter_script(ch)
        if script:
            counts[script] += 1
    total = sum(counts.values())
    if total < _MIN_LANGUAGE_LETTERS:
        return
    ratio = counts[expected] / total
    if ratio >= _MIN_SCRIPT_RATIO:
        return
    raise WrongLanguageError(
        f"Recipe text is not in the target language ({language})"
    )


def is_iso8601_duration(value: str) -> bool:
    return bool(value) and bool(_ISO8601_DURATION.match(value.strip()))


def parse_amount(value: str) -> float | None:
    if not value:
        return None
    match = _AMOUNT.search(value.replace(",", "."))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def clamp_servings(servings: int) -> int | None:
    if SERVINGS_MIN <= servings <= SERVINGS_MAX:
        return servings
    return None


def sanitize_duration(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if is_iso8601_duration(text) else None


def sanitize_nutrition_fields(nutrition: dict) -> dict:
    """Keep Schema.org nutrition keys whose numeric values sit in plausible bounds."""
    cleaned = {"@type": "NutritionInformation"}
    for key, (lo, hi) in NUTRITION_BOUNDS.items():
        raw = nutrition.get(key)
        if not raw:
            continue
        text = str(raw).strip()
        amount = parse_amount(text)
        if amount is None or amount < lo or amount > hi:
            continue
        cleaned[key] = text
    return cleaned


def output_filter_nutrition_bounds(nutrition: dict) -> dict:
    """LLM output_filter: drop nutrition fields outside plausible bounds."""
    return sanitize_nutrition_fields(nutrition)


def apply_yield_nutrition_guardrails(
    recipe: dict,
    estimate: YieldNutritionEstimate,
    *,
    need_yield: bool,
    need_nutrition: bool,
    need_prep_time: bool,
    need_cook_time: bool,
    need_total_time: bool,
) -> dict:
    """Copy estimate fields onto the recipe only when they pass bounds checks."""
    servings = clamp_servings(estimate.servings)

    if need_yield:
        if servings is not None:
            recipe["servings"] = servings
        ry = (estimate.recipeYield or "").strip()
        if ry and not str(recipe.get("recipeYield") or "").strip():
            recipe["recipeYield"] = ry

    if need_prep_time:
        prep = sanitize_duration(estimate.prepTime)
        if prep:
            recipe["prepTime"] = prep

    if need_cook_time:
        cook = sanitize_duration(estimate.cookTime)
        if cook:
            recipe["cookTime"] = cook

    if need_total_time:
        total = sanitize_duration(estimate.totalTime)
        if total:
            recipe["totalTime"] = total

    if need_nutrition:
        nutrition = output_filter_nutrition_bounds(estimate.nutrition.model_dump())
        if any(k in nutrition for k in NUTRITION_BOUNDS):
            recipe["nutrition"] = nutrition

    return recipe
