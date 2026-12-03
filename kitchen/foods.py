"""Food keyword lists shared by the Sous Chef diet filters and kosher tagging.

The supermarket aisle map in ``kitchen.aisles`` is the base vocabulary. The
lists here regroup it by what a food is (meat, fish, dairy, eggs) rather than
where it is shelved: the dairy aisle holds eggs, but eggs are not dairy.
"""

from __future__ import annotations

from kitchen.aisles import _KEYWORDS

MEAT: tuple[str, ...] = _KEYWORDS["meat"]
FISH: tuple[str, ...] = _KEYWORDS["fish"] + ("דגים", "fillet of")
EGGS: tuple[str, ...] = ("egg", "ביצ")
DAIRY: tuple[str, ...] = tuple(w for w in _KEYWORDS["dairy"] if w not in EGGS)
ANIMAL_EXTRA: tuple[str, ...] = ("honey", "gelatin", "דבש", "ג'לטין")
GLUTEN: tuple[str, ...] = (
    "flour", "bread", "pasta", "noodle", "couscous", "bulgur", "semolina", "breadcrumb", "pita",
    "קמח", "לחם", "פסטה", "אטריות", "קוסקוס", "בורגול", "סולת", "פירורי לחם", "פיתה",
)

# Plant foods whose names contain an animal keyword ("butter", "milk", "egg").
PLANT_LOOKALIKES: tuple[str, ...] = (
    "eggplant", "peanut butter", "almond butter", "nut butter", "coconut milk", "coconut cream",
    "almond milk", "oat milk", "soy milk", "rice milk", "cocoa butter", "butternut", "butter bean",
    "cream of tartar", "חלב קוקוס", "שמנת קוקוס", "חלב שקדים", "חלב סויה", "חלב שיבולת",
    "חמאת בוטנים", "חמאת שקדים", "חמאת קקאו",
)
# Words that say a food lacks gluten, so "gluten-free flour" is not flour.
GLUTEN_FREE_MARKERS: tuple[str, ...] = ("gluten-free", "gluten free", "ללא גלוטן")


def has_hebrew(text: str) -> bool:
    return any("֐" <= ch <= "׿" for ch in text)


def keyword_in(word: str, text: str) -> bool:
    """Whether a keyword occurs in casefolded ``text``.

    Hebrew keywords are stems (e.g. "דג"), so they match only at word starts
    (allowing the ה/ו/ב/ל/מ/ש prefixes), or "דג" would hit "דגנים". English
    keywords match anywhere. A Hebrew phrase matches where it starts a word.
    """
    if has_hebrew(word):
        if " " in word:
            # A phrase ("שמנת מתוקה") can't match one token: find it at a word start.
            return f" {word}" in f" {text}"
        return any(
            tok == word or (tok.startswith(word) and len(word) > 2)
            or (tok[:1] in "הובלמש" and tok[1:] == word)
            for tok in text.split()
        )
    return word in text


def strip_phrases(text: str, phrases: tuple[str, ...], marker: str = " ") -> tuple[str, bool]:
    """Replace each phrase with ``marker``; report whether any was found."""
    found = False
    for phrase in phrases:
        if phrase in text:
            text = text.replace(phrase, marker)
            found = True
    return text, found
