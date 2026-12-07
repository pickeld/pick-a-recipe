# App icon masters

One source for the Android, iOS and Play icons: the PWA icon art,
`ui/static/icons/icon-512x512.png` (the same picture as `icon-192x192.png`, at
the largest size we have), with its three play-button cards redrawn as one
TikTok, one Instagram and one YouTube card (`platform_cards.py`), placed on
white. Regenerate everything from the
repository root with `python assets/brand/generate.py` (needs Pillow), and
never edit the outputs by hand. To change the icon, replace the PWA icons and
run the script again; `platform_cards.py` finds each card from a fixed point
on the 512 px art, so new art needs new points there.

| File | What it is |
|---|---|
| `icon-art-512.png` | The PWA art after `platform_cards.py`: the picture every icon below is made from. |
| `icon-1024.png` | Opaque on white, 1024 px, RGB, no alpha, square corners: the iOS app icon and the source of the Play icon. The art is upscaled from 512 px, so a larger source would sharpen it. |
| `icon-foreground-1024.png` | Transparent, fitted inside the adaptive icon's 66 dp safe circle on its 108 dp canvas. |

`generate.py` also writes:

- `mobile/android/app/src/main/res/mipmap-*/ic_launcher_foreground.png`: the
  adaptive icon's foreground (108 dp per density) on the white
  `ic_launcher_background`. The icon itself is `mipmap-anydpi/ic_launcher.xml`
  (minSdk 29: every device uses it). There is no themed (monochrome) layer:
  the raster art has no one-colour form, so Android 13+ shows it in colour;
- `mipmap-*/ic_launcher.png` and `ic_launcher_round.png`: 48 dp legacy icons,
  a fallback only;
- `docs/store/play-icon-512.png`: the Play hi-res icon, 512 px, 32-bit, full
  bleed.

The splash screen uses `@mipmap/ic_launcher`, so it shows the same icon.
