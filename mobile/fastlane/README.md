# Play store metadata

`metadata/android/<locale>/` holds the Google Play listing in the fastlane
layout (en-US, iw-IL). The files are generated: edit
`docs/store/play-listing.md`, then run `python scripts/store_metadata.py` from
the repository root and commit both. The Server tests job fails when they
differ (`tests/test_store_metadata.py`).

Screenshots (`metadata/android/<locale>/images/phoneScreenshots/`) come later,
generated from the Maestro flows in `mobile/maestro/`.
