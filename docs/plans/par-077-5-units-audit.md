# PAR-077 step 5: metric and US conversion audit

Owner request: make sure the conversions between metric and US are really correct.
Scope: our deterministic conversion of already-structured amounts and units
(`kitchen/convert.py`, `units.py`, `kitchen/quantities.py`, `kitchen/export_units.py`,
shopping sums). No text parsing of model output. Server-side only: both apps show
the recipe page in the WebView, so no native change.

## Convention

One set of constants in `units.py`, the US label (FDA) measures:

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
- US volume: under 0.3 ml stays ml, under 15 ml teaspoons (1/8, 1/4, 1/2, 3/4, 1,
  then quarters), under 60 ml tablespoons (halves). From 60 ml cups at 1/4, 1/3,
  1/2, 2/3, 3/4. Under one cup, an amount no measuring cup matches within 3% reads
  in tablespoons ("10 tbsp", not "5/8 cup"). Above one cup the nearest of those
  fractions (error at most 1/8 cup = 30 ml). No quarts or gallons.
- Ranges: both ends use the unit the lower end converts to
  (`convert_range`, used by the recipe page and the exports).
- Round trip tolerance: metric -> US -> metric stays within half a display step of
  the US unit plus the metric display rounding (test `half_step`).
- Scaling commutes within the same tolerance (scaled-then-converted vs
  converted-then-scaled, factors 0.5, 1.5, 2, 3).

## Findings (before the fix)

See the PR description for the table. Summary: inconsistent pint/quart/gallon,
15 7/8 oz, 5/8 cup, "1000 g", "1.2" shown beside "ml" in ranges, a metric amount
rounded two ways (page vs export), tiny amounts shown as 0, plural pints and
quarts unknown.
