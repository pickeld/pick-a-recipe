# PAR-077: coverage counts main ingredients that weren't weighed

Problem: `estimate_nutrition` computed coverage as covered grams / weighed grams, so lines left at
0 g (`grams_basis: unknown`) dropped out of the denominator and a curry with no amounts for its
mains showed coverage 1.0 and 93 kcal per serving.

Change:
- New `grams_basis` value `negligible` (seasonings, water, garnish, "to taste"): valid only with 0 g.
- Grounding prompt: an amountless main ingredient gets a realistic estimate (`estimated`);
  `negligible` for the rest; `unknown` only when even an estimate makes no sense.
- Coverage = min(weight share, line share). Line share = lines with grams > 0 and nutrition /
  (usable lines - negligible lines). Table-path lines count as before (weighed and costed = covered,
  unweighed = uncovered in the line share). Legacy NULL coverage keeps the matched/usable fallback.
- Web (`nutritionDisplay`) and server (`NUTRITION_MIN_SHARE`) read `coverage`: no change.
- Stored coverage values are recomputed lazily as today; no migration.
