"""Structural architecture invariants for Vidovo (360-agent).

Prevents regressions of orphaned skill bundles in skill_installer, numeric
drift across duplicated viewpoint utility tables, missing EDIT_GOALS modifiers,
and MCP profile tool drift.
"""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from agent360 import mcp_server, skill_installer
from agent360.highlight import taxonomy, viewpoints
from agent360.spatial import cinematography

SRC_ROOT = Path(skill_installer.__file__).resolve().parent
SIBLING_IMPORTS = {"askovo", "growovo", "verovo", "buyer_ledger", "verovo_healthcheck", "folovo", "resovo", "adovo"}
FORBIDDEN_MARKERS = ("/Users/roytong", "/Users/tongxiarui", "05-工具中心", "03-个人与求职", "03-个人思考")


class VidovoArchitectureInvariantsTest(unittest.TestCase):
    def test_all_modern_skill_resource_bundles_are_registered_and_fail_closed(self):
        resources_dir = SRC_ROOT / "resources"
        disk_skills = {
            p.name for p in resources_dir.iterdir()
            if p.is_dir() and (p / "SKILL.md").is_file()
        }
        modern_on_disk = disk_skills - {"360-editing"}
        self.assertEqual(modern_on_disk, set(skill_installer.MODERN_SKILL_RESOURCES))
        for name in modern_on_disk:
            text = skill_installer.skill_text(name)
            self.assertTrue(text.strip(), f"Empty SKILL.md for {name}")
        with self.assertRaises(KeyError):
            skill_installer.skill_text("nonexistent-skill-bundle")

    def test_viewpoint_weights_and_goal_modifiers_single_source_of_truth(self):
        self.assertIs(viewpoints.VIEWPOINT_UTILITY_WEIGHTS, cinematography.VIEWPOINT_UTILITY_WEIGHTS)
        self.assertIs(viewpoints.GOAL_UTILITY_MODIFIERS, cinematography.VIEWPOINT_GOAL_MODIFIERS)
        missing_goals = set(taxonomy.EDIT_GOALS) - set(cinematography.VIEWPOINT_GOAL_MODIFIERS)
        self.assertEqual(set(), missing_goals, f"EDIT_GOALS missing from VIEWPOINT_GOAL_MODIFIERS: {missing_goals}")

    def test_mcp_profile_subsets_match_registered_tools(self):
        from agent360 import mcp_agent_native

        all_tools = set(mcp_server.get_all_mcp_tools())
        self.assertLessEqual(len(mcp_server.TASK_PROFILE_TOOLS), 12)
        self.assertTrue(set(mcp_server.TASK_PROFILE_TOOLS) <= all_tools)
        self.assertTrue(set(mcp_agent_native.AGENT_PROFILE_TOOLS) <= all_tools)

    def test_zero_private_paths_and_cross_product_imports(self):
        for path in sorted(SRC_ROOT.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for marker in FORBIDDEN_MARKERS:
                self.assertNotIn(marker, text, f"Personal path leak {marker!r} in {path}")
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], SIBLING_IMPORTS)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    self.assertNotIn(node.module.split(".")[0], SIBLING_IMPORTS)


if __name__ == "__main__":
    unittest.main()
