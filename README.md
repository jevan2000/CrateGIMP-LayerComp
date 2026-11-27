# Layer Comps for GIMP 3

**Photoshop Layer Comps / Affinity States, for GIMP.**

Named snapshots of every layer's visibility, opacity and position — stored inside the
`.xcf`, applied in one undo step.

![License](https://img.shields.io/badge/license-GPL--3.0-blue)
![GIMP](https://img.shields.io/badge/GIMP-3.2%2B-5C5543)
![Python](https://img.shields.io/badge/Python-Fu-3776AB)

![Layer Comps panel](screenshots/layer-comps-panel.png)

*The Layer Comps panel with a sample document.*

---

## Why

GIMP can do layers, masks, blend modes, layer styles and non-destructive filters. What it
never had is a way to flip a document between approved states — "Hero", "No logo", "B&W
alt", "Print safe" — without rebuilding visibility by hand.

This plug-in adds that. Each comp records, for every layer and group:

- **visibility**
- **opacity**
- **canvas offset (x/y)**

Applying a comp restores all three in a single undo step. Comps are saved in a persistent
image parasite, so they travel inside the `.xcf` and survive closing GIMP.

Built and verified against **GIMP 3.2.8** (libgimp ABI 3.0, Python-Fu).

## Features

- **New from Current** — snapshot the layer tree as a named comp.
- **Update** — overwrite a comp with whatever the layers look like now, keeping its name.
- **Apply** — flip the document back; one undo step.
- **Rename / Delete / reorder** — comps are a real, ordered list.
- **Restore layer positions** — optional, for comps that change artwork placement.
- **Hide layers this comp does not mention** — optional, for client review so late additions
  never sneak into an approved view.
- **Next / Previous Comp** — flip comps from the menu or a keyboard shortcut, without focusing
  the panel.
- **Palette behaviour** — remembers its position and size per user, optional *Keep on top of
  GIMP*, no taskbar entry.
- **Tiling window manager friendly** — marks itself as a Windows tool window so GlazeWM and
  similar managers leave it floating instead of resizing it (toggleable, on by default).
- **Same-named layers are safe** — matching uses a name path plus an occurrence index, so two
  layers both called "Logo" resolve correctly.
- **Scriptable** — nine PDB procedures, including JSON export for pipelines.

### Can it be a dockable dialog?

Not in GIMP 3.2. GIMP 3 removed the plug-in dockable API: `libgimp` 3.0 no longer ships any
dockable class, and the upstream request ([issue #10306](https://gitlab.gnome.org/GNOME/gimp/-/issues/10306))
is still open. Only GIMP's own C dialogs can be dragged into a dock.

This plug-in therefore behaves as close to a docked palette as the platform allows: it is a
floating, non-modal window that stays with its image, remembers where you left it, can be pinned
on top, and can be driven entirely from **Next Comp / Previous Comp** shortcuts.

### Tiling window managers (GlazeWM, etc.)

GlazeWM tiles every top-level window and resizes it to its tile, which fights a panel. Layer Comps
defaults to **Ignore tiling window manager (GlazeWM)**: it marks the panel as a Windows tool window
(`WS_EX_TOOLWINDOW`), which GlazeWM skips outright — no tiling, no forced size, no Alt+Tab or
taskbar entry.

- Untick it if you want the panel managed and tiled like a normal window.
- If your GlazeWM version does not skip tool windows, add a window rule:

  ```yaml
  window_rules:
    - commands: ["ignore"]
      match:
        - window_title: { equals: "Layer Comps" }
          window_process: { equals: "gimp-3.2.exe" }
  ```

  Use `["set-floating"]` instead of `["ignore"]` if you still want it managed, just outside the
  tiling layout.
- Status bars that reserve a screen edge (Zebar, Waybar-style) change the work area, not the
  window size; with the toggle on, the panel keeps the size you gave it.

## Install

GIMP 3.2 or newer with Python-Fu support (the official Windows builds bundle it).

1. Copy the `layer-comps` folder (this repo) into a GIMP plug-ins directory.

   **Windows, all users**
   ```
   C:\Program Files\GIMP 3\lib\gimp\3.0\plug-ins\layer-comps\
   ```
   **Windows, current user**
   ```
   %APPDATA%\GIMP\3.2\plug-ins\layer-comps\
   ```
   **Linux**
   ```
   ~/.config/GIMP/3.0/plug-ins/layer-comps/
   ```
   **macOS**
   ```
   ~/Library/Application Support/GIMP/3.0/plug-ins/layer-comps/
   ```

2. The folder needs only two files:
   ```
   layer-comps/
     layer-comps.py
     layer_comps_core.py
   ```

3. Restart GIMP. Open **Filters > Layer Comps > Panel...** (also **Windows > Layer Comps**).

> **Note:** GIMP 3 does not expose dockable dialogs to plug-ins, so Layer Comps is a floating,
> non-modal palette. It remembers its position and size, can be pinned on top, and does not appear
> in the taskbar. See [Can it be a dockable dialog?](#can-it-be-a-dockable-dialog).

## Use

1. Arrange the document: visibility, opacity and position.
2. Open **Filters > Layer Comps > Panel...**.
3. Click **New from Current** and name it (e.g. "Hero").
4. Change the document, create more comps.
5. Select a comp and **Apply Selected Comp** (or double-click the row) to restore it.
6. Keep editing, then **Update** to re-capture the selected comp.

To flip comps without the panel, use **Filters > Layer Comps > Next Comp / Previous Comp**.
Assign them shortcuts in **Edit > Keyboard Shortcuts** (search "Layer Comp") — for example
`F7` / `F8`.

Options in the panel:

| Option | What it does |
|---|---|
| Restore layer positions | Move layers back to the x/y offsets saved in the comp |
| Hide layers this comp does not mention | Hide anything added after the comp was captured |
| Keep on top of GIMP | Pin the panel above the image window, like a docked palette |
| Ignore tiling window manager (GlazeWM) | Mark the panel as a tool window so tiling WMs do not resize it (default on) |

## Scripting (PDB)

| Procedure | Arguments | Purpose |
|---|---|---|
| `python-fu-layer-comps` | run-mode, image | Open the panel |
| `python-fu-layer-comps-window` | run-mode, image | Open the panel (Windows menu entry) |
| `python-fu-layer-comps-create` | run-mode, image, name, overwrite | Snapshot current state |
| `python-fu-layer-comps-apply` | run-mode, image, name, restore-positions, hide-unrecorded | Restore a comp |
| `python-fu-layer-comps-delete` | run-mode, image, name | Delete a comp |
| `python-fu-layer-comps-list` | run-mode, image → JSON string | Names, for batch pipelines |
| `python-fu-layer-comps-export` | run-mode, image, file | Write the comps document as JSON |
| `python-fu-layer-comps-next` | run-mode, image | Apply the next comp (wraps) |
| `python-fu-layer-comps-prev` | run-mode, image | Apply the previous comp (wraps) |

Python-Fu console example:

```python
image = Gimp.get_images()[0]
procedure = Gimp.get_pdb().lookup_procedure("python-fu-layer-comps-list")
config = procedure.create_config()
config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
config.set_property("image", image)
print(procedure.run(config).index(1))     # '["Hero", "Logo Only"]'
```

## Storage format

Comps live in one persistent image parasite, `gimp-layer-comps`, as UTF-8 JSON:

```json
{
  "version": 1,
  "active": "Hero",
  "comps": [
    {
      "name": "Hero",
      "created": "2026-11-26T14:03:11-06:00",
      "updated": "2026-11-26T14:03:11-06:00",
      "layers": [
        {
          "path": ["Header", "Logo"],
          "occ": [0, 0],
          "visible": true,
          "opacity": 0.85,
          "offset": [120, 40]
        }
      ]
    }
  ]
}
```

`path` is the chain of layer names; `occ` disambiguates same-named siblings. A comp survives
layer reordering, and reports layers that were deleted since it was captured. `active` is the
last comp applied, so Next/Previous can continue from it.

Panel position, size and toggles are stored per user in
`layer-comps-prefs.json` under GIMP's profile directory — not in the image.

## Compatibility and limits

- **GIMP 3.2+.** Uses libgimp 3.0; not compatible with GIMP 2.10.
- Records **layers and groups only** — visibility, opacity, offset. Masks, channels, blend
  modes and layer styles are out of scope for v1.
- Renaming a layer orphans its entry in older comps (the panel reports it on apply).
- Creating/renaming/deleting a comp is not in GIMP's undo history; applying a comp is.
- No thumbnails yet.
- Tested on Windows 10/11 with GIMP 3.2.8. Linux/macOS should work with a Python-enabled
  GIMP 3.2 build.

## Development

The data model is pure Python with no `gi` imports, so it is unit-testable outside GIMP.

```bash
cd layer-comps
python -m unittest test_layer_comps_core test_plugin_glue
```

There is also an in-GIMP end-to-end check that builds a throwaway image, exercises every
procedure, and proves comps survive an XCF save/reload:

```powershell
& "C:\Program Files\GIMP 3\bin\gimp-console-3.2.exe" -i `
  --batch-interpreter python-fu-eval `
  -b "exec(open('live_check.py').read())"
```

Current status: **27/27 unit tests** and **36/36 live checks** pass.

Repository layout:

```
layer-comps.py           GIMP entry point + GTK panel
layer_comps_core.py      pure data model (no gi)
test_layer_comps_core.py model unit tests
test_plugin_glue.py      parasite/glue unit tests
live_check.py            end-to-end check inside GIMP batch mode
tools/make_screenshot.py renders the panel to screenshots/
```

## Uninstall

Delete the `layer-comps` folder from the plug-ins directory. Existing `.xcf` files keep the
`gimp-layer-comps` parasite; GIMP ignores it harmlessly.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
