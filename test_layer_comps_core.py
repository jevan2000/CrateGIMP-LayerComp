"""Unit tests for the pure layer-comps model.

Run with the GIMP bundle interpreter so we test the same Python that loads the
plug-in::

    "M:\\GIMP 3\\bin\\python.exe" -m unittest -v test_layer_comps_core
"""

from __future__ import annotations

import json
import unittest

import layer_comps_core as core


class FakeItem:
    """Minimal stand-in for Gimp.Layer / Gimp.GroupLayer."""

    def __init__(self, name, *, visible=True, opacity=1.0, offset=(0, 0), children=None):
        self.name = name
        self.visible = visible
        self.opacity = opacity
        self.offset = offset
        self.children = list(children or [])
        self.calls = []

    def get_name(self):
        return self.name

    def get_children(self):
        return list(self.children)

    def get_visible(self):
        return self.visible

    def get_opacity(self):
        return self.opacity

    def get_offsets(self):
        return True, self.offset[0], self.offset[1]

    def set_visible(self, value):
        self.calls.append(("visible", value))
        self.visible = value

    def set_opacity(self, value):
        self.calls.append(("opacity", value))
        self.opacity = value

    def set_offsets(self, x, y):
        self.calls.append(("offset", (x, y)))
        self.offset = (x, y)


def sample_tree():
    bg = FakeItem("Background", offset=(0, 0))
    logo_a = FakeItem("Logo", visible=False, opacity=0.5, offset=(10, 20))
    logo_b = FakeItem("Logo", visible=True, opacity=0.9, offset=(30, 40))
    group = FakeItem("Hero Group", visible=True, opacity=1.0, children=[logo_a, logo_b])
    return [bg, group]


class WalkTests(unittest.TestCase):
    def test_depth_first_and_duplicate_names(self):
        refs = core.walk_layers(sample_tree())
        self.assertEqual([r.path for r in refs], [
            ["Background"],
            ["Hero Group"],
            ["Hero Group", "Logo"],
            ["Hero Group", "Logo"],
        ])
        self.assertEqual([r.occurrences for r in refs], [[0], [0], [0, 0], [0, 1]])

    def test_plain_layers_are_not_recursed(self):
        refs = core.walk_layers([FakeItem("Only")])
        self.assertEqual(len(refs), 1)


class CaptureTests(unittest.TestCase):
    def test_capture_records_visibility_opacity_offset(self):
        comp = core.capture_comp(sample_tree(), "  Hero  ", created="2026-11-26")
        self.assertEqual(comp["name"], "Hero")
        self.assertEqual(comp["created"], "2026-11-26")
        self.assertEqual(len(comp["layers"]), 4)

        hidden_logo = comp["layers"][2]
        self.assertEqual(hidden_logo["path"], ["Hero Group", "Logo"])
        self.assertEqual(hidden_logo["occ"], [0, 0])
        self.assertFalse(hidden_logo["visible"])
        self.assertEqual(hidden_logo["opacity"], 0.5)
        self.assertEqual(hidden_logo["offset"], [10, 20])

    def test_capture_round_trips_through_json(self):
        comp = core.capture_comp(sample_tree(), "Hero")
        doc = core.new_document()
        core.upsert_comp(doc, comp)
        parsed, error = core.parse_document(core.serialize(doc))
        self.assertIsNone(error)
        self.assertEqual(parsed["comps"][0]["layers"], comp["layers"])

    def test_empty_name_rejected(self):
        with self.assertRaises(ValueError):
            core.capture_comp(sample_tree(), "   ")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.doc = core.new_document()
        self.comp = core.capture_comp(sample_tree(), "Base")
        core.upsert_comp(self.doc, self.comp)

    def test_apply_restores_all_three_properties(self):
        tree = sample_tree()
        tree[0].set_visible(False)
        tree[1].set_opacity(0.25)

        plan = core.plan_apply(self.comp, tree)

        self.assertEqual(plan.unmatched, 0)
        self.assertEqual(plan.matched, 4)
        for op in plan.ops:
            op.item.set_visible(op.visible)
            op.item.set_opacity(max(0.0, op.opacity))
            if op.offset is not None:
                op.item.set_offsets(*op.offset)

        self.assertTrue(tree[0].visible)
        self.assertEqual(tree[1].opacity, 1.0)
        self.assertFalse(tree[1].children[0].visible)
        self.assertEqual(tree[1].children[1].offset, (30, 40))

    def test_missing_layers_are_reported(self):
        tree = sample_tree()
        tree[1].children.pop()

        plan = core.plan_apply(self.comp, tree)

        self.assertEqual(plan.unmatched, 1)
        self.assertEqual(plan.matched, 3)

    def test_positions_can_be_left_alone(self):
        tree = sample_tree()
        plan = core.plan_apply(self.comp, tree, restore_positions=False)
        self.assertTrue(all(op.offset is None for op in plan.ops))

    def test_hide_unrecorded(self):
        tree = sample_tree()
        extra = FakeItem("New Layer")
        tree.insert(0, extra)
        self.comp = core.capture_comp([tree[1], tree[2]], "Old")

        plan = core.plan_apply(self.comp, tree, hide_unrecorded=True)

        self.assertEqual(plan.hidden_unrecorded, 1)
        hide_ops = [op for op in plan.ops if op.opacity < 0]
        self.assertEqual(len(hide_ops), 1)
        self.assertIs(hide_ops[0].item, extra)
        self.assertFalse(hide_ops[0].visible)


class DocumentTests(unittest.TestCase):
    def test_parse_accepts_pygobject_byte_list(self):
        raw = list(core.serialize(core.new_document()))
        parsed, error = core.parse_document(raw)
        self.assertIsNone(error)
        self.assertEqual(parsed["comps"], [])

    def test_parse_bad_json_returns_error_and_empty_document(self):
        parsed, error = core.parse_document(b"{not json")
        self.assertIsNotNone(error)
        self.assertEqual(parsed["comps"], [])

    def test_parse_drops_malformed_comps(self):
        parsed, error = core.parse_document(json.dumps({
            "version": 1,
            "comps": [{"name": "ok", "layers": []}, {"layers": []}, "junk"],
        }))
        self.assertIsNone(error)
        self.assertEqual(core.comp_names(parsed), ["ok"])

    def test_duplicate_names_are_case_insensitive(self):
        doc = core.new_document()
        self.assertTrue(core.upsert_comp(doc, {"name": "Hero", "layers": []})[0])
        self.assertIsNotNone(core.name_conflict(doc, "hero"))
        changed, error = core.upsert_comp(doc, {"name": "HERO", "layers": []})
        self.assertTrue(changed)
        self.assertEqual(len(doc["comps"]), 2)

    def test_upsert_without_overwrite_refuses(self):
        doc = core.new_document()
        core.upsert_comp(doc, {"name": "Hero", "layers": []})
        changed, error = core.upsert_comp(
            doc, {"name": "Hero", "layers": []}, overwrite=False
        )
        self.assertFalse(changed)
        self.assertIn("already exists", error)

    def test_rename_conflict(self):
        doc = core.new_document()
        core.upsert_comp(doc, {"name": "A", "layers": []})
        core.upsert_comp(doc, {"name": "B", "layers": []})
        changed, error = core.rename_comp(doc, "A", "b")
        self.assertFalse(changed)
        self.assertIn("already exists", error)
        self.assertTrue(core.rename_comp(doc, "A", "C")[0])

    def test_remove_and_move(self):
        doc = core.new_document()
        for name in ("A", "B", "C"):
            core.upsert_comp(doc, {"name": name, "layers": []})
        self.assertTrue(core.move_comp(doc, "C", -1))
        self.assertEqual(core.comp_names(doc), ["A", "C", "B"])
        self.assertTrue(core.remove_comp(doc, "C"))
        self.assertEqual(core.comp_names(doc), ["A", "B"])

    def test_next_comp_wraps_and_tracks_active(self):
        doc = core.new_document()
        for name in ("A", "B", "C"):
            core.upsert_comp(doc, {"name": name, "layers": []})

        self.assertEqual(core.next_comp_name(doc, 1), "A")
        self.assertEqual(core.next_comp_name(doc, -1), "C")

        core.set_active(doc, "B")
        self.assertEqual(core.next_comp_name(doc, 1), "C")
        self.assertEqual(core.next_comp_name(doc, -1), "A")

        core.set_active(doc, "C")
        self.assertEqual(core.next_comp_name(doc, 1), "A")
        self.assertEqual(core.next_comp_name(doc, -1), "B")

    def test_next_comp_with_no_comps(self):
        self.assertIsNone(core.next_comp_name(core.new_document(), 1))

    def test_set_active_rejects_unknown(self):
        doc = core.new_document()
        self.assertFalse(core.set_active(doc, "missing"))
        self.assertNotIn("active", doc)

    def test_active_follows_rename_and_delete(self):
        doc = core.new_document()
        for name in ("A", "B"):
            core.upsert_comp(doc, {"name": name, "layers": []})
        core.set_active(doc, "A")

        self.assertTrue(core.rename_comp(doc, "A", "C")[0])
        self.assertEqual(doc["active"], "C")

        self.assertTrue(core.remove_comp(doc, "C"))
        self.assertNotIn("active", doc)


if __name__ == "__main__":
    unittest.main()
