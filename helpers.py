from config import config
import logging
import os
import re
import threading
from collections import deque

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from kitchen.quantities import parse_quantity


# ==============================================================================
# Logging Configuration
# ==============================================================================

# LOG_LEVEL in the environment. debug is what a bug report needs; info is the
# default. A change applies on the next start of the process.
LOG_LEVEL_NAMES = ('warning', 'info', 'debug')
_LEVEL_BY_NAME = {
    'warning': logging.WARNING,
    'info': logging.INFO,
    'debug': logging.DEBUG,
}

# Newest lines kept in the process, already redacted. The copy a reporter
# pastes comes from the container log, which is the same stream.
_LOG_RING_CAPACITY = 500

_LOG_FORMAT = logging.Formatter(
    '%(asctime)s - %(name)s - %(funcName)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
)

# Assignment-style secrets: api_key=..., "token": "...", Authorization: Bearer.
_SECRET_ASSIGNMENT = re.compile(
    r'(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|'
    r'password|passwd|secret|authorization|cookie|vapid[_-]?private[_-]?key)'
    r'\b\s*[=:]\s*)([^\s,;]+)'
)
_BEARER = re.compile(r'(?i)\bBearer\s+\S+')
_URL_SECRET = re.compile(
    r'(?i)([?&](?:api[_-]?key|access[_-]?token|token|password|secret|key)=)[^&\s]+'
)
_WELL_KNOWN_SECRET = re.compile(
    r'\b(?:sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|'
    r'gh[pousr]_[A-Za-z0-9]{8,}|'
    r'eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)'
)

# Config values that are credentials. Hosts and model names stay visible:
# a bug report needs them, and they are not keys.
_SECRET_CONFIG_KEYS = (
    'openai_api_key',
    'gemini_api_key',
    'openrouter_api_key',
    'mealie_api_key',
    'tandoor_api_key',
    'hf_token',
    'vapid_private_key',
)

_level_override: str | None = None
_ring: '_RingHandler | None' = None
# Loggers this module configured. Level changes touch only these, so a
# library logger that already has a handler is left alone.
_managed_loggers: set[str] = set()


def normalize_log_level(raw: str | None) -> str:
    """Map LOG_LEVEL onto warning, info, or debug."""
    name = (raw or '').strip().lower()
    if name in ('debug', 'verbose'):
        return 'debug'
    if name in ('warning', 'warn', 'quiet'):
        return 'warning'
    return 'info'


def _active_level_name() -> str:
    if _level_override in _LEVEL_BY_NAME:
        return _level_override
    return normalize_log_level(os.environ.get('LOG_LEVEL'))


def _formatter() -> logging.Formatter:
    return _LOG_FORMAT


class _RingHandler(logging.Handler):
    """Keep the newest log lines so Settings can hand them to a bug report."""

    def __init__(self, capacity: int) -> None:
        super().__init__()
        self._lines: deque[str] = deque(maxlen=capacity)
        self._lines_lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:
            return
        with self._lines_lock:
            self._lines.append(line)

    def snapshot(self) -> list[str]:
        with self._lines_lock:
            return list(self._lines)

    def clear(self) -> None:
        with self._lines_lock:
            self._lines.clear()


def _ring_handler() -> _RingHandler:
    global _ring
    if _ring is None:
        _ring = _RingHandler(_LOG_RING_CAPACITY)
        _ring.setFormatter(_formatter())
        _ring.addFilter(_RedactFilter())
    return _ring


def _configured_secrets() -> list[str]:
    """Credential values currently stored for this instance.

    Read at format time so a key saved after startup is still stripped.
    Short values are skipped: replacing them would punch holes in ordinary words.
    The values are used only as search needles. They are never written to a log.
    """
    found: list[str] = []
    try:
        values = [getattr(config, key.upper(), '') for key in _SECRET_CONFIG_KEYS]
        raw_providers = config.AI_PROVIDERS
    except Exception:
        return found
    for value in values:
        if isinstance(value, str) and len(value) >= 8:
            found.append(value)
    if isinstance(raw_providers, str) and raw_providers:
        try:
            import json
            records = json.loads(raw_providers)
        except (TypeError, ValueError):
            records = []
        if isinstance(records, list):
            for record in records:
                if not isinstance(record, dict):
                    continue
                api_key = record.get('api_key') or ''
                if isinstance(api_key, str) and len(api_key) >= 8:
                    found.append(api_key)
    return found


def redact_text(text: str) -> str:
    """Remove credentials from a log line before it is stored or shown.

    The copied log is what people paste into a public GitHub issue, so a key
    that reached a log message must not survive into that text. No credential
    is written here; values come from the instance config at format time.
    """
    cleaned = text.replace('\r', ' ').replace('\n', ' ')
    for secret in sorted(set(_configured_secrets()), key=len, reverse=True):
        cleaned = cleaned.replace(secret, '[redacted]')
    cleaned = _BEARER.sub('Bearer [redacted]', cleaned)
    cleaned = _URL_SECRET.sub(r'\1[redacted]', cleaned)
    cleaned = _SECRET_ASSIGNMENT.sub(r'\1[redacted]', cleaned)
    cleaned = _WELL_KNOWN_SECRET.sub('[redacted]', cleaned)
    return cleaned


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        cleaned = redact_text(record.getMessage())
        record.msg = cleaned
        record.args = None
        record.message = cleaned
        return True


def _attach(logger: logging.Logger, level: int) -> None:
    _managed_loggers.add(logger.name)
    logger.setLevel(level)
    # Each app logger owns its handlers. Propagating would print twice once
    # a root handler exists, and library loggers stay on their own.
    logger.propagate = False
    stream = next(
        (handler for handler in logger.handlers
         if isinstance(handler, logging.StreamHandler)
         and not isinstance(handler, _RingHandler)),
        None,
    )
    if stream is None:
        stream = logging.StreamHandler()
        stream.setFormatter(_formatter())
        stream.addFilter(_RedactFilter())
        logger.addHandler(stream)
    ring = _ring_handler()
    if ring not in logger.handlers:
        logger.addHandler(ring)
    for handler in logger.handlers:
        handler.setLevel(level)


def setup_logger(name: str) -> logging.Logger:
    """Create and configure a logger with time, function name, and severity.

    The level follows the LOG_LEVEL environment variable. debug is what a bug
    report asks for; info is the default.
    """
    logger = logging.getLogger(name)
    _attach(logger, _LEVEL_BY_NAME[_active_level_name()])
    return logger


def apply_log_level(raw: str | None = None) -> str:
    """Apply LOG_LEVEL from the environment, or an explicit value in tests.

    Called once at startup. Returns the canonical name (warning, info, or debug).
    """
    global _level_override
    if raw is None:
        name = normalize_log_level(os.environ.get('LOG_LEVEL'))
    else:
        name = normalize_log_level(raw)
    _level_override = name
    level = _LEVEL_BY_NAME[name]
    for logger_name in list(_managed_loggers):
        _attach(logging.getLogger(logger_name), level)
    return name


def recent_log_lines() -> list[str]:
    """Newest retained log lines, already redacted by the handler filter."""
    return _ring_handler().snapshot()


def recent_log_text() -> str:
    """Text block for the clipboard and for a GitHub bug report."""
    lines = recent_log_lines()
    header = [
        'pick-a-recipe diagnostic log',
        f'log_level: {_active_level_name()}',
        f'lines: {len(lines)}',
        'Credentials are removed before this text is shown. Read it once before posting.',
        '---',
    ]
    return '\n'.join(header + lines)


def clear_recent_logs() -> None:
    """Drop the retained lines. Used by tests."""
    _ring_handler().clear()


# ==============================================================================
# HTTP Utilities
# ==============================================================================

def create_http_session(retries: int = 3) -> requests.Session:
    """Create a requests session with retry logic and proper timeouts.

    ``retries=0`` makes one attempt: for a caller that counts requests (a
    rate-limit budget) and cannot let the adapter send more than it counted.
    """
    session = requests.Session()
    retry_strategy = Retry(
        total=retries,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_connections=10, pool_maxsize=10)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


# ==============================================================================
# Parsing Utilities
# ==============================================================================

def coerce_num(val: str) -> float:
    """Convert string quantity to float, handling ranges, fractions and locales.

    Anything that is not a whole amount gives 0; a range gives its low end.

    Examples:
        >>> coerce_num("2.5")
        2.5
        >>> coerce_num("3-4")
        3.0
        >>> coerce_num("1,5")
        1.5
        >>> coerce_num("1/2")
        0.5
        >>> coerce_num("300g")
        0
    """
    if not val:
        return 0
    quantity = parse_quantity(val, strict=True)
    return quantity.value if quantity.known else 0


def parse_nutrition_value(value: str | None) -> float:
    """Extract numeric value from nutrition string like '450 kcal' or '20 g'.
    
    Examples:
        >>> parse_nutrition_value("450 kcal")
        450.0
        >>> parse_nutrition_value("20 g")
        20.0
        >>> parse_nutrition_value(None)
        0
    """
    if not value:
        return 0
    # Extract the first number from the string
    match = re.search(r"(\d+(?:[.,]\d+)?)", str(value))
    if match:
        return float(match.group(1).replace(",", "."))
    return 0


def extract_servings(recipe_data: dict) -> int:
    """Servings of a recipe: its validated "servings" integer (1 when that is an explicit unknown),
    else, for recipes without the key, the number in recipeYield.
    
    Args:
        recipe_data: Recipe dictionary containing 'recipeYield' field.
        
    Returns:
        Integer number of servings, defaults to 1 if not found.
    """
    if "servings" in recipe_data:
        # The model answered: its integer, or an explicit unknown. Never read its display text.
        from recipe_schema import valid_servings

        return valid_servings(recipe_data["servings"]) or 1
    ry = recipe_data.get("recipeYield") or ""
    m = re.search(r"(\d+(?:[.,]\d+)?)", str(ry))
    if m:
        try:
            return int(float(m.group(1).replace(",", ".")))
        except ValueError:
            pass
    return 1


def parse_iso_duration(duration: str) -> int:
    """Parse ISO 8601 duration (e.g., PT30M, PT1H30M) to minutes.
    
    Examples:
        >>> parse_iso_duration("PT30M")
        30
        >>> parse_iso_duration("PT1H30M")
        90
        >>> parse_iso_duration("PT2H")
        120
        
    Returns:
        Minutes as integer, 0 if parsing fails.
    """
    if not duration:
        return 0
    # Match patterns like PT1H30M, PT45M, PT2H
    match = re.match(
        r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(duration).upper()
    )
    if not match:
        # Try simple numeric (assume minutes)
        try:
            return int(duration)
        except (ValueError, TypeError):
            return 0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 60 + minutes + (1 if seconds >= 30 else 0)


# ==============================================================================
# Language Utilities
# ==============================================================================

# Map language codes to full names
_LANG_NAMES = {
    "he": "Hebrew",
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "ar": "Arabic",
    "ru": "Russian",
}


SOURCE_LANGUAGE = "the source recipe's language"


def _get_target_lang() -> str:
    """Language name the recipe is written in; empty means keep the source language."""
    code = (config.TARGET_LANGUAGE or "").strip()
    return _LANG_NAMES.get(code, code)


def _language_rule(target_lang: str) -> str:
    if target_lang:
        return (f"ALL text content MUST be in {target_lang}. "
                f"Translate any content that is not already in {target_lang}.")
    return ("Keep ALL text content in the language the source recipe is written in. "
            "Do NOT translate it.")


SECTION_RULES = """\
  - If the source splits ingredients into blocks under headings (e.g. "For the sauce:", "Marinade", "— Topping —"), give every item in a block that block's heading as "section", copied as written apart from translation. Strip the trailing ':' and words like "For the".
  - Keep the source order: each block's items together, blocks in source order.
  - If the source has no headings, use "section": "" for every item. Do NOT invent sections.
  - Merge only true duplicates within the same section (identical section+food+quantity+unit+notes). Never merge or sum the same ingredient across different sections: 1 onion in Sauce and 1 onion in Marinade are two items.
"""


STEP_SECTION_RULES = """\
- If the source groups steps under headings (e.g. "For the sauce:", "Marinate", "Assembly"), give each step under a heading that heading as "section", copied as written apart from translation. Strip the trailing ':' and words like "For the". A heading runs until the next heading; steps before the first heading get "section": "".
- NEVER reorder steps to group them; keep the source order exactly, even when a heading comes back later.
- If the steps have no headings, use "section": "" for every step. Do NOT invent headings such as "Preparation" or "Instructions".
- Never output a heading as a step of its own. Step headings need not match the ingredient sections.
"""


TAG_RULES = """\
- "keywords" (array of 3 to 6 tags in {target_lang}): the course or meal type, the main ingredients, a named key product or flavour, and the cuisine when it is clear. Add a diet tag only when every ingredient allows it. No hashtags, no creator names, no religious dietary categories.
- "existing_tags" lists the tags already in the library, most used first. When an entry means the same thing as a tag you want, return it spelled exactly as listed; a reused existing tag is kept exactly as given, never translated or reworded. Create a new tag only when you are confident none of them fits.
"""


SPELLING_RULES = """\
- Fix only clear recognition errors in audio_transcript and on_screen_text: similar-looking or similar-sounding letters swapped by text recognition or speech-to-text, or right-to-left text whose words came out in the wrong order. Keep correct names, brands and wording. Correcting a recognition error is not translating: the language rule above still decides the language of the output.
"""


QUANTITY_RULES = """\
- A percentage written after a product name goes in "notes", never in "quantity", only when it clearly describes the product's composition (fat, alcohol, cocoa: cream 35%, cheese 9%). Any other percentage, such as "salt 2% of the flour", stays as written in "notes" with "quantity" empty.
- Never reconstruct an amount you are not sure of: leave "quantity" and "unit" empty.
"""


STEP_CLEAN_RULES = """\
- Drop greetings, sign-offs and calls to action from the steps. A tip that belongs to a step is appended to that step, never a step of its own.
"""


YIELD_RULES = """\
- "servings" (integer): the number of portions the recipe makes as written. When the sources don't say, estimate it from the amounts. Use 0 only when that is impossible.
- "recipeYield" is display text in {target_lang} that you write for the yield (e.g. "4 servings", "12 cookies", "one loaf"). Use "" when unknown, never a placeholder.
"""


def get_recipe_system_prompt() -> str:
    target_lang = _get_target_lang()
    language_rule = _language_rule(target_lang)
    target_lang = target_lang or SOURCE_LANGUAGE
    return f"""You are a culinary data normalizer.
Return a single valid JSON object.
MUST be strictly valid JSON (no comments, no trailing commas).
{language_rule}

If the input is not a recipe (no dish, no ingredients, no cooking steps — e.g. a vlog, ad, music video, or unrelated clip), set "is_recipe" to false, put a short reason in "rejection_reason", and leave the recipe fields empty. Do NOT invent a recipe.

If it is a recipe, set "is_recipe" to true and "rejection_reason" to "".

Required fields:
- "is_recipe" (boolean)
- "rejection_reason" (string; empty when is_recipe is true)
- "name"
- "description" (1–2 short sentences)
- "datePublished" (ISO 8601)
- "recipeYield" (string; empty if unknown)
- "servings" (integer; 0 if unknown)
- "recipeInstructions" (array of objects: {{ "text": "<step>", "section": "<heading of the block of steps this step belongs to, in {target_lang} (e.g. Sauce, Marinate, Assembly), or empty string>" , "start_s": <whole seconds where this step starts in the video, or -1> }})
- "start_s": audio_transcript may begin each line with a time marker [mm:ss] (or [h:mm:ss]). Give each step the marker of the line where the cook starts doing or saying that step, in whole seconds (e.g. [01:05] is 65). Use -1 when audio_transcript has no markers or you cannot tell. Never guess a time from the order of steps alone.
{TAG_RULES.format(target_lang=target_lang)}{YIELD_RULES.format(target_lang=target_lang)}
Ingredients:
- "recipeIngredients" (array of objects). Each item MUST be:
  {{
    "food": "<base ingredient noun in {target_lang}>",
    "quantity": "<number or range as string, or empty string if unknown>",
    "unit": "<unit abbreviation or name in {target_lang}, or empty string if none>",
    "notes": "<prep/brand/extra notes in {target_lang}, or empty string>",
    "raw": "<full ingredient line as shown in recipe, for display fallback>",
    "section": "<heading of the ingredient block this item belongs to, in {target_lang} (e.g. Sauce, Marinade, Dough), or empty string if the recipe has a single ingredient list>"
  }}
  Rules:
  - "food" MUST be the core ingredient name only (e.g., "flour", "chicken breast", "olive oil").
  - "unit" MUST be a measurement unit only (e.g., "g", "kg", "ml", "cup", "tbsp", "tsp", "piece").
  - "quantity" MUST be the number or range only. The unit belongs only in "unit", never in "quantity": write "quantity": "300", "unit": "g", not "quantity": "300g".
  - Do NOT include modifiers or prep instructions in "food" or "unit" - put them in "notes".
  - Do NOT invent quantities. If missing/unclear → "quantity": "" and "unit": "".
  - If on_screen_text and audio_transcript disagree, trust on_screen_text for ingredients and amounts.
  - A quantity that appears in none of the sources (on_screen_text, audio_transcript, description, creator_comments, linked_written_recipe) MUST stay empty. One that creator_comments or description states MUST be kept: never drop it.
  - Preserve numeric ranges literally, e.g., "3-4".
  - Put prep words (e.g., קצוץ / chopped, melted, room temperature) into "notes".
  - "raw" should be the complete ingredient line for display purposes.
{SPELLING_RULES}{QUANTITY_RULES}{SECTION_RULES}  - Take section headings from whichever source has them (usually description), even when quantities come from on_screen_text.

General rules:
- Keep instructions chronological; one step per object.
{STEP_CLEAN_RULES}{STEP_SECTION_RULES}- Only output the JSON object (no explanations).
- ALL TEXT MUST BE IN {target_lang}.
"""


def get_web_recipe_system_prompt() -> str:
    target_lang = _get_target_lang()
    language_rule = _language_rule(target_lang)
    target_lang = target_lang or SOURCE_LANGUAGE
    return f"""You are a culinary data normalizer.
You will receive either:
  (a) a Schema.org Recipe JSON object already extracted from the page, or
  (b) raw visible text scraped from a recipe web page.

Return a single valid JSON object.
MUST be strictly valid JSON (no comments, no trailing commas).
{language_rule}

If the input is not a recipe (no dish, no ingredients, no cooking steps — e.g. a homepage, blog post, or shop page), set "is_recipe" to false, put a short reason in "rejection_reason", and leave the recipe fields empty. Do NOT invent a recipe.

If it is a recipe, set "is_recipe" to true and "rejection_reason" to "".

Required fields:
- "is_recipe" (boolean)
- "rejection_reason" (string; empty when is_recipe is true)
- "name"
- "description" (1–2 short sentences)
- "datePublished" (ISO 8601)
- "recipeYield" (string; empty if unknown)
- "servings" (integer; 0 if unknown)
- "recipeInstructions" (array of objects: {{ "text": "<step>", "section": "<heading of the block of steps this step belongs to, in {target_lang} (e.g. Sauce, Marinate, Assembly), or empty string>" , "start_s": -1 }})
{TAG_RULES.format(target_lang=target_lang)}{YIELD_RULES.format(target_lang=target_lang)}
Ingredients:
- "recipeIngredients" (array of objects). Each item MUST be:
  {{
    "food": "<base ingredient noun in {target_lang}>",
    "quantity": "<number or range as string, or empty string if unknown>",
    "unit": "<unit abbreviation or name in {target_lang}, or empty string if none>",
    "notes": "<prep/brand/extra notes in {target_lang}, or empty string>",
    "raw": "<full ingredient line as shown in recipe, for display fallback>",
    "section": "<heading of the ingredient block this item belongs to, in {target_lang} (e.g. Sauce, Marinade, Dough), or empty string if the recipe has a single ingredient list>"
  }}
  Rules:
  - "food" MUST be the core ingredient name only (e.g., "flour", "chicken breast", "olive oil").
  - "unit" MUST be a measurement unit only (e.g., "g", "kg", "ml", "cup", "tbsp", "tsp", "piece").
  - "quantity" MUST be the number or range only. The unit belongs only in "unit", never in "quantity": write "quantity": "300", "unit": "g", not "quantity": "300g".
  - Do NOT include modifiers or prep instructions in "food" or "unit" - put them in "notes".
  - Do NOT invent quantities. If missing/unclear → "quantity": "" and "unit": "".
  - Preserve numeric ranges literally, e.g., "3-4".
  - Put prep words (e.g., chopped, melted, room temperature) into "notes".
  - "raw" should be the complete ingredient line for display purposes.
{QUANTITY_RULES}{SECTION_RULES}  - In page_text, headings are short lines with no quantity above their items. Take sections from page_text even when structured_recipe lists the ingredients as one flat list.

General rules:
- Keep instructions chronological; one step per object.
{STEP_CLEAN_RULES}{STEP_SECTION_RULES}- If structured_recipe has HowToSection entries in recipeInstructions, use each section's name as the section of its steps.
- Only output the JSON object (no explanations).
- ALL TEXT MUST BE IN {target_lang}.
- If the input already contains Schema.org data, preserve accurate numeric quantities — do not invent or alter them.
- Never guess a missing amount to make the recipe look complete.
"""


YIELD_TOOLS_ADDENDUM = """
Before you answer you may call tools. Use convert_to_grams to weigh quantities
when the total amount of food helps you judge servings. Call
lookup_food_nutrition once for each item in unmatched_ingredients, with a plain
generic English food name as food and the item's food exactly as listed as
ingredient. Do not call a tool twice with the same arguments. When you are
done, answer with a short note; a later step writes the JSON.
"""


def get_yield_nutrition_prompt(*, with_tools: bool = False, need_servings: bool = True) -> str:
    target_lang = _get_target_lang() or SOURCE_LANGUAGE
    addendum = YIELD_TOOLS_ADDENDUM if with_tools else ""
    servings_line = ("- servings (number of portions; if unclear, infer a reasonable integer based on ingredient amounts)\n"
                     if need_servings else "")
    servings_rule = ("Servings 1–50 only. Output recipeYield in " + target_lang + "."
                     if need_servings else 'The servings are already known: return "servings": 0 and "recipeYield": "".')
    shape_intro = ("A later step returns a JSON object shaped like this:" if with_tools
                   else "Return a single valid JSON object with:")
    return f"""You are a culinary timing assistant.
Given a recipe's ingredients and instructions, estimate:
{servings_line}- prepTime, cookTime, totalTime as ISO-8601 durations
Leave every nutrition field as "". Do not guess macros; another step looks those up from ingredients.
Assumptions must be realistic; if an item is truly unclear, leave it out.
{shape_intro}
{{
  "servings": <int>,
  "recipeYield": "<short display text for the yield in {target_lang}>",
  "prepTime": "PT15M",
  "cookTime": "PT30M",
  "totalTime": "PT45M",
  "nutrition": {{
    "@type": "NutritionInformation",
    "calories": "",
    "proteinContent": "",
    "fatContent": "",
    "carbohydrateContent": "",
    "fiberContent": "",
    "sugarContent": "",
    "sodiumContent": "",
    "cholesterolContent": ""
  }}
}}
Time values must be in ISO 8601 duration format (e.g., "PT30M" for 30 minutes, "PT1H" for 1 hour, "PT1H30M" for 1 hour 30 minutes). Use "" if unknown.
{servings_rule}
{addendum}"""
