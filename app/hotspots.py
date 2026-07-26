"""Best-effort static detection of click-triggered branches (buttons whose
handler does gotoAndPlay/gotoAndStop elsewhere), so the user gets a heads-up
about Easter eggs without having to sit through every cartoon first.

This is regex pattern-matching over FFDec's decompiled ActionScript source,
not a real interpreter. It catches the common patterns small hand-authored
Flash shorts use (on(release){...}, .onRelease = function(){...},
addEventListener(MouseEvent.CLICK, ...) + a gotoAndPlay/Stop in the handler)
but isn't guaranteed to catch every way a click could be wired up - treat it
as a helpful hint, not a guarantee.
"""

from __future__ import annotations

import re
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import converter

LogFn = Callable[[str], None]

BBox = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax, in stage pixels

_BUTTON_ID_RE = re.compile(r"DefineButton2_(\d+)")


@dataclass
class Hotspot:
    source_file: str
    description: str
    target_frame: Optional[int]  # None if the branch target is a label, not a numeric frame
    bbox_px: Optional[BBox] = None  # on-stage clickable region, if resolvable

    def label(self) -> str:
        target = f"frame {self.target_frame}" if self.target_frame else "an unresolved target"
        return f"{self.description} -> {target} ({self.source_file})"


Matrix = tuple[float, float, float, float, float, float]  # a, b, c, d, tx, ty
_IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _parse_matrix_el(el: Optional[ET.Element]) -> Matrix:
    if el is None:
        return _IDENTITY
    has_scale = el.get("hasScale") == "true"
    has_rotate = el.get("hasRotate") == "true"
    a = float(el.get("scaleX", "1")) if has_scale else 1.0
    d = float(el.get("scaleY", "1")) if has_scale else 1.0
    b = float(el.get("rotateSkew0", "0")) if has_rotate else 0.0
    c = float(el.get("rotateSkew1", "0")) if has_rotate else 0.0
    tx = float(el.get("translateX", "0"))
    ty = float(el.get("translateY", "0"))
    return (a, b, c, d, tx, ty)


def _apply_matrix(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, tx, ty = m
    return (a * x + c * y + tx, b * x + d * y + ty)


def _transform_bbox_twips(bbox: tuple[float, float, float, float], *matrices: Matrix) -> tuple[float, float, float, float]:
    """Transform a (xmin, ymin, xmax, ymax) box's 4 corners through a chain
    of matrices (applied in order) and return the new axis-aligned bbox -
    correct even if a placement happens to be rotated/skewed."""
    xmin, ymin, xmax, ymax = bbox
    corners = [(xmin, ymin), (xmax, ymin), (xmin, ymax), (xmax, ymax)]
    for m in matrices:
        corners = [_apply_matrix(m, x, y) for x, y in corners]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def _find_button_bboxes(xml_text: str) -> dict[str, list[BBox]]:
    """Maps SWF button/character ID -> list of on-stage pixel bboxes (one per
    placement - the same button can legally be placed more than once, e.g. a
    recurring nav button reappearing across scenes; all are returned rather
    than picking just one). Only looks at the root timeline's direct
    children (not sprites' own nested timelines), matching how buttons are
    laid out in simple, single-timeline Flash shorts."""
    root = ET.fromstring(xml_text)
    tags_el = root.find("tags")
    if tags_el is None:
        return {}

    shape_bounds: dict[str, tuple[float, float, float, float]] = {}
    hit_shape_and_matrix: dict[str, tuple[str, Matrix]] = {}  # button_id -> (shape_id, placeMatrix)

    for item in tags_el:
        item_type = item.get("type")
        if item_type in ("DefineShapeTag", "DefineShape2Tag", "DefineShape3Tag", "DefineShape4Tag"):
            shape_id = item.get("shapeId")
            bounds_el = item.find("shapeBounds")
            if shape_id is not None and bounds_el is not None:
                shape_bounds[shape_id] = (
                    float(bounds_el.get("Xmin", "0")),
                    float(bounds_el.get("Ymin", "0")),
                    float(bounds_el.get("Xmax", "0")),
                    float(bounds_el.get("Ymax", "0")),
                )
        elif item_type == "DefineButton2Tag":
            button_id = item.get("buttonId")
            characters_el = item.find("characters")
            if button_id is None or characters_el is None:
                continue
            for rec in characters_el:
                if rec.get("buttonStateHitTest") == "true":
                    hit_shape_and_matrix[button_id] = (
                        rec.get("characterId"),
                        _parse_matrix_el(rec.find("placeMatrix")),
                    )
                    break

    placements: dict[str, list[Matrix]] = {}
    for item in tags_el:
        if item.get("type") in ("PlaceObject2Tag", "PlaceObject3Tag"):
            char_id = item.get("characterId")
            if char_id is not None and char_id in hit_shape_and_matrix:
                placements.setdefault(char_id, []).append(_parse_matrix_el(item.find("matrix")))

    result: dict[str, list[BBox]] = {}
    for button_id, (shape_id, place_matrix) in hit_shape_and_matrix.items():
        bounds = shape_bounds.get(shape_id)
        if bounds is None:
            continue
        for stage_matrix in placements.get(button_id, []):
            xmin, ymin, xmax, ymax = _transform_bbox_twips(bounds, place_matrix, stage_matrix)
            result.setdefault(button_id, []).append((xmin / 20, ymin / 20, xmax / 20, ymax / 20))
    return result


_BRACE_BODY = r"\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}"
_AS2_BUTTON_RE = re.compile(r"on\s*\(\s*(release|press)\s*\)\s*" + _BRACE_BODY, re.IGNORECASE | re.DOTALL)
_ONRELEASE_ASSIGN_RE = re.compile(r"\.on(Release|Press)\s*=\s*function\s*\([^)]*\)\s*" + _BRACE_BODY, re.DOTALL)
_AS3_LISTENER_RE = re.compile(r"addEventListener\s*\(\s*MouseEvent\.CLICK\s*,\s*([A-Za-z_$][\w$]*)")
_GOTO_RE = re.compile(r'gotoAnd(?:Play|Stop)\s*\(\s*["\']?([\w]+)["\']?\s*\)')


def _extract_goto_target(body: str) -> Optional[str]:
    m = _GOTO_RE.search(body)
    return m.group(1) if m else None


def _to_int(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None  # it's a frame label, not a numeric frame


def find_hotspots(swf_path: Path, log: LogFn) -> list[Hotspot]:
    env = converter._java_env()

    bboxes_by_button: dict[str, list[BBox]] = {}
    try:
        xml_text = converter._swf2xml(swf_path, log, env)
        bboxes_by_button = _find_button_bboxes(xml_text)
    except Exception as exc:  # noqa: BLE001
        log(f"Hotspot geometry extraction failed ({exc}); overlay boxes won't be available.")

    with tempfile.TemporaryDirectory() as tmp:
        scripts_dir = Path(tmp) / "scripts"
        scripts_dir.mkdir()
        try:
            converter._run(
                [
                    str(converter.FFDEC_SH),
                    "-format",
                    "script:as",
                    "-export",
                    "script",
                    str(scripts_dir),
                    str(swf_path),
                ],
                log,
                env=env,
            )
        except converter.ConversionError as exc:
            log(f"Hotspot detection: script export failed ({exc}); skipping.")
            return []

        hotspots: list[Hotspot] = []

        def _emit(rel: str, description: str, target_frame: Optional[int]) -> None:
            button_match = _BUTTON_ID_RE.search(rel)
            bboxes = bboxes_by_button.get(button_match.group(1)) if button_match else None
            if bboxes:
                for bbox in bboxes:
                    hotspots.append(Hotspot(rel, description, target_frame, bbox_px=bbox))
            else:
                hotspots.append(Hotspot(rel, description, target_frame))

        for as_file in scripts_dir.rglob("*.as"):
            try:
                text = as_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(as_file.relative_to(scripts_dir))

            for m in _AS2_BUTTON_RE.finditer(text):
                target = _extract_goto_target(m.group(2))
                _emit(rel, f"on({m.group(1)}) click handler", _to_int(target))

            for m in _ONRELEASE_ASSIGN_RE.finditer(text):
                target = _extract_goto_target(m.group(2))
                _emit(rel, f"on{m.group(1)} handler", _to_int(target))

            for m in _AS3_LISTENER_RE.finditer(text):
                func_name = re.escape(m.group(1))
                func_re = re.compile(r"function\s+" + func_name + r"\s*\([^)]*\)[^{]*" + _BRACE_BODY, re.DOTALL)
                fm = func_re.search(text)
                target = _extract_goto_target(fm.group(1)) if fm else None
                _emit(rel, "MouseEvent.CLICK handler", _to_int(target))

        return hotspots
