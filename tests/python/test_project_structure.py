"""Verify the checkout, public asset contract and package boundaries offline."""
import ast
from html.parser import HTMLParser
from pathlib import Path
import unittest

from edgedesk.paths import EXAMPLES, FRONTEND, ROOT, TEMPLATES
from edgedesk.web.assets import ASSETS, asset_path


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and "src" in attrs:
            self.urls.append(attrs["src"])
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.urls.append(attrs["href"])


class ProjectStructureTests(unittest.TestCase):
    def test_templates_match_the_public_allowlist(self):
        page = PageAssets()
        page.feed((TEMPLATES / "index.html").read_text(encoding="utf8"))
        self.assertCountEqual(page.urls, ["/" + asset for asset in ASSETS])
        self.assertEqual(len(ASSETS), len(set(ASSETS)))
        for name in ASSETS:
            path = asset_path(name)
            self.assertEqual(path.parent, FRONTEND / path.suffix[1:])
            self.assertTrue(path.is_file(), name)
        for name in ("../local/config.json", "js/app.js", "index.html", "paper_api.py"):
            with self.assertRaises(ValueError):
                asset_path(name)

    def test_assets_embedded_in_sample(self):
        preview = (ROOT / "Sample.html").read_text(encoding="utf8")
        page = PageAssets()
        page.feed(preview)
        self.assertFalse(page.urls)
        for name in ASSETS:
            self.assertTrue(asset_path(name).read_text(encoding="utf8") in preview, name)

    def test_project_root_and_example_templates(self):
        self.assertEqual(ROOT, Path(__file__).resolve().parents[2])
        for name in ("chain", "replay", "journal", "statement"):
            self.assertTrue((EXAMPLES / (name + ".example.csv")).is_file())
        for name in ("paper_api.py", "terminal.py", "daily_worker.py", "alembic.ini", "migrations/env.py"):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_runtime_does_not_import_legacy_flat_modules(self):
        package = ROOT / "edgedesk"
        sources = list(package.glob("*/*.py"))
        local = {p.stem for p in sources if p.stem != "__init__"}
        for path in sources:
            tree = ast.parse(path.read_text(encoding="utf8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertNotIn(name.split(".")[0], local | {"tests"},
                                     f"{path.name}:{node.lineno} imports {name}")


if __name__ == "__main__":
    unittest.main()
