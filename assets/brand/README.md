# App icon masters

One source for the Android, iOS and Play icons: a chef hat with a robot eye,
and a robot arm holding a recipe card, on `#0a0a0a` (the PWA `theme_color`).
It is drawn as vector shapes in `generate.py`. Regenerate everything from the
repository root with `python assets/brand/generate.py` (needs Pillow), and
never edit the outputs by hand.

| File | What it is |
|---|---|
| `icon.svg` | The opaque master on `#0a0a0a`. |
| `icon-1024.png` | The same at 1024 px, RGB, no alpha, square corners: the iOS app icon and the source of the Play icon. |
| `icon-foreground.svg`, `icon-foreground-1024.png` | Transparent, fitted inside the adaptive icon's 66 dp safe circle on its 108 dp canvas. |
| `icon-monochrome.svg` | The Android 13 themed-icon silhouette: the hat, arm and card in one colour. |

`generate.py` also writes:

- `mobile/android/app/src/main/res/drawable/ic_launcher_foreground.xml` and
  `ic_launcher_monochrome.xml`: the adaptive icon's vector layers. The icon
  itself is `mipmap-anydpi/ic_launcher.xml` (minSdk 29: every device uses it);
- `mipmap-*/ic_launcher.png` and `ic_launcher_round.png`: 48 dp legacy icons,
  a fallback only;
- `docs/store/play-icon-512.png`: the Play hi-res icon, 512 px, 32-bit, full
  bleed.

Rasters are drawn at 4x and downsampled with Lanczos, so every size is sharp.
The PWA icons in `ui/frontend/public/icons` still use the older art.
