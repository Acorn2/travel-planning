import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/travel-planning/scripts"
sys.path.insert(0, str(SCRIPTS))
import prepare_visuals
import research_workspace as ws


class PlanningProfileTest(unittest.TestCase):
    def test_profile_assignments_and_retry(self):
        parser = ws.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            for profile in ("fast", "standard", "deep"):
                args = parser.parse_args(["init", "--root", tmp, "--trip-id", profile, "--destination", "宜昌",
                                          "--travelers", "2", "--date-range", "2026-10-15", "--profile", profile])
                root = Path(ws.init_workspace(args)["workspace"])
                manifest = ws.read_json(root / "manifest.json")
                self.assertEqual(ws.read_json(root / "brief.json")["planning_profile"], profile)
                self.assertEqual(manifest["xhs_sample_profile"], "deep" if profile == "deep" else "standard")
                self.assertEqual(manifest["xhs_research_mode"], "required" if profile == "deep" else "optional")
                assign = argparse.Namespace(workspace=str(root))
                with self.assertRaises(ws.WorkspaceError):
                    ws.assign_default(assign)
                route = root / "route.json"
                ws.write_json(route, {"id": "route", "cities": ["宜昌"]})
                ws.select_route(argparse.Namespace(workspace=str(root), route_file=str(route)))
                tasks = ws.assign_default(assign)["assignments"]
                self.assertEqual(tasks, ws.assign_default(assign)["assignments"])
                fields = [name for t in tasks for name in t["owned_fields"]]
                self.assertEqual(len(fields), len(set(fields)))
                self.assertTrue(all((root / t["result_template"]).is_file() for t in tasks))

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "requires Pillow")
    def test_prepared_cover_preserves_original_and_survives_retries(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.png"
            Image.new("RGB", (1800, 1200), "white").save(source)
            original = source.read_bytes()
            path = root / "manifest.json"
            path.write_text(json.dumps({"cover": {"path": source.name, "alt": "宜昌江面", "credit": "绘制"}}))
            report = prepare_visuals.prepare(path, {"days": []})
            cover = json.loads(path.read_text())["cover"]
            with Image.open(root / cover["path"]) as image:
                self.assertLessEqual(max(image.size), 1000)
                self.assertEqual(cover["aspect_ratio"], image.width / image.height)
            self.assertLessEqual(report["largest"], 250_000)
            self.assertEqual((root / cover["original_path"]).read_bytes(), original)
            self.assertEqual(report, prepare_visuals.prepare(path, {"days": []}))
            self.assertEqual(source.read_bytes(), original)

    def test_visual_bindings_and_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "manifest.json"
            for payload in ({"experiences": {"missing": {}}}, {"cover": {"path": "../art.jpg"}}):
                path.write_text(json.dumps(payload))
                with self.assertRaises(ValueError):
                    prepare_visuals.prepare(path, {"days": []})
                self.assertEqual(json.loads(path.read_text()), payload)
