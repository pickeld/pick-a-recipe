import json
import os
import sqlite3
import unicodedata
from datetime import datetime, timezone
from typing import Any

from ai_providers import AiSession
from config import config
from helpers import get_recipe_system_prompt, get_web_recipe_system_prompt, get_yield_nutrition_prompt, setup_logger
from recipe_schema import (
    NUTRITION_JSON_SCHEMA,
    RECIPE_JSON_SCHEMA,
    NotARecipeError,
    RecipeExtraction,
    ValidationError,
    YieldNutritionEstimate,
    apply_yield_nutrition_guardrails,
    bound_step_times,
    clamp_servings,
    valid_servings,
    carry_step_times,
    clean_section,
    clean_steps,
    ensure_is_recipe,
    ensure_target_language,
    group_ingredients_by_section,
    parse_recipe_extraction,
    parse_yield_nutrition,
    recipe_dict_from_extraction,
)
from chef_tools import CHEF_TOOLS, MAX_CALLS, ToolRun
from ingredient_facts import estimate_nutrition
from ingredient_grounding import ground_ingredients
from kitchen.ingredients import split_quantity_unit
from nutrition import (
    estimate_recipe_nutrition, local_only, lookup_recipe_nutrition, nutrition_from_estimate, schema_nutrition,
)
from units import normalize_ingredient_units

logger = setup_logger(__name__)


def unmatched_ingredients(recipe: dict, estimate: dict | None) -> list[dict[str, str]]:
    """Ingredients ``estimate`` (from ``estimate_recipe_nutrition``) could not weigh or look up."""
    items = recipe.get("recipeIngredients") or []
    if estimate is None:
        indexes = [i for i, item in enumerate(items)
                   if isinstance(item, dict) and str(item.get("food") or "").strip()]
    else:
        indexes = [row["index"] for row in estimate["ingredients"] if not row["matched"]]
    return [
        {key: str(items[i].get(key) or "") for key in ("food", "quantity", "unit")}
        for i in indexes
    ]


def _clock(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def timed_transcript(segments: list[dict] | None) -> str:
    """The transcript with a ``[mm:ss]`` marker before each segment, one per line.

    The recipe model reads the markers to give each step its ``start_s``.
    Returns "" when there are no timed segments.
    """
    lines = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        text = " ".join(str(seg.get("text") or "").split())
        start = seg.get("start")
        if not text or isinstance(start, bool) or not isinstance(start, (int, float)) or start < 0:
            continue
        lines.append(f"[{_clock(start)}] {text}")
    return "\n".join(lines)


class RecipeEditError(ValueError):
    """User-edited preview JSON is not a usable recipe."""


def build_recipe_user_payload(
    *,
    source_url: str | None,
    description: str,
    audio_transcript: str,
    visual_text: str = "",
    previous_attempt_error: str | None = None,
    linked_recipe: dict | None = None,
    creator_comments: list[str] | None = None,
    existing_tags: list[str] | None = None,
) -> dict[str, Any]:
    """Packet Chef sends the model. On-screen text outranks audio on conflict.

    ``linked_recipe`` is the creator's written recipe linked from the
    description (linked_recipe.find_linked_recipe). Precedence: its
    ingredient amounts win over amounts from the transcript or the on-screen
    text; the video stays the source, so steps and anything the page lacks
    still come from the video.
    """
    payload: dict[str, Any] = {
        "source_url": source_url,
        "description": description or "",
        "on_screen_text": visual_text or "",
        "audio_transcript": audio_transcript or "",
        "quantity_rule": (
            "Prefer on_screen_text for ingredients and quantities. "
            "Use audio_transcript only to fill gaps. "
            "Never invent a quantity or unit; use empty strings if not clearly present."
        ),
        "section_rule": (
            "Take ingredient block headings (e.g. Sauce, Marinade) from whichever source has them, "
            "usually description, even when quantities come from on_screen_text. "
            "Take step block headings (e.g. Prepare the sauce, Marinate) the same way; "
            "keep the steps in source order and never invent headings."
        ),
    }
    if creator_comments:
        # Only when there are any, so a run without comments sends the same
        # packet as before.
        payload["creator_comments"] = list(creator_comments)
        payload["comments_rule"] = (
            "creator_comments are the creator's own comments under the video, often a "
            "pinned written recipe. Treat them like description: as a source of ingredients, "
            "amounts and section headings, preferred over audio_transcript."
        )
        payload["quantity_rule"] = (
            "Prefer on_screen_text for ingredients and quantities, then creator_comments and "
            "description, then audio_transcript. "
            "An amount written in creator_comments or description is a stated amount: keep it, "
            "never leave it empty. A package size counts, so \"One 32 oz. bag\" is "
            "quantity \"32\", unit \"oz\", and \"2 cups\" is quantity \"2\", unit \"cup\". "
            "Never invent a quantity or unit; use empty strings only if no source states one."
        )
    if linked_recipe:
        payload["linked_written_recipe"] = linked_recipe
        fallback = ("on_screen_text, then creator_comments and description, then audio_transcript"
                    if creator_comments else "on_screen_text, then audio_transcript")
        payload["quantity_rule"] = (
            "linked_written_recipe is the creator's own written recipe for this video. "
            "Take every ingredient amount and unit from it when it lists that ingredient, "
            "even when on_screen_text or audio_transcript says otherwise. "
            f"For ingredients it does not list, prefer {fallback}. "
            "Never invent a quantity or unit; use empty strings if not clearly present."
        )
    if existing_tags:
        payload["existing_tags"] = list(existing_tags)
    if previous_attempt_error:
        payload["previous_attempt_error"] = previous_attempt_error
        payload["correction_hint"] = (
            "Fix the JSON, schema, or language issue in previous_attempt_error. "
            "Do not invent quantities to make the recipe look complete."
        )
    return payload


MAX_EXISTING_TAGS = 150
MAX_TAGS = 6
MAX_TAG_LENGTH = 40


def existing_tag_names() -> list[str]:
    """The library's tag names, most used first, for the model to reuse; [] when unavailable."""
    from kitchen import db

    if not os.path.exists(db.DB_FILE):  # connect() would create an empty file
        return []
    try:
        from kitchen.recipes import list_tags

        names = [t["name"] for t in list_tags(limit=MAX_EXISTING_TAGS)]
        return [n for n in names if len(n) <= MAX_TAG_LENGTH]
    except sqlite3.Error as exc:
        logger.info("[Chef] Existing tags unavailable: %s", type(exc).__name__)
        return []


def _tag_key(tag: str) -> str:
    return " ".join(unicodedata.normalize("NFC", str(tag)).split()).casefold()


def canonical_tags(tags: list[str], existing: list[str]) -> list[str]:
    """Validate the model's tags: trim, drop empties, cap the length and count, dedupe.

    A tag equal to a library tag after NFC, whitespace and case normalization takes
    the stored spelling (first in most-used order). No fuzzy matching.
    """
    known: dict[str, str] = {}
    for name in existing:
        if len(name) <= MAX_TAG_LENGTH:
            known.setdefault(_tag_key(name), name)
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags if isinstance(tags, list) else []:
        key = _tag_key(tag)
        if not key or key in seen:
            continue
        seen.add(key)
        # Match first, then cap: a long tag must not collide with a stored short one.
        out.append(known.get(key) or " ".join(unicodedata.normalize("NFC", str(tag)).split())[:MAX_TAG_LENGTH].strip())
    return out[:MAX_TAGS]


def postprocess_recipe(data: dict, source_url: str | None) -> dict:
    """Normalize a Recipe dict for upload (also used when the user edits preview)."""
    data.setdefault("@context", "https://schema.org")
    data.setdefault("@type", "Recipe")
    data.setdefault("url", source_url or "")
    data.setdefault("video", {"@type": "VideoObject", "url": source_url or data.get("url") or ""})

    dp = data.get("datePublished")
    if not isinstance(dp, str) or len(dp) <= 10:
        data["datePublished"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    ingredients = data.get("recipeIngredients") or []
    clean = []
    # Keyed on (section, food): the same food in two blocks ("Sauce", "Marinade")
    # stays two rows.
    seen_foods: dict[tuple[str, str], int] = {}
    # Rows whose unit came out of the quantity, or that a split row was added
    # into: their source line no longer matches the fields.
    refresh_raw: set[int] = set()

    def append(row: dict, was_split: bool) -> None:
        if was_split:
            refresh_raw.add(len(clean))
        clean.append(row)

    for i in ingredients:
        if not isinstance(i, dict):
            continue
        food = " ".join(str(i.get("food", "")).split()).strip()
        qty = " ".join(str(i.get("quantity", "")).split()).strip()
        unit = " ".join(str(i.get("unit", "")).split()).strip()
        notes = " ".join(str(i.get("notes", "")).split()).strip()
        section = clean_section(i.get("section"))
        raw_from_llm = (i.get("raw") or "").strip()
        if not food:
            continue
        split = split_quantity_unit(qty, unit)
        was_split = split != (qty, unit)
        qty, unit = split

        food_key = (section.casefold(), food.casefold())
        raw_line = raw_from_llm or " ".join(p for p in [qty, unit, food, notes] if p).strip()
        row = {"food": food, "quantity": qty, "unit": unit, "notes": notes, "raw": raw_line, "section": section}

        if food_key in seen_foods:
            existing_idx = seen_foods[food_key]
            existing = clean[existing_idx]

            if existing["quantity"] == qty and existing["unit"] == unit:
                if notes and notes not in existing["notes"]:
                    if existing["notes"]:
                        existing["notes"] = f"{existing['notes']}, {notes}"
                    else:
                        existing["notes"] = notes
            elif qty and existing["quantity"]:
                try:
                    existing_num = float(existing["quantity"].replace(",", "."))
                    new_num = float(qty.replace(",", "."))
                    if existing["unit"] == unit:
                        total = existing_num + new_num
                        existing["quantity"] = str(int(total) if total == int(total) else total)
                        if notes and notes not in existing["notes"]:
                            if existing["notes"]:
                                existing["notes"] = f"{existing['notes']}, {notes}"
                            else:
                                existing["notes"] = notes
                        if was_split:
                            refresh_raw.add(existing_idx)
                    else:
                        append(row, was_split)
                except ValueError:
                    append(row, was_split)
            else:
                append(row, was_split)
        else:
            seen_foods[food_key] = len(clean)
            append(row, was_split)

    for idx in refresh_raw:
        row = clean[idx]
        line = " ".join(p for p in [row["quantity"], row["unit"], row["food"]] if p)
        row["raw"] = f"{line}, {row['notes']}" if row["notes"] else line

    clean = group_ingredients_by_section(clean)
    data["recipeIngredients"] = clean
    logger.info(f"[Chef] Processed {len(clean)} ingredients")
    normalize_ingredient_units(clean)

    flattened = []
    for i in clean:
        parts = [i["quantity"], i["unit"], i["food"], i.get("notes", "")]
        line = " ".join(p for p in parts if p).strip().replace("–", "-")
        if line:
            flattened.append(line)
    data["recipeIngredient"] = flattened

    data["recipeInstructions"] = clean_steps(data.get("recipeInstructions") or [])

    # The model's integer, or unknown (0, out of bounds): the estimate fills it in.
    # An explicit 0 means the model could not tell; the estimate fills it in. A draft
    # without the key (the user retyped the yield) stays without it.
    if "servings" in data:
        data["servings"] = valid_servings(data["servings"]) or 0

    return data


_RAW_FIELDS = ("food", "quantity", "unit", "notes")


def _raw_fields(item: dict) -> tuple[str, ...]:
    return tuple(" ".join(str(item.get(key) or "").split()) for key in _RAW_FIELDS)


def _drop_stale_raw(previous: list, edited: list) -> list:
    """Clear ``raw`` on edited rows whose fields changed under a carried-over line.

    The preview form sends each row's stored ``raw`` back unchanged, even after
    its quantity or unit was edited. A ``raw`` equal to a stored row's line is
    kept only if some stored row with that line still has the same fields.
    Rows without ``food`` (bare ``{raw, section}`` lines) are left alone.
    """
    fields_by_raw: dict[str, set[tuple[str, ...]]] = {}
    for item in previous:
        if isinstance(item, dict) and str(item.get("raw") or "").strip():
            fields_by_raw.setdefault(str(item["raw"]).strip(), set()).add(_raw_fields(item))
    out = []
    for item in edited:
        if isinstance(item, dict) and "food" in item:
            raw = str(item.get("raw") or "").strip()
            if raw in fields_by_raw and _raw_fields(item) not in fields_by_raw[raw]:
                item = {**item, "raw": ""}
        out.append(item)
    return out


def _carry_facts(previous: list, current: list) -> None:
    """Give rows of ``current`` the facts of the row of ``previous`` they still are.

    postprocess_recipe rebuilds every row, and an edited line (any of food,
    quantity, unit or notes changed) no longer matches the weight and
    nutrition the model gave it: it keeps none and the table path costs it.
    Matching is one to one, within the same section first (``carry_facts``).
    """
    from kitchen.recipes import carry_facts

    carry_facts([(item, item.get("facts")) for item in previous if isinstance(item, dict)], current)


def _servings_of(recipe: dict) -> int | float | None:
    """The recipe's serving count, or None when unknown (the model's 0, or no number in the yield)."""
    if "servings" in recipe:
        return valid_servings(recipe["servings"])
    from kitchen.recipes import parse_servings

    return parse_servings(recipe.get("recipeYield"))


def set_schema_nutrition(recipe: dict) -> None:
    """Per-serving Schema.org nutrition from the rows' facts and the table; none when servings are unknown.

    A grounded recipe (any row with facts) costs its other rows from the local table only, the same
    in the preview, on approval and when the library stores it.
    """
    servings = _servings_of(recipe)
    if servings is None:
        recipe.pop("nutrition", None)
        return
    rows = recipe.get("recipeIngredients") or []
    with local_only(any(isinstance(r, dict) and r.get("facts") for r in rows)):
        estimate = estimate_nutrition(rows, servings)
    cleaned = schema_nutrition(estimate["per_serving"]) if estimate and estimate["per_serving"] else {}
    recipe.pop("nutritionIncomplete", None)
    if estimate and any(k != "@type" for k in cleaned):
        from kitchen.recipes import NUTRITION_FULL_SHARE, NUTRITION_MIN_SHARE, nutrition_share

        share = nutrition_share("auto", estimate.get("coverage"), estimate["matched"], estimate["usable"])
        # Too little counted: nothing goes out. In between it goes out as is (Schema.org has
        # no confidence field) and the preview is told, so it can label it.
        if share is not None and share >= NUTRITION_MIN_SHARE:
            recipe["nutrition"] = cleaned
            if share < NUTRITION_FULL_SHARE:
                recipe["nutritionIncomplete"] = True
            return
    recipe.pop("nutrition", None)


def apply_confirmed_recipe(existing: dict, patch: dict) -> dict:
    """Merge a preview edit onto the stored recipe and re-normalize."""
    if not isinstance(patch, dict):
        raise RecipeEditError("Recipe must be a JSON object")
    merged = dict(existing or {})
    if "name" in patch:
        merged["name"] = str(patch.get("name") or "").strip()
    if "description" in patch:
        merged["description"] = str(patch.get("description") or "").strip()
    if "recipeYield" in patch:
        merged["recipeYield"] = str(patch.get("recipeYield") or "").strip()
        if merged["recipeYield"] != str((existing or {}).get("recipeYield") or "").strip():
            # The user retyped the yield: it replaces the model's number too.
            merged.pop("servings", None)
    if "recipeIngredients" in patch:
        if not isinstance(patch["recipeIngredients"], list):
            raise RecipeEditError("Ingredients must be a list")
        # Facts are the server's: a row from the browser never brings its own.
        merged["recipeIngredients"] = _drop_stale_raw(
            (existing or {}).get("recipeIngredients") or [],
            [{k: v for k, v in r.items() if k != "facts"} if isinstance(r, dict) else r
             for r in patch["recipeIngredients"]],
        )
    if "recipeInstructions" in patch:
        if not isinstance(patch["recipeInstructions"], list):
            raise RecipeEditError("Instructions must be a list")
        # The preview form sends steps without their video times: an
        # unchanged step keeps its time.
        merged["recipeInstructions"] = carry_step_times(
            (existing or {}).get("recipeInstructions"), patch["recipeInstructions"],
        )

    result = postprocess_recipe(merged, merged.get("url") or existing.get("url"))
    _carry_facts((existing or {}).get("recipeIngredients") or [], result.get("recipeIngredients") or [])
    name = str(result.get("name") or "").strip()
    ings = result.get("recipeIngredients") or []
    steps = result.get("recipeInstructions") or []
    if not name:
        raise RecipeEditError("Recipe needs a name")
    if not ings and not steps:
        raise RecipeEditError("Recipe needs ingredients or steps")
    set_schema_nutrition(result)
    return result


def ground_recipe(recipe: dict, session: Any, **kwargs: Any) -> int:
    """Ground ``recipe``'s rows with ``session`` and cost it from their facts; how many rows got facts.

    Never raises on a failed grounding. Without known servings the recipe has no per-serving
    nutrition, grounded or not. The grounding tools were the lookups: after them, a row without
    facts is costed from the local table only, and a failed or timed-out grounding leaves the
    recipe's nutrition as it was.
    """
    grounded = ground_ingredients(recipe, session, **kwargs)
    if _servings_of(recipe) is None:
        recipe.pop("nutrition", None)
    elif grounded:
        set_schema_nutrition(recipe)
    return grounded


class Chef:
    def __init__(
        self,
        source_url: str,
        description: str,
        transcription: str,
        *,
        visual_text: str = "",
        model: str | None = None,
        linked_recipe: dict | None = None,
        creator_comments: list[str] | None = None,
        segments: list[dict] | None = None,
        duration_s: float | None = None,
    ):
        """``segments`` are the transcript's timed segments (local Whisper or
        a provider that returns timestamps; Transcriber.segments) and
        ``duration_s`` the video's length. With segments the model sees
        ``[mm:ss]`` markers and each step may get a ``start_s``; without them
        no step has one.
        """
        logger.info("[AI Recipe] Initializing Chef...")
        self.session = AiSession(model=model)
        self.source_url = source_url
        self.description = description
        self.transcription = transcription
        self.visual_text = visual_text or ""
        self.linked_recipe = linked_recipe
        self.creator_comments = creator_comments or []
        self.timed_transcript = timed_transcript(segments)
        self.duration_s = duration_s
        logger.info(
            f"[AI Recipe] Chef initialized. Audio {len(transcription)} chars, "
            f"on-screen {len(self.visual_text)} chars"
        )

    def _call_llm(
        self,
        system_prompt: str,
        user_content: str,
        *,
        schema_name: str | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_model: type | None = None,
    ) -> str:
        """Ask the configured provider for JSON matching the given schema.

        Every dialect difference lives in ai_providers; Chef only has to say
        what it wants back.
        """
        return self.session.complete_json(
            system_prompt,
            user_content,
            schema_name=schema_name,
            json_schema=json_schema,
            schema_model=schema_model,
        )

    def _postprocess_recipe(self, data: dict, source_url: str | None) -> dict:
        return postprocess_recipe(data, source_url or self.source_url)

    def create_recipe(self, *, source_url: str | None = None, max_retries: int = 3) -> dict:
        logger.info("[AI Recipe] Starting recipe creation from transcription...")
        existing = existing_tag_names()
        payload = build_recipe_user_payload(
            source_url=source_url or self.source_url,
            description=self.description,
            audio_transcript=self.timed_transcript or self.transcription,
            visual_text=self.visual_text,
            linked_recipe=self.linked_recipe,
            creator_comments=self.creator_comments,
            existing_tags=existing,
        )

        extraction = self._extract_recipe(
            get_recipe_system_prompt(),
            json.dumps(payload, ensure_ascii=False),
            max_retries=max_retries,
        )
        recipe = self._postprocess_recipe(
            recipe_dict_from_extraction(extraction), source_url
        )
        recipe["keywords"] = canonical_tags(recipe.get("keywords") or [], existing)
        recipe["recipeInstructions"] = bound_step_times(
            recipe["recipeInstructions"], self.duration_s, timed=bool(self.timed_transcript),
        )
        timed = sum(1 for step in recipe["recipeInstructions"] if "start_s" in step)
        if self.timed_transcript:
            logger.info(f"[AI Recipe] {timed} step(s) have a video start time")
        logger.info(
            f"[AI Recipe] Recipe postprocessed. Ingredients: "
            f"{len(recipe.get('recipeIngredient', []))}, "
            f"Steps: {len(recipe.get('recipeInstructions', []))}"
        )
        recipe = self._ground_ingredients(self._enrich_yield_and_nutrition(recipe))
        logger.info("[AI Recipe] Recipe creation complete.")
        return recipe

    def create_recipe_from_web_content(
        self,
        *,
        page_text: str,
        structured_data: dict | None = None,
        source_url: str | None = None,
        max_retries: int = 3,
    ) -> dict:
        """Create a normalised recipe from a scraped web page.

        If ``structured_data`` is a Schema.org Recipe dict we include it
        verbatim so the LLM can use accurate quantities/steps instead of
        guessing from raw text.  The raw ``page_text`` is always appended as a
        fallback context.
        """
        logger.info("[AI Recipe] Starting recipe creation from web content...")

        payload: dict = {"source_url": source_url or self.source_url}

        if structured_data:
            payload["structured_recipe"] = structured_data
            logger.info("[AI Recipe] Structured Schema.org Recipe included in payload")

        if page_text:
            payload["page_text"] = page_text

        existing = existing_tag_names()
        if existing:
            payload["existing_tags"] = existing

        extraction = self._extract_recipe(
            get_web_recipe_system_prompt(),
            json.dumps(payload, ensure_ascii=False),
            max_retries=max_retries,
        )
        recipe = self._postprocess_recipe(
            recipe_dict_from_extraction(extraction), source_url
        )
        recipe["keywords"] = canonical_tags(recipe.get("keywords") or [], existing)
        # A web page has no video to point into.
        recipe["recipeInstructions"] = bound_step_times(recipe["recipeInstructions"], None, timed=False)
        logger.info(
            f"[AI Recipe] Recipe postprocessed. "
            f"Ingredients: {len(recipe.get('recipeIngredient', []))}, "
            f"Steps: {len(recipe.get('recipeInstructions', []))}"
        )
        recipe = self._ground_ingredients(self._enrich_yield_and_nutrition(recipe))
        logger.info("[AI Recipe] Web recipe creation complete.")
        return recipe

    def _extract_recipe(
        self, system_prompt: str, user_content: str, *, max_retries: int
    ) -> RecipeExtraction:
        last_error: BaseException | None = None
        response_text = ""
        original_content = user_content
        for attempt in range(max_retries):
            try:
                logger.info(
                    f"[AI Recipe] Calling LLM to generate recipe "
                    f"(attempt {attempt + 1}/{max_retries})..."
                )
                attempt_content = original_content
                if last_error is not None:
                    try:
                        payload = json.loads(original_content)
                    except json.JSONDecodeError:
                        payload = {"original": original_content}
                    if not isinstance(payload, dict):
                        payload = {"original": original_content}
                    payload["previous_attempt_error"] = str(last_error)
                    payload["correction_hint"] = (
                        "Fix the JSON, schema, or language issue in previous_attempt_error. "
                        "Do not invent quantities to make the recipe look complete."
                    )
                    attempt_content = json.dumps(payload, ensure_ascii=False)
                response_text = self._call_llm(
                    system_prompt,
                    attempt_content,
                    schema_name="recipe",
                    json_schema=RECIPE_JSON_SCHEMA,
                    schema_model=RecipeExtraction,
                )
                logger.info(
                    f"[AI Recipe] LLM response received ({len(response_text)} chars)"
                )
                extraction = parse_recipe_extraction(response_text)
                ensure_is_recipe(extraction)
                ensure_target_language(extraction, config.TARGET_LANGUAGE)
                logger.info(
                    f"[AI Recipe] Recipe parsed. Name: {extraction.name or 'Unknown'}"
                )
                return extraction
            except NotARecipeError:
                raise
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    f"[AI Recipe] Recipe validation failed "
                    f"(attempt {attempt + 1}/{max_retries}): {exc}"
                )
                logger.debug(f"[AI Recipe] Raw response: {response_text[:500]}...")
                if attempt < max_retries - 1:
                    continue
        raise RuntimeError(
            f"Failed to parse LLM response as a recipe after {max_retries} attempts. "
            f"Last error: {last_error}"
        )

    def _ground_ingredients(self, recipe: dict) -> dict:
        """Weigh every ingredient with the nutrition tools; the facts ride on its rows.

        Without known servings the recipe has no per-serving nutrition, grounded
        or not: the extraction's figures were the whole recipe as one serving.
        The grounding tools were the lookups: after them, a row without facts is
        costed from the local table only, and a failed or timed-out grounding
        leaves the extraction's nutrition as it was.
        """
        ground_recipe(recipe, self.session)
        return recipe

    def _enrich_yield_and_nutrition(self, recipe: dict) -> dict:
        need_yield = valid_servings(recipe.get("servings")) is None
        need_prep_time = not str(recipe.get("prepTime") or "").strip()
        need_cook_time = not str(recipe.get("cookTime") or "").strip()
        need_total_time = not str(recipe.get("totalTime") or "").strip()

        first_estimate = estimate_recipe_nutrition(recipe)
        looked = nutrition_from_estimate(first_estimate)
        if looked:
            recipe["nutrition"] = looked
            logger.info("[Chef] Nutrition estimated from ingredients: %s", looked)
        else:
            recipe.pop("nutrition", None)

        if not (need_yield or need_prep_time or need_cook_time or need_total_time):
            return recipe

        payload = {
            "language_hint": config.RECIPE_LANG or "same language as the instructions",
            "ingredients": recipe.get("recipeIngredient", []),
            "instructions": [
                (step.get("text") if isinstance(step, dict) else str(step))
                for step in (recipe.get("recipeInstructions") or [])
            ],
            "nutrition_rule": "Leave nutrition fields empty. Macros come from the ingredient table, not guesses.",
            "unmatched_ingredients": unmatched_ingredients(recipe, first_estimate),
        }

        run = ToolRun()
        try:
            tool_results = self.session.run_tools(
                get_yield_nutrition_prompt(with_tools=True, need_servings=need_yield),
                json.dumps(payload, ensure_ascii=False),
                CHEF_TOOLS,
                run.handlers(),
                max_calls=MAX_CALLS,
            )
        except Exception as exc:
            logger.warning("[Chef] Grounding tools skipped: %s", type(exc).__name__)
            tool_results = []
            run.overrides = {}
        logger.info(
            "[Chef] Grounding tools: %d call(s), %d nutrition override(s)",
            len(tool_results), len(run.overrides),
        )
        payload["tool_results"] = tool_results

        response_text = self._call_llm(
            get_yield_nutrition_prompt(need_servings=need_yield),
            json.dumps(payload, ensure_ascii=False),
            schema_name="yield_nutrition",
            json_schema=NUTRITION_JSON_SCHEMA,
            schema_model=YieldNutritionEstimate,
        )
        try:
            estimate = parse_yield_nutrition(response_text)
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise RuntimeError(
                f"Nutrition/servings/time estimation failed: {exc}\nRaw:\n{response_text}"
            ) from exc

        recipe = apply_yield_nutrition_guardrails(
            recipe,
            estimate,
            need_yield=need_yield,
            need_nutrition=False,
            need_prep_time=need_prep_time,
            need_cook_time=need_cook_time,
            need_total_time=need_total_time,
        )
        if recipe.get("prepTime"):
            logger.info(f"Estimated prepTime: {recipe['prepTime']}")
        if recipe.get("cookTime"):
            logger.info(f"Estimated cookTime: {recipe['cookTime']}")
        if recipe.get("totalTime"):
            logger.info(f"Estimated totalTime: {recipe['totalTime']}")

        looked = lookup_recipe_nutrition(recipe, overrides=run.overrides or None)
        if looked:
            recipe["nutrition"] = looked
            logger.info("[Chef] Nutrition estimated from ingredients after yield: %s", looked)
        else:
            recipe.pop("nutrition", None)
        return recipe
