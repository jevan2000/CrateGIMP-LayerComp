# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python data model for the GIMP Layer Comps plug-in.

Nothing here imports gi or GIMP, so the whole model can be unit tested with
plain Python objects.  The GIMP-facing entry point hands us real
``Gimp.Layer`` / ``Gimp.GroupLayer`` objects, which expose exactly the small
interface used below::

    item.get_name()            -> str
    item.get_children()        -> list   (empty for a plain layer)
    item.get_visible()         -> bool
    item.get_opacity()         -> float  (0.0 .. 1.0)
    item.get_offsets()         -> (bool, int, int)
    item.set_visible(bool)
    item.set_opacity(float)
    item.set_offsets(int, int)

A "comp" is a named snapshot of the image's layer tree.  It records, for every
layer and layer group, whether it was visible, its opacity, and its canvas
offset.  Snapshots are stored as one JSON document in an image parasite, so
they travel inside the .xcf.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any

# Image parasite that holds the whole layer-comps document.
PARASITE_NAME = "gimp-layer-comps"

# Bumped only when the on-disk shape changes incompatibly.
DOCUMENT_VERSION = 1

# Opacity is a float in GIMP 3.  Rounding keeps the JSON small and stable.
_OPACITY_DIGITS = 6


# ---------------------------------------------------------------------------
# Document helpers
# ---------------------------------------------------------------------------


def new_document() -> dict[str, Any]:
    """Return an empty layer-comps document."""
    return {"version": DOCUMENT_VERSION, "comps": []}


def serialize(document: dict[str, Any]) -> bytes:
    """Encode a document as the UTF-8 bytes stored in the parasite."""
    return json.dumps(
        document, ensure_ascii=False, separators=(",", ":"), sort_keys=False
    ).encode("utf-8")


def _as_text(raw: Any) -> str:
    if isinstance(raw, (bytes, bytearray, memoryview)):
        return bytes(raw).decode("utf-8", "replace")
    if isinstance(raw, (list, tuple)):
        # PyGObject hands parasite data back as a list of byte values.
        return bytes(raw).decode("utf-8", "replace")
    return str(raw)


def parse_document(raw: Any) -> tuple[dict[str, Any], str | None]:
    """Decode parasite bytes into a document.

    Returns ``(document, error)``.  On any problem a fresh empty document is
    returned together with a human-readable error, so callers can warn the
    user without losing their image.
    """
    if raw is None:
        return new_document(), None

    try:
        parsed = json.loads(_as_text(raw))
    except (ValueError, TypeError) as exc:
        return new_document(), f"Layer comps data is not valid JSON: {exc}"

    if not isinstance(parsed, dict) or not isinstance(parsed.get("comps"), list):
        return new_document(), "Layer comps data has an unexpected structure."

    document = copy.deepcopy(parsed)
    document.setdefault("version", DOCUMENT_VERSION)
    clean_comps = []
    for comp in document["comps"]:
        if isinstance(comp, dict) and isinstance(comp.get("name"), str):
            comp.setdefault("layers", [])
            if isinstance(comp["layers"], list):
                clean_comps.append(comp)
    document["comps"] = clean_comps
    return document, None


# ---------------------------------------------------------------------------
# Layer tree walking
# ---------------------------------------------------------------------------


@dataclass
class LayerRef:
    """A layer plus its stable-ish identity within the tree."""

    item: Any
    path: list[str]
    occurrences: list[int]

    @property
    def key(self) -> tuple[tuple[str, ...], tuple[int, ...]]:
        return (tuple(self.path), tuple(self.occurrences))


def _children_of(item: Any) -> list[Any]:
    try:
        children = item.get_children()
    except Exception:
        return []
    return list(children) if children else []


def walk_layers(top_level_items: list[Any]) -> list[LayerRef]:
    """Flatten the layer tree, top layer first, depth first.

    ``path`` is the chain of layer names; ``occurrences`` disambiguates
    same-named siblings (``Layer``, ``Layer`` #2, ...) so a comp still
    resolves correctly when two layers share a name.
    """
    refs: list[LayerRef] = []

    def visit(items: list[Any], path: list[str], occ: list[int]) -> None:
        seen: dict[str, int] = {}
        for item in items:
            name = str(item.get_name())
            nth = seen.get(name, 0)
            seen[name] = nth + 1

            child_path = path + [name]
            child_occ = occ + [nth]
            refs.append(LayerRef(item=item, path=child_path, occurrences=child_occ))

            children = _children_of(item)
            if children:
                visit(children, child_path, child_occ)

    visit(list(top_level_items), [], [])
    return refs


# ---------------------------------------------------------------------------
# Capturing and applying
# ---------------------------------------------------------------------------


def _offset_of(item: Any) -> tuple[int, int]:
    result = item.get_offsets()
    # GIMP 3 returns (success, x, y).
    if isinstance(result, (list, tuple)) and len(result) == 3:
        return int(result[1]), int(result[2])
    if isinstance(result, (list, tuple)) and len(result) == 2:
        return int(result[0]), int(result[1])
    return 0, 0


def capture_comp(
    top_level_items: list[Any],
    name: str,
    *,
    created: str | None = None,
    updated: str | None = None,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Snapshot the current layer tree as a comp named *name*."""
    if not name or not name.strip():
        raise ValueError("A comp needs a non-empty name.")

    layers = []
    for ref in walk_layers(top_level_items):
        x, y = _offset_of(ref.item)
        layers.append(
            {
                "path": list(ref.path),
                "occ": list(ref.occurrences),
                "visible": bool(ref.item.get_visible()),
                "opacity": round(float(ref.item.get_opacity()), _OPACITY_DIGITS),
                "offset": [x, y],
            }
        )

    if previous:
        created = previous.get("created") or created
        updated = updated or previous.get("updated")

    return {
        "name": name.strip(),
        "created": created,
        "updated": updated,
        "layers": layers,
    }


@dataclass
class ApplyOp:
    """A single mutation the plug-in should perform on the live image."""

    item: Any
    visible: bool
    opacity: float
    offset: tuple[int, int] | None = None


@dataclass
class ApplyPlan:
    ops: list[ApplyOp] = field(default_factory=list)
    unmatched: int = 0
    hidden_unrecorded: int = 0

    @property
    def matched(self) -> int:
        return len(self.ops)


def plan_apply(
    comp: dict[str, Any],
    top_level_items: list[Any],
    *,
    restore_positions: bool = True,
    hide_unrecorded: bool = False,
) -> ApplyPlan:
    """Work out how to bring the image back to the state captured in *comp*.

    Layers recorded in the comp but missing from the image are counted in
    ``unmatched`` and skipped.  When *hide_unrecorded* is true, any layer in
    the image that the comp does not mention is hidden.
    """
    current = {ref.key: ref.item for ref in walk_layers(top_level_items)}

    plan = ApplyPlan()
    recorded: set[tuple[tuple[str, ...], tuple[int, ...]]] = set()

    for entry in comp.get("layers", []):
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        occ = entry.get("occ")
        if not isinstance(path, list) or not isinstance(occ, list):
            continue

        key = (tuple(str(part) for part in path), tuple(int(n) for n in occ))
        item = current.get(key)
        if item is None:
            plan.unmatched += 1
            continue

        recorded.add(key)
        plan.ops.append(
            ApplyOp(
                item=item,
                visible=bool(entry.get("visible", True)),
                opacity=max(0.0, min(1.0, float(entry.get("opacity", 1.0)))),
                offset=(
                    int(entry.get("offset", [0, 0])[0]),
                    int(entry.get("offset", [0, 0])[1]),
                )
                if restore_positions
                else None,
            )
        )

    if hide_unrecorded:
        for key, item in current.items():
            if key in recorded:
                continue
            plan.hidden_unrecorded += 1
            plan.ops.append(ApplyOp(item=item, visible=False, opacity=-1.0))

    return plan


# ---------------------------------------------------------------------------
# Document mutation
# ---------------------------------------------------------------------------


def find_comp(document: dict[str, Any], name: str) -> dict[str, Any] | None:
    for comp in document.get("comps", []):
        if comp.get("name") == name:
            return comp
    return None


def comp_names(document: dict[str, Any]) -> list[str]:
    return [comp["name"] for comp in document.get("comps", []) if "name" in comp]


def name_conflict(
    document: dict[str, Any], name: str, ignore: str | None = None
) -> str | None:
    """Return an existing comp name that collides case-insensitively."""
    wanted = name.strip().casefold()
    for comp in document.get("comps", []):
        existing = comp.get("name", "")
        if ignore is not None and existing == ignore:
            continue
        if existing.strip().casefold() == wanted:
            return existing
    return None


def upsert_comp(
    document: dict[str, Any], comp: dict[str, Any], *, overwrite: bool = True
) -> tuple[bool, str | None]:
    """Insert or replace a comp by name.  Returns ``(changed, error)``."""
    name = comp.get("name", "").strip()
    if not name:
        return False, "A comp needs a non-empty name."
    comp["name"] = name

    existing = find_comp(document, name)
    if existing is None:
        document.setdefault("comps", []).append(comp)
        return True, None

    if not overwrite:
        return False, f"A comp named '{name}' already exists."

    index = document["comps"].index(existing)
    document["comps"][index] = comp
    return True, None


def remove_comp(document: dict[str, Any], name: str) -> bool:
    for index, comp in enumerate(document.get("comps", [])):
        if comp.get("name") == name:
            del document["comps"][index]
            if document.get("active") == name:
                document.pop("active", None)
            return True
    return False


def rename_comp(
    document: dict[str, Any], old: str, new: str
) -> tuple[bool, str | None]:
    new = new.strip()
    if not new:
        return False, "A comp needs a non-empty name."

    comp = find_comp(document, old)
    if comp is None:
        return False, f"No comp named '{old}'."

    if new == old:
        return True, None

    clash = name_conflict(document, new, ignore=old)
    if clash is not None:
        return False, f"A comp named '{clash}' already exists."

    comp["name"] = new
    if document.get("active") == old:
        document["active"] = new
    return True, None


def move_comp(document: dict[str, Any], name: str, delta: int) -> bool:
    """Move a comp up (-1) or down (+1) in the list."""
    comps = document.get("comps", [])
    for index, comp in enumerate(comps):
        if comp.get("name") == name:
            target = index + delta
            if target < 0 or target >= len(comps):
                return False
            comps.insert(target, comps.pop(index))
            return True
    return False


def set_active(document: dict[str, Any], name: str) -> bool:
    """Remember which comp was applied last (used by Next/Previous)."""
    if find_comp(document, name) is None:
        return False
    document["active"] = name
    return True


def next_comp_name(document: dict[str, Any], step: int = 1) -> str | None:
    """Name of the comp *step* places after the active one, wrapping.

    With no active comp, ``step=1`` starts at the first comp and ``step=-1``
    at the last, which is what a fresh Next/Previous should do.
    """
    names = comp_names(document)
    if not names:
        return None

    active = document.get("active")
    if active in names:
        index = (names.index(active) + step) % len(names)
    else:
        index = 0 if step >= 0 else len(names) - 1
    return names[index]

