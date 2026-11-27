"""Tests for the thin GIMP glue in layer-comps.py.

The GUI itself needs a live GIMP display, but the document round-trip and the
capture/apply plumbing can be exercised outside GIMP with real Gimp.Parasite
objects and fake layers.

    "M:\\GIMP 3\\bin\\python.exe" -m unittest -v test_plugin_glue
"""

from __future__ import annotations

import importlib.util
import os
import unittest

import layer_comps_core as core

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "layer_comps_plugin", os.path.join(_HERE, "layer-comps.py")
)
plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plugin)


class FakeItem:
    def __init__(self, name, *, visible=True, opacity=1.0, offset=(0, 0), children=None):
        self.name = name
        self.visible = visible
        self.opacity = opacity
        self.offset = offset
        self.children = list(children or [])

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
        self.visible = value

    def set_opacity(self, value):
        self.opacity = value

    def set_offsets(self, x, y):
        self.offset = (x, y)


class FakeParasite:
    def __init__(self, name, data):
        self._name = name
        self._data = data

    def get_name(self):
        return self._name

    def get_data(self):
        # PyGObject returns a list of byte values; mimic that on purpose.
        return list(self._data)


class FakeImage:
    def __init__(self, layers):
        self.layers = layers
        self.parasites = {}

    def get_layers(self):
        return self.layers

    def get_parasite(self, name):
        return self.parasites.get(name)

    def attach_parasite(self, parasite):
        self.parasites[parasite.get_name()] = FakeParasite(
            parasite.get_name(), bytes(parasite.get_data())
        )
        return True


def make_image():
    logo_a = FakeItem("Logo", visible=False, opacity=0.4, offset=(5, 6))
    logo_b = FakeItem("Logo", visible=True, opacity=1.0, offset=(7, 8))
    group = FakeItem("Header", children=[logo_a, logo_b])
    return FakeImage([FakeItem("Background"), group])


class GlueTests(unittest.TestCase):
    def test_missing_parasite_gives_empty_document(self):
        document, error = plugin.read_document(make_image())
        self.assertIsNone(error)
        self.assertEqual(document["comps"], [])

    def test_write_then_read_round_trip(self):
        image = make_image()
        document = core.new_document()
        comp = plugin.capture_current(image, "Hero")
        core.upsert_comp(document, comp)

        plugin.write_document(image, document)
        loaded, error = plugin.read_document(image)

        self.assertIsNone(error)
        self.assertEqual(core.comp_names(loaded), ["Hero"])
        self.assertEqual(loaded["comps"][0]["layers"], comp["layers"])

    def test_capture_records_timestamps(self):
        comp = plugin.capture_current(make_image(), "Hero")
        self.assertTrue(comp["created"])
        self.assertTrue(comp["updated"])

    def test_capture_preserves_created_on_update(self):
        image = make_image()
        first = plugin.capture_current(image, "Hero")
        second = plugin.capture_current(image, "Hero", previous={"created": "2020-01-01"})
        self.assertEqual(second["created"], "2020-01-01")
        self.assertNotEqual(first["created"], "2020-01-01")

    def test_apply_plan_from_captured_document(self):
        image = make_image()
        comp = plugin.capture_current(image, "Hero")

        # Disturb the image.
        image.layers[1].visible = False
        image.layers[1].children[1].set_offsets(100, 100)

        plan = core.plan_apply(comp, image.get_layers())
        for op in plan.ops:
            op.item.set_visible(op.visible)
            if op.opacity >= 0:
                op.item.set_opacity(op.opacity)
            if op.offset is not None:
                op.item.set_offsets(*op.offset)

        self.assertTrue(image.layers[1].visible)
        self.assertEqual(image.layers[1].children[1].offset, (7, 8))
        self.assertFalse(image.layers[1].children[0].visible)

    def test_prefs_round_trip(self):
        import tempfile

        path = os.path.join(tempfile.mkdtemp(), "prefs.json")
        os.environ["LAYER_COMPS_PREFS"] = path
        try:
            plugin.save_prefs(
                {
                    "x": 10,
                    "y": 20,
                    "width": 400,
                    "height": 500,
                    "keep_above": True,
                    "restore_positions": False,
                    "hide_unrecorded": True,
                }
            )
            prefs = plugin.load_prefs()
            self.assertEqual(prefs["x"], 10)
            self.assertEqual(prefs["width"], 400)
            self.assertTrue(prefs["keep_above"])
            self.assertFalse(prefs["restore_positions"])
            self.assertTrue(prefs["hide_unrecorded"])
        finally:
            os.environ.pop("LAYER_COMPS_PREFS", None)

    def test_prefs_defaults_when_missing(self):
        os.environ["LAYER_COMPS_PREFS"] = os.path.join(
            os.path.dirname(__file__), "does-not-exist.json"
        )
        try:
            prefs = plugin.load_prefs()
            self.assertEqual(prefs["width"], 340)
            self.assertTrue(prefs["restore_positions"])
            self.assertFalse(prefs["keep_above"])
        finally:
            os.environ.pop("LAYER_COMPS_PREFS", None)


if __name__ == "__main__":
    unittest.main()
