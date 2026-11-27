"""Live end-to-end check of Layer Comps inside GIMP (batch mode).

Run with::

    & "M:\\GIMP 3\\bin\\gimp-console-3.2.exe" -i --batch-interpreter python-fu-eval `
        -b "exec(open(r'M:\\creative-workspace\\crategimp-layercomp\\live_check.py', encoding='utf-8').read())"

It builds a throwaway image (a group with two same-named layers), creates a
comp, disturbs every recorded property, applies the comp, and asserts the
image came back.  Results are printed and also written to
``live_check_result.txt`` beside this file, because GIMP's batch console
buffers stdout until exit.
"""

import json
import os
import time
import traceback

import gi

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp  # noqa: E402

gi.require_version("Gio", "2.0")
from gi.repository import Gio  # noqa: E402

RESULT_FILE = r"M:\creative-workspace\crategimp-layercomp\live_check_result.txt"
EXPORT_FILE = r"M:\creative-workspace\crategimp-layercomp\exported-comps.json"
XCF_FILE = r"M:\creative-workspace\crategimp-layercomp\live-check.xcf"

LOG = []
FAILURES = []

PROC_NAMES = [
    "python-fu-layer-comps",
    "python-fu-layer-comps-window",
    "python-fu-layer-comps-create",
    "python-fu-layer-comps-apply",
    "python-fu-layer-comps-delete",
    "python-fu-layer-comps-list",
    "python-fu-layer-comps-export",
    "python-fu-layer-comps-next",
    "python-fu-layer-comps-prev",
]


def emit(line):
    print(line, flush=True)
    LOG.append(line)


def check(label, condition, detail=""):
    if condition:
        emit(f"PASS  {label}")
    else:
        FAILURES.append(label)
        emit(f"FAIL  {label}  {detail}")


def call(proc_name, **props):
    procedure = Gimp.get_pdb().lookup_procedure(proc_name)
    if procedure is None:
        raise RuntimeError(f"procedure not found: {proc_name}")
    config = procedure.create_config()
    for key, value in props.items():
        config.set_property(key, value)
    return procedure.run(config)


def save_xcf(image, path):
    pdb = Gimp.get_pdb()
    for proc_name in ("file-xcf-save", "gimp-xcf-save"):
        procedure = pdb.lookup_procedure(proc_name)
        if procedure is None:
            continue
        config = procedure.create_config()
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
        config.set_property("image", image)
        config.set_property("file", Gio.File.new_for_path(path))
        result = procedure.run(config)
        if result.index(0) == Gimp.PDBStatusType.SUCCESS:
            return proc_name
        detail = result.index(1) if result.length() > 1 else ""
        raise RuntimeError(f"{proc_name} failed: {detail}")
    raise RuntimeError("no XCF save procedure found")


def load_xcf(path):
    pdb = Gimp.get_pdb()
    procedure = pdb.lookup_procedure("gimp-xcf-load") or pdb.lookup_procedure(
        "file-xcf-load"
    )
    if procedure is None:
        raise RuntimeError("no XCF load procedure found")
    config = procedure.create_config()
    config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
    config.set_property("file", Gio.File.new_for_path(path))
    result = procedure.run(config)
    if result.index(0) != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError(result.index(1) if result.length() > 1 else "load failed")
    return result.index(1)


def build_image():
    image = Gimp.Image.new(320, 200, Gimp.ImageBaseType.RGB)

    background = Gimp.Layer.new(
        image, "Background", 320, 200, Gimp.ImageType.RGB_IMAGE, 100.0,
        Gimp.LayerMode.NORMAL,
    )
    image.insert_layer(background, None, 0)

    group = Gimp.GroupLayer.new(image, "Header")
    image.insert_layer(group, None, 0)

    logo_a = Gimp.Layer.new(
        image, "Logo", 100, 100, Gimp.ImageType.RGBA_IMAGE, 0.6,
        Gimp.LayerMode.NORMAL,
    )
    logo_b = Gimp.Layer.new(
        image, "Logo", 100, 100, Gimp.ImageType.RGBA_IMAGE, 0.9,
        Gimp.LayerMode.NORMAL,
    )
    image.insert_layer(logo_a, group, 0)
    image.insert_layer(logo_b, group, 0)

    logo_a.set_offsets(10, 20)
    logo_b.set_offsets(50, 60)
    logo_a.set_visible(False)

    return image, background, group, logo_a, logo_b


def main():
    pdb = Gimp.get_pdb()
    registered = [(name, pdb.lookup_procedure(name) is not None) for name in PROC_NAMES]
    check("all nine procedures registered", all(ok for _, ok in registered), registered)

    image, background, group, logo_a, logo_b = build_image()
    check("image has 2 top-level layers", len(image.get_layers()) == 2)
    check("group has 2 children", len(group.get_children()) == 2)

    # -- create ----------------------------------------------------------
    result = call("python-fu-layer-comps-create", image=image, name="Hero", overwrite=True)
    check("create returns SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))
    check("parasite attached", image.get_parasite("gimp-layer-comps") is not None)

    time.sleep(0.5)
    result = call("python-fu-layer-comps-list", image=image)
    check("list reports Hero", result.index(1) == '["Hero"]', result.index(1))

    export_path = EXPORT_FILE
    if os.path.exists(export_path):
        os.remove(export_path)
    result = call(
        "python-fu-layer-comps-export", image=image,
        file=Gio.File.new_for_path(export_path),
    )
    check("export SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))
    exported = ""
    if os.path.exists(export_path):
        with open(export_path, encoding="utf-8") as handle:
            exported = handle.read()
    check("export file contains Hero", '"Hero"' in exported, exported[:80])

    # -- disturb ---------------------------------------------------------
    logo_a.set_visible(True)
    logo_a.set_opacity(1.0)
    logo_a.set_offsets(111, 222)
    logo_b.set_opacity(0.25)
    logo_b.set_offsets(7, 7)
    background.set_opacity(0.5)
    group.set_visible(False)
    check("disturbed state differs",
          logo_a.get_visible() and not group.get_visible())

    result = call("python-fu-layer-comps-create", image=image, name="Alt", overwrite=True)
    check("created Alt from disturbed state",
          result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))

    # -- apply -----------------------------------------------------------
    result = call(
        "python-fu-layer-comps-apply",
        image=image,
        name="Hero",
        **{"restore-positions": True, "hide-unrecorded": False},
    )
    check("apply returns SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))
    check("logo_a visibility restored", logo_a.get_visible() is False)
    check("logo_a opacity restored", abs(logo_a.get_opacity() - 0.6) < 0.001, logo_a.get_opacity())
    check("logo_a position restored", tuple(logo_a.get_offsets()[1:]) == (10, 20), logo_a.get_offsets())
    check("logo_b opacity restored", abs(logo_b.get_opacity() - 0.9) < 0.001, logo_b.get_opacity())
    check("logo_b position restored", tuple(logo_b.get_offsets()[1:]) == (50, 60), logo_b.get_offsets())
    check("group visibility restored", group.get_visible() is True)
    check("background opacity restored", abs(background.get_opacity() - 1.0) < 0.001)

    # -- quick flip (Next / Previous) ------------------------------------
    result = call("python-fu-layer-comps-next", image=image)
    check("next SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))
    check("next applied Alt visibility", logo_a.get_visible() is True)
    check("next applied Alt group", group.get_visible() is False)
    check("next applied Alt background", abs(background.get_opacity() - 0.5) < 0.001)

    result = call("python-fu-layer-comps-prev", image=image)
    check("prev SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS, result.index(0))
    check("prev restored Hero", logo_a.get_visible() is False)
    check("prev restored Hero group", group.get_visible() is True)

    parasite = image.get_parasite("gimp-layer-comps")
    active = json.loads(bytes(parasite.get_data()).decode("utf-8")).get("active")
    check("active comp tracked", active == "Hero", active)

    # -- hide-unrecorded -------------------------------------------------
    extra = Gimp.Layer.new(
        image, "Added Later", 50, 50, Gimp.ImageType.RGBA_IMAGE, 100.0,
        Gimp.LayerMode.NORMAL,
    )
    image.insert_layer(extra, None, 0)

    result = call(
        "python-fu-layer-comps-apply",
        image=image,
        name="Hero",
        **{"restore-positions": True, "hide-unrecorded": True},
    )
    check("hide-unrecorded apply SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS)
    check("unrecorded layer hidden", extra.get_visible() is False)

    # -- XCF persistence ------------------------------------------------
    try:
        if os.path.exists(XCF_FILE):
            os.remove(XCF_FILE)
        saver = save_xcf(image, XCF_FILE)
        check(f"saved XCF via {saver}", os.path.exists(XCF_FILE))
        reloaded = load_xcf(XCF_FILE)
        check("reloaded image carries the comps parasite",
              reloaded.get_parasite("gimp-layer-comps") is not None)
        result = call("python-fu-layer-comps-list", image=reloaded)
        check("reloaded image lists both comps",
              result.index(1) == '["Hero", "Alt"]', result.index(1))
        reloaded.delete()
    except Exception as exc:
        check("XCF round-trip", False, str(exc))

    # -- overwrite guard -------------------------------------------------
    result = call("python-fu-layer-comps-create", image=image, name="Hero", overwrite=False)
    check("duplicate refused without overwrite", result.index(0) != Gimp.PDBStatusType.SUCCESS)

    # -- error on missing comp ------------------------------------------
    result = call("python-fu-layer-comps-apply", image=image, name="Nope",
                  **{"restore-positions": True, "hide-unrecorded": False})
    check("missing comp reports error", result.index(0) != Gimp.PDBStatusType.SUCCESS)

    # -- delete ----------------------------------------------------------
    result = call("python-fu-layer-comps-delete", image=image, name="Hero")
    check("delete SUCCESS", result.index(0) == Gimp.PDBStatusType.SUCCESS)
    result = call("python-fu-layer-comps-list", image=image)
    check("list keeps Alt after deleting Hero", result.index(1) == '["Alt"]', result.index(1))

    result = call("python-fu-layer-comps-delete", image=image, name="Alt")
    result = call("python-fu-layer-comps-list", image=image)
    check("list empty after deleting both", result.index(1) == "[]", result.index(1))


def run():
    try:
        main()
    except Exception:
        FAILURES.append("exception")
        emit("ERROR:\n" + traceback.format_exc())

    emit("RESULT: " + ("ALL PASS" if not FAILURES else f"{len(FAILURES)} FAILURES: {FAILURES}"))
    with open(RESULT_FILE, "w", encoding="utf-8") as handle:
        handle.write("\n".join(LOG) + "\n")


run()
