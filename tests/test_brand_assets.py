"""One logo everywhere: the web, Android and iOS icons come from assets/brand/generate.py."""

import hashlib
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def digest(*parts):
    with open(os.path.join(ROOT, *parts), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class BrandAssetsTest(unittest.TestCase):
    def test_react_pwa_icons_are_the_flask_ones(self):
        flask_icons = os.path.join(ROOT, "ui", "static", "icons")
        names = sorted(n for n in os.listdir(flask_icons) if n.endswith(".png"))
        self.assertTrue(names)
        react_icons = os.path.join(ROOT, "ui", "frontend", "public", "icons")
        self.assertEqual(names, sorted(n for n in os.listdir(react_icons) if n.endswith(".png")))
        for name in names:
            self.assertEqual(digest("ui", "static", "icons", name), digest("ui", "frontend", "public", "icons", name), name)

    def test_web_has_tab_and_home_screen_icons_and_no_starter_favicon(self):
        public = os.path.join(ROOT, "ui", "frontend", "public")
        for name in ("favicon.ico", "favicon-96x96.png", "apple-touch-icon.png"):
            self.assertTrue(os.path.exists(os.path.join(public, name)), name)
        self.assertFalse(os.path.exists(os.path.join(public, "favicon.svg")), "the Vite starter favicon")
        with open(os.path.join(ROOT, "ui", "frontend", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for href in ("/favicon.ico", "/favicon-96x96.png", "/apple-touch-icon.png"):
            self.assertIn(f'href="{href}"', html)

    def test_ios_app_icon_is_the_master(self):
        iconset = ("mobile", "ios", "PickARecipe", "Resources", "Assets.xcassets", "AppIcon.appiconset")
        self.assertEqual(digest("assets", "brand", "icon-1024.png"), digest(*iconset, "icon-1024.png"))
        with open(os.path.join(ROOT, *iconset, "Contents.json"), encoding="utf-8") as fh:
            images = json.load(fh)["images"]
        self.assertEqual([i["filename"] for i in images], ["icon-1024.png"])
        with open(os.path.join(ROOT, "mobile", "ios", "project.yml"), encoding="utf-8") as fh:
            self.assertIn("ASSETCATALOG_COMPILER_APPICON_NAME: AppIcon", fh.read())


if __name__ == "__main__":
    unittest.main()
