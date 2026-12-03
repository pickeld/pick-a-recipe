"""scripts/store_metadata.py: Play listing files stay in sync with docs/store."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import store_metadata as sm  # noqa: E402

LOCALE = """
**App name** (5): Hello

**Short description** (9):

> Short one

**Full description**:

> The first
> paragraph, wrapped short on purpose.
>
> What you can do\\
> • A bullet that is
> wrapped
> • Second bullet
>
> Signing in\\
> Use your account.
"""

SAMPLE = (
    "# Listing\n\n## English (en-US)\n" + LOCALE
    + "\n## Hebrew (iw-IL)\n" + LOCALE
    + "\n## Category, tags, contact\n\n**App name** (3): not a locale\n"
)


class ParseTests(unittest.TestCase):
    def test_sample(self):
        listing = sm.parse(SAMPLE)
        self.assertEqual(list(listing), ["en-US", "iw-IL"])
        en = listing["en-US"]
        self.assertEqual(en["title"], "Hello")
        self.assertEqual(en["short_description"], "Short one")
        self.assertEqual(
            en["full_description"],
            "The first paragraph, wrapped short on purpose.\n\n"
            "What you can do\n• A bullet that is wrapped\n• Second bullet\n\n"
            "Signing in\nUse your account.",
        )

    def test_limit_enforced(self):
        with self.assertRaisesRegex(ValueError, "title is 31 characters"):
            sm.parse(SAMPLE.replace("Hello", "x" * 31, 1))

    def test_missing_field(self):
        with self.assertRaisesRegex(ValueError, "no short_description"):
            sm.parse(SAMPLE.replace("**Short description** (9):\n\n> Short one", "**Short description** (9):"))

    def test_missing_locale(self):
        with self.assertRaisesRegex(ValueError, "exactly the locales"):
            sm.parse(SAMPLE.replace("## Hebrew (iw-IL)", "## Notes"))


class RepoTests(unittest.TestCase):
    def test_both_locales_parsed(self):
        with open(sm.SOURCE, encoding="utf-8") as f:
            self.assertEqual(sorted(sm.parse(f.read())), ["en-US", "iw-IL"])

    def test_committed_files_are_current(self):
        self.assertEqual(sm.main(["--check"]), 0, "run python scripts/store_metadata.py and commit")


if __name__ == "__main__":
    unittest.main()
