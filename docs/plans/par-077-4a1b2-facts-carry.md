# PAR-077 step 4a1b2: per-ingredient facts kept across library edits and staged imports (backend only)

Stacked on 4a1b1 (`par-077-4a1b1-facts-storage-api`: columns, storage, API), on 4a1a (validation and
arithmetic). The next branch, 4a2a, adds deadlines; 4a2b adds the AI call that produces the facts and reuses
`carry_facts` for the approval.

## Approach

1. Staged imports. `importers.clean_schema` drops `facts` from both ingredient lists of every source (JSON-LD
   of a page, a JSON file, Paprika), so a source never brings them. A committed staged import is saved with
   `trusted_facts` (the staged rows are the server's own), and a staged import override gets its staged facts
   back only for a row that is unchanged (`import_api.apply_override` with `recipes.reattach_facts`); any facts
   the browser sent are dropped first.
2. Library edits. The browser editor sends every ingredient back as the text it displayed, plain strings or
   `{raw, section}`. `update_recipe` matches each such line one to one against the stored rows and reuses the
   stored row (its food, unit, quantity parse and facts): first on text and section, then, for a line whose
   heading alone changed, the one stored row left with that text when exactly one line left has it (its section
   is updated). Only unmatched lines are re-read. An unmatched line keeps the facts of an unchanged stored row
   with the same food, quantity, unit and notes (a structured payload) and loses them when any changed.
3. `recipes.carry_facts` does that matching for edits, staged overrides and (4a2b) the approval: one to one, and
   first within the same section, over every prior row, those without facts included, so a row never takes the
   facts of its removed twin under another heading. Only then may a row move across sections, when one row on
   each side has those fields.

## Parity

Server-only. No API shape change, no `contracts/**`, bridge, `parity.yaml` or app-facing route changes, so no
`mobile-impact` trigger. Both apps are unaffected.

## Tests

`tests/test_ingredient_facts_storage.py` (library edits and staged imports): the library round trips with the
browser editor's real payload (rename-only save, sections, a renamed heading, the same line in two sections, an
edited line, a structured patch), a staged override, the same line under two headings (one removed, with and
without facts on the other, in a staged override and a structured edit), and a line moved under another
heading. `tests/test_import_facts_http.py`: over HTTP, client facts on the staging endpoint and in a commit
override, in both ingredient lists, are dropped (control: 200 g flour is 728 kcal from the table).

## Changes from the plan

Review findings that changed this part since the first draft (`par-077-4a1-ingredient-facts`), and the split:

- Split for size from 4a1b: storage and the API are 4a1b1.
- An unrelated library edit erased facts: the editor round-trips raw text and the server re-read it before
  matching, so `1 package sugar` became food "package sugar", no unit, no grams. Unchanged text rows are matched
  against the stored rows first (point 2).
- Staged import overrides accepted client facts. Staged facts come back only for unchanged rows (point 1).
- Staged imports still accepted client facts: `clean_schema` stripped them from `recipeIngredients` only, and
  normalization reads object rows of `recipeIngredient` too. The staging endpoint and a commit override saved
  1 kcal per 100 g of flour (control 364). Both lists are cleaned, and `recipeIngredient` rows never carry
  facts, trusted caller or not.
- Renaming a heading dropped its lines' facts (text equal, section changed). The unambiguous stored row is
  reused with the new section (point 2).
- Carrying facts ignored sections: with the same line under Filling (250 g) and Frosting (500 g), removing the
  Filling row gave Frosting 250 g (found in 4a2's approval; the staged override and structured edits did the
  same). Matching is within the section first (point 3).
- Rows without facts were left out before matching, so with Frosting unweighed and Filling (250 g) removed,
  Frosting still took 250 g, in the staged override, a structured edit and the approval. Every prior row, with
  or without facts, is matched within its section first; only then is an unambiguous move across sections
  considered (point 3).
