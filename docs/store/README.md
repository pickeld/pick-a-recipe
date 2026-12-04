# Android store readiness (P3-6)

Drafts for publishing the Android app (`com.pickel.pickarecipe`) on Google
Play, and for Android developer verification if it ships outside Play. Android
only: these files do not cover any other platform.

| File | What it is |
|---|---|
| [privacy-policy.md](privacy-policy.md) | Public privacy policy, ready to host as a page |
| [data-safety.md](data-safety.md) | Play Data safety form, answer by answer |
| [account-deletion.md](account-deletion.md) | Play's account deletion rule, how deletion works, and the public page every server serves at `/account-deletion` |
| [play-listing.md](play-listing.md) | Store listing copy in English and Hebrew, graphics specs |
| [content-rating.md](content-rating.md) | IARC questionnaire, target audience and other App content answers |
| [android-verification.md](android-verification.md) | Developer verification checklist and sideload instructions |
| [foreground-service.md](foreground-service.md) | Foreground service declarations: Special use (kitchen timers) and Data sync (shared video upload), with their demo videos |

Every step only the owner can do (accounts, payments, ID documents, the
keystore) starts with **Owner:**, so `grep -h '\*\*Owner:\*\*' docs/store/*.md`
gives the checklist.

Google policy facts were checked on 2026-12-03 against the official page linked
next to each one. Google changes these pages often: check again before you
submit.

Not here yet: `docs/mobile-release.md` (release steps), which comes later.
