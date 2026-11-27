#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Layer Comps for GIMP 3.

Named snapshots of every layer's visibility, opacity and canvas offset, stored
inside the .xcf as an image parasite.  This is the Photoshop "Layer Comps" /
Affinity "States" workflow GIMP otherwise lacks.

The panel is a floating, non-modal window (a true dockable is not exposed to
Python plug-ins in GIMP 3).  It stays open while you work, and every action
re-reads the current layer state, so you can flip comps, keep editing, and
update a comp from whatever the layers look like now.

Menu:  Image > Filters > Layer Comps...

Scripting (PDB):
  python-fu-layer-comps-create  (image, name, overwrite)
  python-fu-layer-comps-apply   (image, name, restore-positions, hide-unrecorded)
  python-fu-layer-comps-delete  (image, name)
  python-fu-layer-comps-list    (image)            -> JSON array of names
  python-fu-layer-comps-export  (image, file)      -> JSON document on disk
"""

import datetime
import json
import os
import sys
import traceback

# Make the sibling pure-Python model importable no matter how GIMP launched us.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gimp, GimpUi, GLib, GObject, Gtk, Pango  # noqa: E402

import layer_comps_core as core  # noqa: E402

PROC_PANEL = "python-fu-layer-comps"
PROC_PANEL_WINDOW = "python-fu-layer-comps-window"
PROC_CREATE = "python-fu-layer-comps-create"
PROC_APPLY = "python-fu-layer-comps-apply"
PROC_DELETE = "python-fu-layer-comps-delete"
PROC_LIST = "python-fu-layer-comps-list"
PROC_EXPORT = "python-fu-layer-comps-export"
PROC_NEXT = "python-fu-layer-comps-next"
PROC_PREV = "python-fu-layer-comps-prev"

PLUGIN_NAME = "Layer Comps"
AUTHOR = "Crate / Jacob"
COPYRIGHT = "2026"
DATE = "2026"

# Panel geometry and toggles live in GIMP's user directory, so the window feels
# like a dock and reopens where it was left.
PREFS_FILE = "layer-comps-prefs.json"


# ---------------------------------------------------------------------------
# GIMP-side helpers (thin wrappers over the pure model)
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_document(image):
    parasite = image.get_parasite(core.PARASITE_NAME)
    if parasite is None:
        return core.new_document(), None
    return core.parse_document(parasite.get_data())


def write_document(image, document) -> None:
    data = core.serialize(document)
    parasite = Gimp.Parasite.new(
        core.PARASITE_NAME, Gimp.PARASITE_PERSISTENT, data
    )
    image.attach_parasite(parasite)


def capture_current(image, name, previous=None):
    return core.capture_comp(
        image.get_layers(),
        name,
        created=_now(),
        updated=_now(),
        previous=previous,
    )


def apply_comp_to_image(
    image, comp, *, restore_positions=True, hide_unrecorded=False
):
    plan = core.plan_apply(
        comp,
        image.get_layers(),
        restore_positions=restore_positions,
        hide_unrecorded=hide_unrecorded,
    )

    grouped = False
    try:
        image.undo_group_start()
        grouped = True
    except Exception:
        grouped = False

    try:
        for op in plan.ops:
            op.item.set_visible(op.visible)
            if op.opacity >= 0.0:
                op.item.set_opacity(op.opacity)
            if op.offset is not None:
                op.item.set_offsets(op.offset[0], op.offset[1])
    finally:
        if grouped:
            image.undo_group_end()

    Gimp.displays_flush()
    return plan


def _suggested_name(document) -> str:
    existing = {name.casefold() for name in core.comp_names(document)}
    index = 1
    while f"comp {index}" in existing:
        index += 1
    return f"Comp {index}"


def _result(procedure, status, message=None):
    error = GLib.Error(message=message) if message else None
    return procedure.new_return_values(status, error)


def _notify(config, message):
    """Show a dialog only for interactive calls; batch callers get the error."""
    try:
        interactive = config.get_property("run-mode") == Gimp.RunMode.INTERACTIVE
    except Exception:
        interactive = False
    if interactive:
        Gimp.message(str(message))


# ---------------------------------------------------------------------------
# Panel preferences (geometry, toggles) - makes the floating window feel docked
# ---------------------------------------------------------------------------

DEFAULT_PREFS = {
    "x": None,
    "y": None,
    "width": 340,
    "height": 460,
    "keep_above": False,
    "restore_positions": True,
    "hide_unrecorded": False,
    "ignore_wm": True,
}


def prefs_path() -> str:
    override = os.environ.get("LAYER_COMPS_PREFS")
    if override:
        return override
    try:
        base = Gimp.directory()
    except Exception:
        base = GLib.get_user_config_dir()
    return os.path.join(base, PREFS_FILE)


def load_prefs() -> dict:
    prefs = dict(DEFAULT_PREFS)
    try:
        with open(prefs_path(), encoding="utf-8") as handle:
            stored = json.load(handle)
    except Exception:
        return prefs
    if isinstance(stored, dict):
        for key in prefs:
            if key in stored:
                prefs[key] = stored[key]
    return prefs


def save_prefs(prefs: dict) -> None:
    data = {key: prefs.get(key, DEFAULT_PREFS[key]) for key in DEFAULT_PREFS}
    try:
        path = prefs_path()
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
    except Exception:
        pass


def _on_screen(x: int, y: int) -> bool:
    """True if (x, y) falls inside a monitor, so a saved position is usable."""
    display = Gdk.Display.get_default()
    if display is None:
        return False
    for index in range(display.get_n_monitors()):
        geometry = display.get_monitor(index).get_geometry()
        if geometry.x <= x < geometry.x + geometry.width and \
                geometry.y <= y < geometry.y + geometry.height:
            return True
    return False


# ---------------------------------------------------------------------------
# Small GTK helpers
# ---------------------------------------------------------------------------


def _prompt_name(parent, title, initial=""):
    dialog = Gtk.Dialog()
    dialog.set_title(title)
    dialog.set_transient_for(parent)
    dialog.set_modal(True)
    dialog.add_button("_Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("_OK", Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)

    entry = Gtk.Entry()
    entry.set_text(initial)
    entry.set_activates_default(True)
    entry.set_width_chars(32)
    dialog.get_content_area().add(entry)
    dialog.show_all()

    response = dialog.run()
    text = entry.get_text().strip()
    dialog.destroy()

    if response != Gtk.ResponseType.OK or not text:
        return None
    return text


def _confirm(parent, primary, secondary=""):
    dialog = Gtk.MessageDialog()
    dialog.set_transient_for(parent)
    dialog.set_modal(True)
    dialog.set_message_type(Gtk.MessageType.QUESTION)
    dialog.set_buttons(Gtk.ButtonsType.OK_CANCEL)
    dialog.set_text(primary)
    if secondary:
        dialog.set_property("secondary-text", secondary)
    dialog.show_all()

    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.OK


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------


class CompRow(Gtk.ListBoxRow):
    def __init__(self, name, layer_count):
        super().__init__()
        self.comp_name = name

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_border_width(6)

        title = Gtk.Label(label=name, xalign=0.0)
        title.set_ellipsize(Pango.EllipsizeMode.END)

        subtitle = Gtk.Label(
            label=f"{layer_count} layer{'s' if layer_count != 1 else ''}",
            xalign=0.0,
        )
        subtitle.set_opacity(0.55)
        subtitle.get_style_context().add_class("dim-label")

        box.pack_start(title, False, False, 0)
        box.pack_start(subtitle, False, False, 0)
        self.add(box)


class LayerCompsPanel(GimpUi.Dialog):
    def __init__(self, image):
        use_header_bar = Gtk.Settings.get_default().get_property(
            "gtk-dialogs-use-header"
        )
        GimpUi.Dialog.__init__(self, use_header_bar=use_header_bar)

        self.image = image
        self.document = core.new_document()
        self.prefs = load_prefs()
        self._geometry = None
        self._build()

        self.connect("configure-event", self._on_configure)
        self.connect("response", self._on_response)
        self.connect("destroy", self._on_destroy)

        self.refresh()

    # -- construction -------------------------------------------------------

    def _build(self):
        self.set_title(PLUGIN_NAME)
        self.set_role(PROC_PANEL)
        self.set_modal(False)
        self.set_default_size(
            int(self.prefs.get("width") or DEFAULT_PREFS["width"]),
            int(self.prefs.get("height") or DEFAULT_PREFS["height"]),
        )
        self.set_keep_above(bool(self.prefs.get("keep_above")))
        # Behaves like a palette: no taskbar entry, stays over its image window.
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        # Tiling window managers (GlazeWM and friends) skip tool windows. Set
        # this before the first map so the WM never tiles the panel at all.
        self.set_type_hint(self._wm_type_hint())
        GimpUi.window_set_transient(self)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)

        content = self.get_content_area()
        content.set_border_width(12)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_vexpand(True)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(False)
        self.listbox.connect("row-activated", self._on_row_activated)
        self.listbox.connect("row-selected", lambda box, row: self._sync_buttons())
        scroller.add(self.listbox)
        content.pack_start(scroller, True, True, 0)

        actions = Gtk.Grid()
        actions.set_column_spacing(6)
        actions.set_row_spacing(6)
        actions.set_margin_top(10)
        content.pack_start(actions, False, False, 0)

        self.button_new = Gtk.Button(label="_New from Current")
        self.button_new.set_use_underline(True)
        self.button_new.set_tooltip_text(
            "Save the current visibility, opacity and positions of every layer as a new comp"
        )
        self.button_new.connect("clicked", self._on_new)

        self.button_refresh = Gtk.Button(label="_Refresh")
        self.button_refresh.set_use_underline(True)
        self.button_refresh.set_tooltip_text(
            "Re-read comps and the active comp from the image "
            "(use after Next/Previous Comp)"
        )
        self.button_refresh.connect("clicked", lambda *_: self.refresh())

        self.button_update = Gtk.Button(label="_Update")
        self.button_update.set_use_underline(True)
        self.button_update.set_tooltip_text("Overwrite the selected comp with the current layer state")
        self.button_update.connect("clicked", self._on_update)

        self.button_rename = Gtk.Button(label="_Rename")
        self.button_rename.set_use_underline(True)
        self.button_rename.connect("clicked", self._on_rename)

        self.button_delete = Gtk.Button(label="_Delete")
        self.button_delete.set_use_underline(True)
        self.button_delete.connect("clicked", self._on_delete)

        self.button_up = Gtk.Button(label="Up")
        self.button_up.connect("clicked", lambda *_: self._move(-1))
        self.button_down = Gtk.Button(label="Down")
        self.button_down.connect("clicked", lambda *_: self._move(1))

        actions.attach(self.button_new, 0, 0, 2, 1)
        actions.attach(self.button_refresh, 2, 0, 1, 1)
        actions.attach(self.button_update, 0, 1, 1, 1)
        actions.attach(self.button_rename, 1, 1, 1, 1)
        actions.attach(self.button_delete, 0, 2, 1, 1)
        actions.attach(self.button_up, 1, 2, 1, 1)
        actions.attach(self.button_down, 2, 2, 1, 1)

        self.button_apply = Gtk.Button(label="Appl_y Selected Comp")
        self.button_apply.set_use_underline(True)
        self.button_apply.get_style_context().add_class("suggested-action")
        self.button_apply.set_margin_top(10)
        self.button_apply.connect("clicked", self._on_apply)
        content.pack_start(self.button_apply, False, False, 0)

        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        options.set_margin_top(10)
        content.pack_start(options, False, False, 0)

        self.check_positions = Gtk.CheckButton(label="Restore layer positions")
        self.check_positions.set_active(bool(self.prefs.get("restore_positions", True)))
        self.check_positions.set_tooltip_text(
            "Also move layers back to the canvas offsets saved in the comp"
        )
        self.check_positions.connect("toggled", lambda *_: self._save_prefs())
        options.pack_start(self.check_positions, False, False, 0)

        self.check_hide = Gtk.CheckButton(
            label="Hide layers this comp does not mention"
        )
        self.check_hide.set_active(bool(self.prefs.get("hide_unrecorded", False)))
        self.check_hide.set_tooltip_text(
            "Useful for client review: layers added after the comp was captured "
            "are hidden when the comp is applied"
        )
        self.check_hide.connect("toggled", lambda *_: self._save_prefs())
        options.pack_start(self.check_hide, False, False, 0)

        self.check_on_top = Gtk.CheckButton(label="Keep on top of GIMP")
        self.check_on_top.set_active(bool(self.prefs.get("keep_above", False)))
        self.check_on_top.set_tooltip_text(
            "Pin the panel above the image window, like a docked palette"
        )
        self.check_on_top.connect("toggled", self._on_on_top_toggled)
        options.pack_start(self.check_on_top, False, False, 0)

        self.check_ignore_wm = Gtk.CheckButton(
            label="Ignore tiling window manager (GlazeWM)"
        )
        self.check_ignore_wm.set_active(bool(self.prefs.get("ignore_wm", True)))
        self.check_ignore_wm.set_tooltip_text(
            "Mark the panel as a tool window so GlazeWM and similar tiling "
            "managers leave it floating instead of resizing it"
        )
        self.check_ignore_wm.connect("toggled", self._on_ignore_wm_toggled)
        options.pack_start(self.check_ignore_wm, False, False, 0)

        self.status = Gtk.Label(xalign=0.0)
        self.status.set_line_wrap(True)
        self.status.set_margin_top(8)
        self.status.get_style_context().add_class("dim-label")
        content.pack_start(self.status, False, False, 0)

        self.show_all()

        saved_x = self.prefs.get("x")
        saved_y = self.prefs.get("y")
        if isinstance(saved_x, int) and isinstance(saved_y, int) \
                and _on_screen(saved_x, saved_y):
            self.move(saved_x, saved_y)

    # -- window behaviour ---------------------------------------------------

    def _wm_type_hint(self):
        if self.prefs.get("ignore_wm", True):
            return Gdk.WindowTypeHint.UTILITY
        return Gdk.WindowTypeHint.DIALOG

    def _on_ignore_wm_toggled(self, button):
        # Hide/show so the window manager re-evaluates the window: GlazeWM only
        # checks manageability when a window is shown, so an already-tiled
        # panel would otherwise stay in its tree.
        self.hide()
        self.set_type_hint(
            Gdk.WindowTypeHint.UTILITY
            if button.get_active()
            else Gdk.WindowTypeHint.DIALOG
        )
        self.show_all()
        self._save_prefs()

    def _on_configure(self, _widget, event):
        self._geometry = (event.x, event.y, event.width, event.height)
        return False

    def _on_on_top_toggled(self, button):
        self.set_keep_above(button.get_active())
        self._save_prefs()

    def _on_response(self, _dialog, _response):
        self._save_prefs()
        Gtk.main_quit()

    def _on_destroy(self, _widget):
        self._save_prefs()
        Gtk.main_quit()

    def _save_prefs(self):
        if not hasattr(self, "check_on_top"):
            return

        geometry = self._geometry
        if geometry is None and self.get_visible():
            width, height = self.get_size()
            x, y = self.get_position()
            geometry = (x, y, width, height)

        data = dict(self.prefs)
        if geometry is not None:
            data["x"], data["y"], data["width"], data["height"] = geometry
        data["keep_above"] = self.check_on_top.get_active()
        data["restore_positions"] = self.check_positions.get_active()
        data["hide_unrecorded"] = self.check_hide.get_active()
        data["ignore_wm"] = self.check_ignore_wm.get_active()
        save_prefs(data)

    # -- state --------------------------------------------------------------

    def _selected_name(self):
        row = self.listbox.get_selected_row()
        return getattr(row, "comp_name", None)

    def _sync_buttons(self):
        has_selection = self._selected_name() is not None
        for button in (
            self.button_update,
            self.button_rename,
            self.button_delete,
            self.button_apply,
            self.button_up,
            self.button_down,
        ):
            button.set_sensitive(has_selection)

    def _set_status(self, text, is_error=False):
        self.status.set_text(text)
        context = self.status.get_style_context()
        if is_error:
            context.add_class("error")
        else:
            context.remove_class("error")

    def refresh(self, select=None):
        self.document, error = read_document(self.image)

        for row in list(self.listbox.get_children()):
            self.listbox.remove(row)

        names = core.comp_names(self.document)
        if not names:
            placeholder = Gtk.ListBoxRow()
            placeholder.set_selectable(False)
            placeholder.set_activatable(False)
            label = Gtk.Label(
                label="No comps yet.\nSet up the layers, then click New from Current.",
                xalign=0.5,
            )
            label.set_line_wrap(True)
            label.set_margin_top(24)
            label.set_margin_bottom(24)
            label.get_style_context().add_class("dim-label")
            placeholder.add(label)
            self.listbox.add(placeholder)
        else:
            for name in names:
                comp = core.find_comp(self.document, name) or {}
                self.listbox.add(CompRow(name, len(comp.get("layers", []))))

            wanted = select or self.document.get("active") or self._selected_name()
            if wanted in names:
                for row in self.listbox.get_children():
                    if getattr(row, "comp_name", None) == wanted:
                        self.listbox.select_row(row)
                        break
            else:
                self.listbox.select_row(self.listbox.get_row_at_index(0))

        self._sync_buttons()

        if error:
            self._set_status(error, is_error=True)
        elif names:
            self._set_status(
                f"{len(names)} comp{'s' if len(names) != 1 else ''} stored in this image."
            )
        else:
            self._set_status("")

    def _commit(self, document, select=None):
        write_document(self.image, document)
        self.refresh(select=select)

    # -- actions ------------------------------------------------------------

    def _on_new(self, _button):
        name = _prompt_name(self, "New Layer Comp", _suggested_name(self.document))
        if name is None:
            return

        clash = core.name_conflict(self.document, name)
        if clash is not None and not _confirm(
            self,
            f"Replace the existing comp '{clash}'?",
            "Its saved visibility, opacity and positions will be overwritten.",
        ):
            return

        self.document, _ = read_document(self.image)
        previous = core.find_comp(self.document, name)
        comp = capture_current(self.image, name, previous)
        changed, error = core.upsert_comp(self.document, comp, overwrite=True)
        if not changed:
            self._set_status(error or "Could not create the comp.", is_error=True)
            return

        self._commit(self.document, select=comp["name"])
        self._set_status(f"Captured '{comp['name']}' with {len(comp['layers'])} layers.")

    def _on_update(self, _button):
        name = self._selected_name()
        if name is None:
            return

        self.document, _ = read_document(self.image)
        previous = core.find_comp(self.document, name)
        if previous is None:
            self.refresh()
            self._set_status(f"'{name}' no longer exists.", is_error=True)
            return

        comp = capture_current(self.image, name, previous)
        core.upsert_comp(self.document, comp, overwrite=True)
        self._commit(self.document, select=name)
        self._set_status(f"Updated '{name}' with {len(comp['layers'])} layers.")

    def _on_rename(self, _button):
        name = self._selected_name()
        if name is None:
            return

        new_name = _prompt_name(self, "Rename Layer Comp", name)
        if new_name is None or new_name == name:
            return

        self.document, _ = read_document(self.image)
        changed, error = core.rename_comp(self.document, name, new_name)
        if not changed:
            self._set_status(error or "Could not rename the comp.", is_error=True)
            return

        self._commit(self.document, select=new_name)
        self._set_status(f"Renamed '{name}' to '{new_name}'.")

    def _on_delete(self, _button):
        name = self._selected_name()
        if name is None:
            return

        if not _confirm(
            self,
            f"Delete the comp '{name}'?",
            "The layers themselves are not touched.",
        ):
            return

        self.document, _ = read_document(self.image)
        core.remove_comp(self.document, name)
        self._commit(self.document)
        self._set_status(f"Deleted '{name}'.")

    def _move(self, delta):
        name = self._selected_name()
        if name is None:
            return

        self.document, _ = read_document(self.image)
        if core.move_comp(self.document, name, delta):
            self._commit(self.document, select=name)

    def _on_row_activated(self, _listbox, row):
        name = getattr(row, "comp_name", None)
        if name is not None:
            self._apply(name)

    def _on_apply(self, _button):
        name = self._selected_name()
        if name is not None:
            self._apply(name)

    def _apply(self, name):
        self.document, _ = read_document(self.image)
        comp = core.find_comp(self.document, name)
        if comp is None:
            self.refresh()
            self._set_status(f"'{name}' no longer exists.", is_error=True)
            return

        try:
            plan = apply_comp_to_image(
                self.image,
                comp,
                restore_positions=self.check_positions.get_active(),
                hide_unrecorded=self.check_hide.get_active(),
            )
        except Exception as exc:  # keep the panel alive on GIMP-side failures
            traceback.print_exc()
            self._set_status(f"Could not apply '{name}': {exc}", is_error=True)
            return

        detail = f"Applied '{name}' to {plan.matched} layers"
        if plan.unmatched:
            detail += f"; {plan.unmatched} recorded layers no longer exist"
        self._set_status(detail + ".")

        core.set_active(self.document, name)
        write_document(self.image, self.document)

    def run(self):
        Gtk.Window.present(self)
        Gtk.main()


# ---------------------------------------------------------------------------
# Procedure callbacks
# ---------------------------------------------------------------------------


def run_panel(procedure, config, data):
    GimpUi.init("layer-comps.py")
    image = config.get_property("image")
    if image is None:
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, "No image.")

    LayerCompsPanel(image).run()
    return _result(procedure, Gimp.PDBStatusType.SUCCESS)


def run_create(procedure, config, data):
    image = config.get_property("image")
    name = config.get_property("name") or ""
    overwrite = config.get_property("overwrite")

    try:
        document, error = read_document(image)
        if error:
            _notify(config, error)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, error)

        comp = capture_current(image, name, core.find_comp(document, name))
        changed, error = core.upsert_comp(document, comp, overwrite=overwrite)
        if not changed:
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, error)

        write_document(image, document)
        return _result(procedure, Gimp.PDBStatusType.SUCCESS)
    except Exception:
        message = traceback.format_exc()
        _notify(config, message)
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)


def run_apply(procedure, config, data):
    image = config.get_property("image")
    name = config.get_property("name") or ""

    try:
        document, error = read_document(image)
        if error:
            _notify(config, error)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, error)

        comp = core.find_comp(document, name)
        if comp is None:
            message = f"No comp named '{name}'."
            _notify(config, message)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)

        apply_comp_to_image(
            image,
            comp,
            restore_positions=config.get_property("restore-positions"),
            hide_unrecorded=config.get_property("hide-unrecorded"),
        )
        core.set_active(document, name)
        write_document(image, document)
        return _result(procedure, Gimp.PDBStatusType.SUCCESS)
    except Exception:
        message = traceback.format_exc()
        _notify(config, message)
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)


def cycle_comp(image, step):
    """Apply the comp *step* places after the active one; return its name."""
    document, error = read_document(image)
    if error:
        return None, error

    name = core.next_comp_name(document, step)
    if name is None:
        return None, "No comps stored in this image."

    comp = core.find_comp(document, name)
    prefs = load_prefs()
    apply_comp_to_image(
        image,
        comp,
        restore_positions=bool(prefs.get("restore_positions", True)),
        hide_unrecorded=bool(prefs.get("hide_unrecorded", False)),
    )
    core.set_active(document, name)
    write_document(image, document)
    return name, None


def _run_cycle(procedure, config, step):
    image = config.get_property("image")
    try:
        _name, error = cycle_comp(image, step)
        if error:
            _notify(config, error)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, error)
        return _result(procedure, Gimp.PDBStatusType.SUCCESS)
    except Exception:
        message = traceback.format_exc()
        _notify(config, message)
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)


def run_next(procedure, config, data):
    return _run_cycle(procedure, config, 1)


def run_prev(procedure, config, data):
    return _run_cycle(procedure, config, -1)


def run_delete(procedure, config, data):
    image = config.get_property("image")
    name = config.get_property("name") or ""

    try:
        document, error = read_document(image)
        if error:
            _notify(config, error)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, error)

        if not core.remove_comp(document, name):
            message = f"No comp named '{name}'."
            _notify(config, message)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)

        write_document(image, document)
        return _result(procedure, Gimp.PDBStatusType.SUCCESS)
    except Exception:
        message = traceback.format_exc()
        _notify(config, message)
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)


def run_list(procedure, config, data):
    image = config.get_property("image")
    document, error = read_document(image)
    payload = json.dumps(core.comp_names(document))
    if error:
        _notify(config, error)

    values = procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, None)
    # new_return_values pre-fills the declared return slots with their
    # defaults, so replace the placeholder instead of appending after it.
    if values.length() > 1:
        values.remove(1)
    values.append(payload)
    return values


def run_export(procedure, config, data):
    image = config.get_property("image")
    target = config.get_property("file")

    try:
        document, error = read_document(image)
        if error:
            _notify(config, error)

        path = target.get_path() if target is not None else None
        if not path:
            message = "No output file selected."
            _notify(config, message)
            return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)

        with open(path, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False)
        return _result(procedure, Gimp.PDBStatusType.SUCCESS)
    except Exception:
        message = traceback.format_exc()
        _notify(config, message)
        return _result(procedure, Gimp.PDBStatusType.EXECUTION_ERROR, message)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

RUNNERS = {
    PROC_PANEL: run_panel,
    PROC_PANEL_WINDOW: run_panel,
    PROC_CREATE: run_create,
    PROC_APPLY: run_apply,
    PROC_DELETE: run_delete,
    PROC_LIST: run_list,
    PROC_EXPORT: run_export,
    PROC_NEXT: run_next,
    PROC_PREV: run_prev,
}


class LayerComps(Gimp.PlugIn):
    def do_set_i18n(self, name):
        # No catalog shipped; silence GIMP's missing-locale warning.
        return False, None, None

    def do_query_procedures(self):
        return list(RUNNERS)

    def do_create_procedure(self, name):
        runner = RUNNERS.get(name)
        if runner is None:
            return None

        procedure = Gimp.Procedure.new(
            self, name, Gimp.PDBProcType.PLUGIN, runner, None
        )
        procedure.set_attribution(AUTHOR, AUTHOR, COPYRIGHT)
        procedure.set_image_types("")

        # Every PDB procedure takes a run mode first; menu-installable
        # procedures *must* declare it or GIMP refuses the menu path.
        procedure.add_enum_argument(
            "run-mode",
            "Run mode",
            "The run mode",
            Gimp.RunMode,
            Gimp.RunMode.WITH_LAST_VALS,
            GObject.ParamFlags.READWRITE,
        )

        if name in (PROC_PANEL, PROC_PANEL_WINDOW):
            if name == PROC_PANEL:
                procedure.set_menu_label("_Panel...")
                procedure.add_menu_path("<Image>/Filters/Layer Comps/Panel")
            else:
                procedure.set_menu_label("Layer _Comps")
                procedure.add_menu_path("<Image>/Windows/Layer Comps")
            procedure.set_documentation(
                "Named snapshots of layer visibility, opacity and position",
                "Open the Layer Comps panel for this image. Comps are stored "
                "inside the .xcf and can be applied at any time.",
                "",
            )
            procedure.add_image_argument(
                "image",
                "Image",
                "The image to manage comps for",
                False,
                GObject.ParamFlags.READWRITE,
            )
            return procedure

        procedure.set_documentation(
            "Layer Comps",
            "Layer comps scripting helper",
            "",
        )
        procedure.add_image_argument(
            "image",
            "Image",
            "The image to work on",
            False,
            GObject.ParamFlags.READWRITE,
        )

        if name == PROC_CREATE:
            procedure.set_menu_label("Create Comp")
            procedure.add_string_argument(
                "name", "Name", "Name of the new comp", "", GObject.ParamFlags.READWRITE
            )
            procedure.add_boolean_argument(
                "overwrite",
                "Overwrite",
                "Replace a comp with the same name",
                False,
                GObject.ParamFlags.READWRITE,
            )
        elif name == PROC_APPLY:
            procedure.set_menu_label("Apply Comp")
            procedure.add_string_argument(
                "name", "Name", "Name of the comp to apply", "", GObject.ParamFlags.READWRITE
            )
            procedure.add_boolean_argument(
                "restore-positions",
                "Restore positions",
                "Move layers back to their saved canvas offsets",
                True,
                GObject.ParamFlags.READWRITE,
            )
            procedure.add_boolean_argument(
                "hide-unrecorded",
                "Hide unrecorded",
                "Hide layers the comp does not mention",
                False,
                GObject.ParamFlags.READWRITE,
            )
        elif name == PROC_DELETE:
            procedure.set_menu_label("Delete Comp")
            procedure.add_string_argument(
                "name", "Name", "Name of the comp to delete", "", GObject.ParamFlags.READWRITE
            )
        elif name == PROC_LIST:
            procedure.set_menu_label("List Comps")
            procedure.add_string_return_value(
                "names",
                "Names",
                "JSON array of comp names in this image",
                "[]",
                GObject.ParamFlags.READABLE,
            )
        elif name == PROC_EXPORT:
            procedure.set_menu_label("Export Comps")
            procedure.add_file_argument(
                "file",
                "File",
                "Where to write the comps JSON",
                Gimp.FileChooserAction.SAVE,
                False,
                None,
                GObject.ParamFlags.READWRITE,
            )
        elif name == PROC_NEXT:
            procedure.set_menu_label("Next _Comp")
            procedure.add_menu_path("<Image>/Filters/Layer Comps/Next Comp")
        elif name == PROC_PREV:
            procedure.set_menu_label("Pre_vious Comp")
            procedure.add_menu_path("<Image>/Filters/Layer Comps/Previous Comp")

        return procedure


if __name__ == "__main__":
    Gimp.main(LayerComps.__gtype__, sys.argv)
