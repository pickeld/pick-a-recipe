"""A library recipe as a Cooklang (``.cook``) file.

Follows https://cooklang.org/docs/spec/: YAML front matter for metadata, one
paragraph per step, ``== Section ==`` lines, and ingredients and timers inline
in the step text. Ingredients go where the step text mentions them, using the
step's ``ingredient_refs`` and the same name matching that built them.

Cooklang has no ingredient list of its own, so an ingredient no step mentions
goes into a short step that lists it. That step sits at the top of the step
section of the same name as the ingredient's section, or else before the first
step, so every ingredient still reaches the file and its shopping list.

Text from the recipe is escaped with a backslash wherever Cooklang would read
it as syntax: ``@ # ~ { } \\``, the ``--`` and ``[-`` comment openers, and a
``=`` or ``>`` that opens a paragraph. Names, units and notes inside a
component cannot be escaped portably, so those characters are dropped there.
"""

from __future__ import annotations

import re
import unicodedata

import yaml

from helpers import parse_iso_duration
from kitchen.export_units import library_export_copy
from kitchen.recipes import slugify
from kitchen.timers import find_durations

_WORD = r"\w֐-׿"
_HEBREW_PREFIX = r"(?:[הובלמשכ](?=[֐-׿]))?"
# Hebrew duration words as Cooklang amount and unit.
_HEBREW_WORD_AMOUNTS = {
    "חצי שעה": ("1/2", "שעה"), "רבע שעה": ("1/4", "שעה"), "שעה וחצי": ("1 1/2", "שעות"),
    "שעתיים": ("2", "שעות"), "דקה": ("1", "דקה"),
}
_LEFTOVER_LABEL = {"he": "מצרכים:"}
_DENOMINATORS = (2, 3, 4, 8)


# ===== Escaping =====

def escape_text(text: str) -> str:
    """Plain step text that a Cooklang parser reads back as the same text."""
    out: list[str] = []
    for i, c in enumerate(text):
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if c in "@#~{}\\" or (c == "-" and nxt == "-") or (c == "[" and nxt == "-"):
            out.append("\\" + c)
        else:
            out.append(c)
    return "".join(out)


def _paragraph(text: str) -> str:
    """Escaped text that opens a paragraph: no section line, note or front matter."""
    return "\\" + text if text[:1] in ("=", ">") else text


def _component_text(text: str) -> str:
    """A name, unit or note safe inside a component, where escapes are not portable."""
    text = "".join(
        c for c in unicodedata.normalize("NFC", text or "")
        if c not in "@#~{}()%\\|" and unicodedata.category(c) not in ("Cc", "Cf")
    )
    text = re.sub(r"-{2,}", "-", text).replace("[-", "[ -").replace("-]", "- ]")
    return " ".join(text.split())


def _clean(text: str) -> str:
    """Step text on one line: a blank line would end the step."""
    return " ".join((text or "").split())


# ===== Amounts =====

def format_number(value: float) -> str:
    """``0.5`` → ``1/2``, ``1.5`` → ``1 1/2``; other values as short decimals."""
    whole = int(value)
    rest = value - whole
    if abs(rest) < 1e-6:
        return str(whole)
    for d in _DENOMINATORS:
        n = rest * d
        if abs(n - round(n)) < 1e-6:
            frac = f"{round(n)}/{d}"
            return f"{whole} {frac}" if whole else frac
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _amount(ing: dict) -> tuple[str, str]:
    """``(amount, extra note)``: the braces' content, and quantity text that is not a number."""
    value, high = ing.get("amount"), ing.get("amount_max")
    unit = _component_text(ing.get("unit") or "")
    if value is None:
        words = _component_text(" ".join(p for p in (ing.get("quantity") or "", ing.get("unit") or "") if p))
        return "", words
    text = format_number(value)
    if high is not None and high != value:
        text += "-" + format_number(high)
    if not ing.get("scalable"):
        text = "=" + text
    return text + (f"%{unit}" if unit else ""), ""


def _ingredient(ing: dict, first: bool) -> str:
    name = _component_text(ing.get("food") or "").lstrip("?=").strip() or "ingredient"
    mark = "?" if ing.get("optional") else ""
    if not first:
        return f"@{mark}{name}{{}}"
    amount, extra = _amount(ing)
    note = _component_text(", ".join(p for p in (extra, ing.get("notes") or "") if p))
    return f"@{mark}{name}{{{amount}}}" + (f"({note})" if note else "")


def _timer(found: dict) -> str:
    if found["word"]:
        amount, unit = _HEBREW_WORD_AMOUNTS[found["word"]]
    else:
        amount = found["low"].replace(",", ".")
        if found["high"]:
            amount += "-" + found["high"].replace(",", ".")
        unit = found["unit"]
    return f"~{{{amount}%{_component_text(unit)}}}"


# ===== Steps =====

def _candidates(food: str) -> list[str]:
    """The names a step may use for ``food``, longest first, as the step linking matches them."""
    words = [w for w in re.split(r"[\s,]+", food) if len(w) >= 3]
    out = [food]
    for w in (words[-1:] + words[:1]) if words else []:
        if w not in out:
            out.append(w)
    return [c for c in out if c]


def _find(text: str, name: str, taken: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The first free span that says ``name``, to the end of its last word.

    A Hebrew word may carry a one-letter prefix ("שמן הזית" for "שמן זית"), so the
    component replaces the whole phrase instead of leaving half of it behind.
    """
    words = r"\s+".join(_HEBREW_PREFIX + re.escape(w) for w in name.split())
    pattern = re.compile(rf"(?<![{_WORD}]){words}[{_WORD}]*", re.IGNORECASE)
    for match in pattern.finditer(text):
        s, e = match.span()
        if not any(s < te and ts < e for ts, te in taken):
            return s, e
    return None


def _render_step(text: str, refs: list[int], by_position: dict[int, dict], used: set[int]) -> str:
    """One step paragraph, with its timers and the linked ingredients it mentions inline."""
    spans: list[tuple[int, int, str]] = []
    taken: list[tuple[int, int]] = []
    for found in find_durations(text):
        span = (found["start"], found["end"])
        if not any(span[0] < te and ts < span[1] for ts, te in taken):
            spans.append((*span, _timer(found)))
            taken.append(span)
    linked = [by_position[r] for r in dict.fromkeys(refs) if r in by_position]
    placed: dict[int, tuple[int, int]] = {}
    # The whole name first, so "olive oil" is not claimed as the "oil" of another ingredient.
    for whole_name in (True, False):
        for ing in linked:
            if ing["position"] in placed:
                continue
            names = _candidates(ing["food"])
            for name in names[:1] if whole_name else names[1:]:
                span = _find(text, name, taken)
                if span:
                    placed[ing["position"]] = span
                    taken.append(span)
                    break
    for ing in linked:
        if ing["position"] in placed:
            first = ing["position"] not in used
            used.add(ing["position"])
            spans.append((*placed[ing["position"]], _ingredient(ing, first)))
    spans.sort()
    out: list[str] = []
    pos = 0
    for start, end, component in spans + [(len(text), len(text), "")]:
        plain = escape_text(text[pos:start])
        # Text right after a component that opens with "(" would read as its note.
        if out and plain.startswith("("):
            plain = "\\" + plain
        out += [plain, component]
        pos = end
    return _paragraph("".join(out))


def _section_line(name: str) -> str:
    name = _component_text(name).strip("= ")
    return f"== {name} ==" if name else "=="


def _leftover_step(label: str, ingredients: list[dict], used: set[int]) -> str:
    parts = []
    for ing in ingredients:
        parts.append(_ingredient(ing, ing["position"] not in used))
        used.add(ing["position"])
    return _paragraph(f"{escape_text(label)} " + ", ".join(parts))


def _body(data: dict) -> list[str]:
    ingredients = data.get("ingredients") or []
    steps = data.get("steps") or []
    by_position = {i["position"]: i for i in ingredients}
    cleaned = [_clean(s.get("text") or "") for s in steps]

    # Which ingredients a step will show inline: a dry run that renders nothing.
    mentioned: set[int] = set()
    for step, text in zip(steps, cleaned):
        _render_step(text, step.get("ingredient_refs") or [], by_position, mentioned)
    leftovers = [i for i in ingredients if i["position"] not in mentioned]

    label = _LEFTOVER_LABEL.get((data.get("language") or "")[:2], "Ingredients:")
    step_sections = {_clean(s.get("section") or "").casefold() for s in steps if s.get("section")}
    groups: dict[str, list[dict]] = {}
    for ing in leftovers:
        groups.setdefault(_clean(ing.get("section") or ""), []).append(ing)

    used: set[int] = set()
    paragraphs: list[str] = []
    for section, group in groups.items():
        if section and section.casefold() in step_sections:
            continue
        paragraphs.append(_leftover_step(f"{section}:" if section else label, group, used))
    current = ""
    for step, text in zip(steps, cleaned):
        section = _clean(step.get("section") or "")
        if section != current:
            paragraphs.append(_section_line(section))
            current = section
            for name, group in list(groups.items()):
                if name and name.casefold() == section.casefold():
                    paragraphs.append(_leftover_step(label, group, used))
                    groups.pop(name)
        if text:
            paragraphs.append(_render_step(text, step.get("ingredient_refs") or [], by_position, used))
    return paragraphs


# ===== Metadata =====

def _duration(value: str | None) -> str | None:
    """An ISO 8601 duration as Cooklang writes one (``1h30m``); free text as is."""
    if not value:
        return None
    minutes = parse_iso_duration(value)
    if not minutes:
        return None if str(value).upper().startswith("P") else _clean(value)
    hours, rest = divmod(int(minutes), 60)
    return (f"{hours}h" if hours else "") + (f"{rest}m" if rest or not hours else "")


def _metadata(data: dict) -> dict:
    servings = data.get("base_servings")
    meta: dict = {
        "title": data.get("name"),
        "description": _clean(data.get("description") or "") or None,
        "servings": (int(servings) if float(servings).is_integer() else servings) if servings
        else (data.get("yield_text") or None),
        "source": data.get("source_url") or None,
        "author": (data.get("creator") or {}).get("name") or None,
        "tags": list(data.get("tags") or []) or None,
        "cuisine": data.get("cuisine") or None,
        "course": data.get("category") or None,
        "prep time": _duration(data.get("prep_time")),
        "cook time": _duration(data.get("cook_time")),
        "time": _duration(data.get("total_time")),
        "locale": data.get("language") or None,
    }
    return {k: v for k, v in meta.items() if v not in (None, "", [])}


# ===== File =====

def recipe_to_cooklang(data: dict, *, units: str = "original") -> str:
    """The ``.cook`` text for a recipe as ``recipes.get_recipe`` returns it (unscaled), in ``units``."""
    data = library_export_copy(data, units)
    front = yaml.safe_dump(
        _metadata(data), allow_unicode=True, sort_keys=False, default_flow_style=False, width=10_000,
    )
    return "---\n" + front + "---\n\n" + "\n\n".join(_body(data)) + "\n"


def filename(data: dict) -> str:
    """A safe ASCII ``<slug>.cook``; the recipe id when the name has no Latin letters or digits."""
    folded = unicodedata.normalize("NFKD", slugify(data.get("name") or ""))  # "crêpes" → "crepes"
    slug = "".join(c for c in folded if c.isascii() and (c.isalnum() or c == "-"))
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    if not slug:
        slug = re.sub(r"[^A-Za-z0-9-]", "", str(data.get("id") or "")) or "recipe"
    return f"{slug}.cook"
