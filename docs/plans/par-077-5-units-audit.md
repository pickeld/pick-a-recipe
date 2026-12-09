# PAR-077 step 5: metric and US conversion audit

Owner request: make sure the conversions between metric and US are really correct.
Scope: our deterministic conversion of already-structured amounts and units
(`kitchen/convert.py`, `units.py`, `kitchen/quantities.py`, `kitchen/export_units.py`,
shopping sums). No text parsing of model output. Server-side only: both apps show
the recipe page in the WebView, so no native change.

## Convention

One set of constants in `units.py`. Volumes follow the FDA label measures
(tsp 5 ml, tbsp 15, cup 240, fl oz 30); pint, quart and gallon are app-derived
(480, 960, 3840 ml: 2 cups, 2 pints, 4 quarts), not FDA values. Mass is
customary (oz 28.35 g, lb 453.6 g). 21 CFR 101.9 uses 28 g for a label ounce;
we keep 28.35 g because a cook weighing 450 g wants "1 lb", not "16 oz".

| Unit | ml / g | Customary | Off by |
| --- | --- | --- | --- |
| tsp | 5 | 4.929 | 1.4% |
| tbsp | 15 | 14.787 | 1.4% |
| fl oz | 30 | 29.574 | 1.4% |
| cup | 240 | 236.588 | 1.4% |
| pint | 480 (was 473) | 473.176 | 1.4% |
| quart | 960 (was 946) | 946.353 | 1.4% |
| gallon | 3840 (was 3785) | 3785.41 | 1.4% |
| oz | 28.35 | 28.3495 | 0.0% |
| lb | 453.6 | 453.592 | 0.0% |

Why not the customary sizes: Israeli recipes (and most of our Hebrew sources) use a
240 ml cup, a US label does too, and measuring cups sold in both countries are 240 ml.
Mixing 240 for the cup with 473 for the pint made 1 pint = 1.97 cups and turned a
pint into 2 cups minus 7 ml on a round trip. Every unit is now built from the one
below (tbsp = 3 tsp, cup = 16 tbsp = 8 fl oz, pint = 2 cups, quart = 2 pints,
gallon = 4 quarts, lb = 16 oz). The cost is at most 1.4% against a US cup, below what
a measuring cup repeats.

## Rules

- Spoons stay spoons. Counts, pinches and unknown units are never touched.
- Units already in the target system stay as written (US: oz, lb, cup, fl oz, pint,
  quart, gallon). Metric re-picks g/kg and ml/l, and Hebrew units show as their
  canonical unit (the page localises it).
- Metric: g/kg and ml/l switch by what the display rounds to (998 g reads "1 kg").
  Display rounding: nearest 10 from 1000, 5 from 100 (error at most 2.5%), whole
  from 10, tenths from 1 (error at most 5%), two places below; never 0.
- US mass: under 14 g stays grams. Ounces in steps of 1/8 (under 1), 1/4 (under 8),
  1/2. From 0.97 lb, pounds in quarters when within 3%; 2 lb and up falls back to
  1/8 lb. 450 g reads "1 lb", not "15 7/8 oz".
- US volume: under 0.3125 ml (half of the smallest spoon, 1/8 tsp = 0.625 ml) stays ml, under 15 ml teaspoons (1/8, 1/4, 1/2, 3/4, 1,
  then quarters), under 60 ml tablespoons (halves). From 60 ml cups at 1/4, 1/3,
  1/2, 2/3, 3/4. Under one cup, an amount no measuring cup matches within 3% reads
  in tablespoons ("10 tbsp", not "5/8 cup"). Above one cup the nearest of those
  fractions (error at most 1/8 cup = 30 ml). No quarts or gallons.
- Ranges: both ends use the unit the lower end converts to
  (`convert_range`, used by the recipe page and the exports), but only if both
  rounded ends stay within 3% in a coarse unit (lb, cup) and stay distinct. If
  not, the next finer unit is tried (oz; tbsp, tsp), and last g or ml. A range
  never shows equal ends unless the source ends were equal: 450-500 g reads
  "16-17½ oz", not "1-1 lb"; 60-68 ml reads "4-4½ tbsp", not "¼ cup".
- Exports write the number the page shows: US steps as decimals with four
  places (⅓ cup is 0.3333; Mealie and Tandoor both parse decimals), metric
  through the page's rounding, and never 0 for a non-zero amount (a tiny
  amount keeps one significant digit: 0.000004 kg exports as 0.004 g).
- Shopping keeps a mixed-unit sum at full precision (0.9976 kg, not 0.998);
  rounding is for display only. The web list rounds g/ml/kg/l with a port of
  the server rule (`roundMetric` in `kitchen-format.ts`, halves to even like
  Python), so 247.5 ml reads 250 on the list, the page and in exports. Chosen
  over a server-sent display string because the list is also edited offline.
- Nutrition (`nutrition.py` `ingredient_grams`, `chef_tools.py`) weighs
  a gallon of water as 3840 g, not 3785 g (a pint 480 g, not 473 g). Stored
  nutrition keeps the old estimate until it is recalculated. Pinned by
  `test_a_gallon_of_water_weighs_3840_g_in_nutrition`.
- Round trip tolerance: metric -> US -> metric stays within half a display step of
  the US unit plus the metric display rounding (test `half_step`).
- Scaling commutes within the same tolerance (scaled-then-converted vs
  converted-then-scaled, factors 0.5, 1.5, 2, 3).

## Findings (before the fix)

See the PR description for the table. Summary: inconsistent pint/quart/gallon,
15 7/8 oz, 5/8 cup, "1000 g", "1.2" shown beside "ml" in ranges, a metric amount
rounded two ways (page vs export), tiny amounts shown as 0, plural pints and
quarts unknown.

## Changes from the plan

- Ranges no longer force the upper end into the lower end's unit when that
  collapses or distorts them (see Rules); the first version did.
- Page and export formatting no longer cut off at six decimals, and exports no
  longer round to two places.
- Spoon cutoff is derived (0.3125 ml), was 0.3 ml.
- Shopping stores unrounded values; the unit is still the one `from_base` picks
  (kg or l above ~1000), because the web shows the stored unit as is.
- Round-trip tests compare formatted text in both directions.

Parent check: metric ranges could still collapse after display rounding ("451-452 g" read "450–450").
`round_decimal_range` keeps the ends apart with finer precision, on the page and in exports.
