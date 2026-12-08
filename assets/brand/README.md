# App icon masters

One source for the web, Android, iOS and Play icons: the PWA icon art,
`ui/static/icons/icon-512x512.png` (the same picture as `icon-192x192.png`, at
the largest size we have), placed on white. Regenerate everything from the
repository root with `python assets/brand/generate.py` (needs Pillow), and
never edit the outputs by hand. To change the icon, replace the PWA icons and
run the script again.

| File | What it is |
|---|---|
| `icon-1024.png` | Opaque on white, 1024 px, RGB, no alpha, square corners: the iOS app icon and the source of the Play icon. The art is upscaled from 512 px, so a larger source would sharpen it. |
| `icon-foreground-1024.png` | Transparent, fitted inside the adaptive icon's 66 dp safe circle on its 108 dp canvas. |

`generate.py` also writes:

- `mobile/android/app/src/main/res/mipmap-*/ic_launcher_foreground.png`: the
  adaptive icon's foreground (108 dp per density) on the white
  `ic_launcher_background`. The icon itself is `mipmap-anydpi/ic_launcher.xml`
  (minSdk 29: every device uses it);
- `mipmap-*/ic_launcher_monochrome.png`: the Android 13+ themed-icon layer,
  the art as one-colour line work (dark outlines solid, light fills faded). The
  launcher tints it, so only its alpha matters. Lint requires it
  (`MonochromeLauncherIcon`);
- `mipmap-*/ic_launcher.png` and `ic_launcher_round.png`: 48 dp legacy icons,
  a fallback only;
- `docs/store/play-icon-512.png`: the Play hi-res icon, 512 px, 32-bit, full
  bleed.

- `ui/frontend/public/icons/*.png`: a copy of the PWA icons the React build
  ships (the source is `ui/static/icons`, which Flask's legacy pages use);
- `ui/frontend/public/favicon.ico`, `favicon-96x96.png` (transparent, cropped
  to the art) and `apple-touch-icon.png` (180 px, opaque on white): the tab
  and iOS home-screen icons `index.html` links;
- `mobile/ios/PickARecipe/Resources/Assets.xcassets/AppIcon.appiconset`: the
  1024 px master as iOS's single-size app icon
  (`ASSETCATALOG_COMPILER_APPICON_NAME` in `mobile/ios/project.yml`).

The web app shows the same art in the sidebar, sign-in and setup pages
(`ui/frontend/src/components/brand-logo.tsx`), and the product name is spelled
`Pick-a-Recipe` everywhere. `tests/test_brand_assets.py` fails when a copy
drifts.

The splash screen uses `@mipmap/ic_launcher`, so it shows the same icon.
