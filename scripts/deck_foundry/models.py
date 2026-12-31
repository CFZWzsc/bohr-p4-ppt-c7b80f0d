"""Immutable domain models, geometry algebra, and WCAG color arithmetic."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

EMU_PER_PT: float = 12700.0
EMU_PER_INCH: float = 914400.0
DEFAULT_SLIDE_W: int = 12192000
DEFAULT_SLIDE_H: int = 6858000


class ContractStyle(str, Enum):
    PATH_OBJECT = "path_object"
    FLAT_DESCRIPTOR = "flat_descriptor"
    ENVELOPE = "envelope"


class EvidenceClass(str, Enum):
    SCHEMATIC = "schematic_diagram"
    EXPERIMENTAL = "experimental_result"
    DATA_TABLE = "data_table"
    PRIOR_BASELINE = "prior_work_baseline"


class SlideRole(str, Enum):
    COVER = "cover"
    PROBLEM = "problem"
    METHOD = "method"
    EVIDENCE = "evidence"
    ABLATION = "ablation"
    LIMITATIONS = "limitations"
    CONCLUSION = "conclusion"
    RECAP = "recap"
    READING_GUIDE = "reading_guide"


@dataclass(frozen=True, slots=True)
class RgbColor:
    r: int
    g: int
    b: int

    @classmethod
    def from_hex(cls, raw: str, fallback: tuple[int, int, int] = (20, 30, 48)) -> RgbColor:
        cleaned = str(raw or "").strip().lstrip("#")
        if len(cleaned) != 6:
            return cls(*fallback)
        try:
            return cls(int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            return cls(*fallback)

    def to_hex(self) -> str:
        return f"{self.r:02X}{self.g:02X}{self.b:02X}"

    def to_css(self) -> str:
        return f"#{self.to_hex()}"

    def relative_luminance(self) -> float:
        def channel(c: int) -> float:
            s = c / 255.0
            return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * channel(self.r) + 0.7152 * channel(self.g) + 0.0722 * channel(self.b)

    def contrast_against(self, other: RgbColor) -> float:
        l1 = self.relative_luminance()
        l2 = other.relative_luminance()
        hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
        return round((hi + 0.05) / (lo + 0.05), 2)

    def enforce_wcag(self, bg: RgbColor, min_ratio: float = 4.5) -> RgbColor:
        if self.contrast_against(bg) >= min_ratio:
            return self
        dark_ink = RgbColor(15, 23, 42)
        light_ink = RgbColor(248, 250, 252)
        return dark_ink if dark_ink.contrast_against(bg) >= light_ink.contrast_against(bg) else light_ink


@dataclass(frozen=True, slots=True)
class Box2D:
    x: int
    y: int
    cx: int
    cy: int

    @property
    def right(self) -> int:
        return self.x + self.cx

    @property
    def bottom(self) -> int:
        return self.y + self.cy

    @property
    def area(self) -> int:
        return max(0, self.cx) * max(0, self.cy)

    @property
    def width_pt(self) -> float:
        return self.cx / EMU_PER_PT

    @property
    def height_pt(self) -> float:
        return self.cy / EMU_PER_PT

    def intersection_area(self, other: Box2D) -> int:
        ix = min(self.right, other.right) - max(self.x, other.x)
        iy = min(self.bottom, other.bottom) - max(self.y, other.y)
        return ix * iy if (ix > 0 and iy > 0) else 0

    def overlap_fraction(self, other: Box2D) -> float:
        small = min(self.area, other.area)
        return self.intersection_area(other) / float(small) if small > 0 else 0.0

    def clamp(self, min_x: int, min_y: int, max_x: int, max_y: int) -> Box2D:
        nx = max(min_x, min(self.x, max_x - 200000))
        ny = max(min_y, min(self.y, max_y - 200000))
        ncx = max(200000, min(self.cx, max_x - nx))
        ncy = max(200000, min(self.cy, max_y - ny))
        return Box2D(nx, ny, ncx, ncy)

    def scale(self, sx: float, sy: float) -> Box2D:
        return Box2D(int(round(self.x * sx)), int(round(self.y * sy)), int(round(self.cx * sx)), int(round(self.cy * sy)))

    def split_columns(self, left_ratio: float = 0.50, gap: int = 240000) -> tuple[Box2D, Box2D]:
        usable = max(600000, self.cx - gap)
        lw = int(usable * left_ratio)
        rw = max(300000, usable - lw)
        return Box2D(self.x, self.y, lw, self.cy), Box2D(self.x + lw + gap, self.y, rw, self.cy)

    def as_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "cx": self.cx, "cy": self.cy}


@dataclass(frozen=True, slots=True)
class PlaceholderSlot:
    ph_type: str
    idx: str | None
    name: str
    box: Box2D | None
    from_master: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.ph_type,
            "idx": self.idx,
            "name": self.name,
            "xfrm": self.box.as_dict() if self.box else None,
            "inherited_from_master": self.from_master,
        }


@dataclass(frozen=True, slots=True)
class LayoutDescriptor:
    part: str
    name: str
    layout_type: str
    master_part: str
    slots: tuple[PlaceholderSlot, ...]

    def find_slot(self, preferred_types: tuple[str, ...], skip_indices: set[str | None] | None = None) -> PlaceholderSlot | None:
        excluded = skip_indices or set()
        for target in preferred_types:
            for slot in self.slots:
                if slot.ph_type == target and slot.idx not in excluded:
                    return slot
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "part": self.part,
            "name": self.name,
            "layout_type": self.layout_type,
            "master_part": self.master_part,
            "placeholders": [s.as_dict() for s in self.slots],
        }


@dataclass(frozen=True, slots=True)
class TemplateDescriptor:
    filename: str
    source_path: Path | None
    readable: bool
    is_potx: bool
    slide_w: int = DEFAULT_SLIDE_W
    slide_h: int = DEFAULT_SLIDE_H
    slide_sz_type: str = ""
    notes_w: int = 6858000
    notes_h: int = 9144000
    theme_part: str = ""
    theme_xml_sha256: str = ""
    master_xml_sha256: str = ""
    theme_fonts: dict[str, str] = field(default_factory=dict)
    theme_colors: dict[str, str] = field(default_factory=dict)
    master_parts: tuple[str, ...] = ()
    master_color_maps: dict[str, dict[str, str]] = field(default_factory=dict)
    layouts: tuple[LayoutDescriptor, ...] = ()
    has_notes_master: bool = False
    existing_slides: int = 0
    recommended: dict[str, str] = field(default_factory=dict)
    error: str = ""

    def layout_by_part(self, part: str) -> LayoutDescriptor | None:
        return next((lay for lay in self.layouts if lay.part == part), None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "file": self.filename,
            "readable": self.readable,
            "is_potx": self.is_potx,
            "slide_size_emu": {"cx": self.slide_w, "cy": self.slide_h, "type": self.slide_sz_type},
            "slide_size_in": [round(self.slide_w / EMU_PER_INCH, 3), round(self.slide_h / EMU_PER_INCH, 3)],
            "notes_size_emu": {"cx": self.notes_w, "cy": self.notes_h},
            "theme_part": self.theme_part,
            "theme_xml_sha256": self.theme_xml_sha256,
            "master_xml_sha256": self.master_xml_sha256,
            "theme_fonts": dict(self.theme_fonts),
            "theme_colours": dict(self.theme_colors),
            "slide_masters": list(self.master_parts),
            "slide_layouts": [lay.as_dict() for lay in self.layouts],
            "has_notes_master": self.has_notes_master,
            "existing_slide_count": self.existing_slides,
            "recommended_layouts": dict(self.recommended),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class ParagraphAnchor:
    pid: str
    source_file: str
    page: int
    section: str
    body: str
    block_id: str = ""

    def header_line(self) -> str:
        return f"[{self.pid} | {self.source_file} p.{self.page} | {self.section}] {self.body}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.pid,
            "source_id": self.source_file,
            "page": self.page,
            "section": self.section,
            "block_id": self.block_id or f"p{self.page}-{self.pid.lower()}",
            "text": self.body,
        }


@dataclass(frozen=True, slots=True)
class ExhibitAnchor:
    exhibit_id: str
    evidence_class: EvidenceClass
    caption: str
    pid: str
    page: int
    source_file: str
    image_file: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "exhibit_id": self.exhibit_id,
            "evidence_class": self.evidence_class.value,
            "caption": self.caption,
            "paragraph_id": self.pid,
            "page": self.page,
            "source_id": self.source_file,
            "image_file": self.image_file,
        }


@dataclass(frozen=True, slots=True)
class ChartSeriesSpec:
    title: str
    unit: str
    series_name: str
    categories: tuple[str, ...]
    values: tuple[float, ...]
    raw_labels: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "unit": self.unit,
            "series_name": self.series_name,
            "categories": list(self.categories),
            "values": list(self.values),
            "raw_labels": list(self.raw_labels),
        }


@dataclass(slots=True)
class SlideBlueprintItem:
    slide_number: int
    role: str
    action_title: str
    subtitle: str = ""
    bullets: list[str] = field(default_factory=list)
    table_rows: list[list[str]] = field(default_factory=list)
    chart_spec: dict[str, Any] | None = None
    exhibit_id: str = ""
    evidence_class: str = ""
    image_file: str = ""
    caption_summary: str = ""
    speaker_notes: str = ""
    section: str = ""
    pages: list[int] = field(default_factory=lambda: [1])
    paragraph_ids: list[str] = field(default_factory=list)
    cited_exhibits: list[str] = field(default_factory=list)
    source_file: str = ""
    source_quote: str = ""
    title_suffix: str = ""
    truncated: bool = False
    author_supplied_notes: bool = False

    def as_dict(self) -> dict[str, Any]:
        exhibit_obj = (
            {
                "exhibit_id": self.exhibit_id,
                "evidence_class": self.evidence_class or EvidenceClass.EXPERIMENTAL.value,
                "image_file": self.image_file,
                "caption_summary": self.caption_summary,
            }
            if self.exhibit_id or self.image_file
            else None
        )
        return {
            "slide_number": self.slide_number,
            "role": self.role,
            "action_title": self.action_title,
            "subtitle": self.subtitle,
            "bullets": list(self.bullets),
            "table_rows": [list(r) for r in self.table_rows],
            "chart_spec": dict(self.chart_spec) if isinstance(self.chart_spec, dict) else None,
            "exhibit": exhibit_obj,
            "speaker_notes": self.speaker_notes,
            "title_suffix": self.title_suffix,
            "truncated": self.truncated,
            "provenance": {
                "section": self.section,
                "pages": list(self.pages),
                "paragraph_ids": list(self.paragraph_ids),
                "cited_exhibits": list(self.cited_exhibits),
                "source_id": self.source_file,
                "source_quote": self.source_quote,
            },
        }


@dataclass(frozen=True, slots=True)
class WorkspacePaths:
    input_dir: Path
    work_dir: Path
    output_dir: Path

    def ensure_writable(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
