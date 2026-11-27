"""Render the real Layer Comps panel to a PNG for the README.

Runs outside GIMP with a fake image/document, so it needs a desktop session but
not a running GIMP.  This is a docs tool, not part of the plug-in runtime.

    & "M:\\GIMP 3\\bin\\python.exe" tools\\make_screenshot.py
"""

import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, GimpUi, Gtk  # noqa: E402

import layer_comps_core as core  # noqa: E402

OUT = os.path.join(ROOT, "screenshots", "layer-comps-panel.png")


class FakeLayer:
    def __init__(self, name, visible=True, opacity=1.0, offset=(0, 0), children=None):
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


class FakeParasite:
    def __init__(self, data):
        self.data = data

    def get_data(self):
        return list(self.data)


class FakeImage:
    def __init__(self, document):
        self.parasite = FakeParasite(core.serialize(document))

    def get_parasite(self, name):
        return self.parasite if name == core.PARASITE_NAME else None


def sample_document():
    layers = [
        FakeLayer("Background"),
        FakeLayer("Midground Grain"),
        FakeLayer("Hero Product"),
        FakeLayer("Tagline Text"),
        FakeLayer("Logo / Primary", visible=False),
        FakeLayer("Logo / Mono", visible=True),
        FakeLayer("Color Grade"),
        FakeLayer("Vignette"),
        FakeLayer("Reference Board", visible=False),
        FakeLayer("Guides", visible=False),
    ]
    header = FakeLayer(
        "Header",
        children=[
            FakeLayer("Navigation"),
            FakeLayer("CTA Button"),
            FakeLayer("Search"),
        ],
    )
    tree = [header] + layers

    document = core.new_document()
    for name in ("Hero — Client", "Logo Only", "Monochrome Alt", "Print Safe"):
        comp = core.capture_comp(tree, name, created="2026-11-26", updated="2026-11-26")
        core.upsert_comp(document, comp)
    return document


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    os.environ["LAYER_COMPS_PREFS"] = os.path.join(
        tempfile.gettempdir(), "layer-comps-screenshot-prefs.json"
    )

    spec = importlib.util.spec_from_file_location(
        "layer_comps_plugin", os.path.join(ROOT, "layer-comps.py")
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)

    GimpUi.init("layer-comps.py")
    panel = plugin.LayerCompsPanel(FakeImage(sample_document()))
    panel.set_default_size(400, 560)
    panel.resize(400, 560)
    panel.show_all()
    panel.present()

    GLib.timeout_add(300, lambda: (panel.resize(380, 740), False)[1])

    def capture():
        window = panel.get_window()
        width, height = panel.get_size()
        pixbuf = Gdk.pixbuf_get_from_window(window, 0, 0, width, height)
        if pixbuf is None:
            print("capture failed", file=sys.stderr)
        else:
            pixbuf.savev(OUT, "png", [], [])
            print("wrote", OUT, pixbuf.get_width(), "x", pixbuf.get_height())
        Gtk.main_quit()
        return False

    GLib.timeout_add(2500, capture)
    Gtk.main()


if __name__ == "__main__":
    main()
