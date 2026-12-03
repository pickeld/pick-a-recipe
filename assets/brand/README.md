# App icon masters

One source for the Android, iOS and Play icons. Regenerate everything with
`python assets/brand/generate.py` from the repository root (needs Pillow);
never edit the outputs by hand.

| File | What it is |
|---|---|
| `icon-foreground-1024.png` | Transparent. The subject trimmed and centred so it fits the adaptive icon's 66 dp safe circle on its 108 dp canvas. |
| `icon-1024.png` | Opaque on `#0a0a0a` (the PWA `theme_color`), no alpha, square corners: the iOS app icon and the source of the Play icon. |
| `icon-monochrome.svg` | The Android 13 themed-icon silhouette (chef hat and fork) in the 108-unit canvas, drawn from shapes in `generate.py`. |

`generate.py` also writes:

- `mobile/android/app/src/main/res/mipmap-*/ic_launcher_foreground.png`: the
  adaptive foreground, 108 dp at mdpi to xxxhdpi (108 to 432 px);
- `mipmap-*/ic_launcher.png` and `ic_launcher_round.png`: the 48 dp legacy
  icons (rounded square, circle). minSdk 29 always uses the adaptive icon in
  `mipmap-anydpi`, so these are a fallback only;
- `res/drawable/ic_launcher_monochrome.xml`: the themed-icon layer;
- `docs/store/play-icon-512.png`: the Play hi-res icon, 512 px, full bleed.

Every size is resampled with Lanczos from the PWA icon
`ui/frontend/public/icons/icon-512x512.png`. Its subject is only about
335 x 375 px, so the 1024 px masters are upscales and slightly soft. Replace
the source with the original or vector art when there is one, and rerun.
