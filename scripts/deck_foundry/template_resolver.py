"""Read-only PresentationML (.pptx/.potx) 3-layer master/layout/theme inspector."""
from __future__ import annotations

import hashlib
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .models import (
    DEFAULT_SLIDE_H,
    DEFAULT_SLIDE_W,
    Box2D,
    LayoutDescriptor,
    PlaceholderSlot,
    TemplateDescriptor,
)

PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
DML_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

XML_NS = {"p": PML_NS, "a": DML_NS, "r": REL_NS, "pr": PKG_REL_NS}


class TemplateResolver:
    """Inspects .pptx/.potx packages with slide -> layout -> master <a:xfrm> inheritance."""

    _SLIDE_RX = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
    _LAYOUT_RX = re.compile(r"^ppt/slideLayouts/slideLayout(\d+)\.xml$")
    _MASTER_RX = re.compile(r"^ppt/slideMasters/slideMaster(\d+)\.xml$")

    @staticmethod
    def _strip_ns(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    @staticmethod
    def extract_box(node: ET.Element) -> Box2D | None:
        xfrm = node.find("p:spPr/a:xfrm", XML_NS)
        if xfrm is None:
            xfrm = node.find("p:xfrm", XML_NS)
        if xfrm is None:
            return None
        off = xfrm.find("a:off", XML_NS)
        ext = xfrm.find("a:ext", XML_NS)
        if off is None or ext is None:
            return None
        try:
            return Box2D(
                x=int(off.attrib.get("x", "0")),
                y=int(off.attrib.get("y", "0")),
                cx=int(ext.attrib.get("cx", "0")),
                cy=int(ext.attrib.get("cy", "0")),
            )
        except ValueError:
            return None

    @classmethod
    def resolve_rel_target(cls, part_name: str, rels_bytes: bytes, suffix: str) -> str | None:
        try:
            root = ET.fromstring(rels_bytes)
        except ET.ParseError:
            return None
        parent = posixpath.dirname(part_name)
        for rel in root:
            if cls._strip_ns(rel.tag) != "Relationship":
                continue
            if rel.attrib.get("Type", "").endswith(suffix):
                raw_tgt = rel.attrib.get("Target", "").replace("\\", "/")
                joined = posixpath.normpath(posixpath.join(parent, raw_tgt))
                return joined.lstrip("/")
        return None

    @classmethod
    def _extract_slots(cls, root: ET.Element) -> list[PlaceholderSlot]:
        collected: list[PlaceholderSlot] = []
        for shape in root.findall(".//p:spTree/p:sp", XML_NS):
            ph_node = shape.find("p:nvSpPr/p:nvPr/p:ph", XML_NS)
            if ph_node is None:
                continue
            cnv = shape.find("p:nvSpPr/p:cNvPr", XML_NS)
            ph_kind = str(ph_node.attrib.get("type") or "body")
            ph_idx = ph_node.attrib.get("idx")
            collected.append(
                PlaceholderSlot(
                    ph_type=ph_kind,
                    idx=str(ph_idx) if ph_idx is not None else None,
                    name=cnv.attrib.get("name", "") if cnv is not None else "",
                    box=cls.extract_box(shape),
                )
            )
        return collected

    @staticmethod
    def _master_fallback_box(master_slots: list[PlaceholderSlot], ph_kind: str, ph_idx: str | None) -> Box2D | None:
        if ph_idx is not None:
            by_idx = next((s.box for s in master_slots if s.idx == ph_idx and s.box is not None), None)
            if by_idx is not None:
                return by_idx
        match ph_kind:
            case "ctrTitle" | "title":
                candidates = ("title", "ctrTitle")
            case "subTitle":
                candidates = ("body", "subTitle")
            case "pic":
                candidates = ("pic", "body", "obj")
            case "obj" | "body":
                candidates = ("body", "obj")
            case _:
                candidates = (ph_kind,)
        for cand in candidates:
            hit = next((s.box for s in master_slots if s.ph_type == cand and s.box is not None), None)
            if hit is not None:
                return hit
        return None

    @classmethod
    def _parse_theme(cls, blob: bytes) -> tuple[dict[str, str], dict[str, str]]:
        fonts: dict[str, str] = {}
        colors: dict[str, str] = {}
        try:
            root = ET.fromstring(blob)
        except ET.ParseError:
            return fonts, colors

        for group, prefix in (("majorFont", "major"), ("minorFont", "minor")):
            branch = root.find(f".//a:fontScheme/a:{group}", XML_NS)
            if branch is None:
                continue
            for script in ("latin", "ea", "cs"):
                leaf = branch.find(f"a:{script}", XML_NS)
                if leaf is not None and leaf.attrib.get("typeface"):
                    fonts[f"{prefix}_{script}"] = leaf.attrib["typeface"]

        scheme = root.find(".//a:clrScheme", XML_NS)
        if scheme is not None:
            for item in scheme:
                slot_name = cls._strip_ns(item.tag)
                rgb = item.find("a:srgbClr", XML_NS)
                sysc = item.find("a:sysClr", XML_NS)
                if rgb is not None and rgb.attrib.get("val"):
                    colors[slot_name] = "#" + rgb.attrib["val"].upper()
                elif sysc is not None and sysc.attrib.get("lastClr"):
                    colors[slot_name] = "#" + sysc.attrib["lastClr"].upper()
        return fonts, colors

    @classmethod
    def rank_layouts(cls, layouts: tuple[LayoutDescriptor, ...], slide_h: int) -> dict[str, str]:
        if not layouts:
            return {}

        def is_vertical(lay: LayoutDescriptor) -> bool:
            return "vert" in lay.layout_type.lower() or "vertical" in lay.name.lower()

        def is_title_only_cover(lay: LayoutDescriptor) -> bool:
            kinds = {s.ph_type for s in lay.slots}
            low_name = lay.name.lower()
            return ("ctrTitle" in kinds and "subTitle" in kinds) or (
                lay.layout_type == "title" and "content" not in low_name
            )

        def title_near_top(lay: LayoutDescriptor) -> bool:
            for s in lay.slots:
                if s.ph_type in ("title", "ctrTitle") and s.box is not None:
                    return s.box.y < int(slide_h * 0.36)
            return True

        cover_choice = next(
            (lay.part for lay in layouts if not is_vertical(lay) and is_title_only_cover(lay)),
            next((lay.part for lay in layouts if not is_vertical(lay) and "title" in lay.name.lower()), layouts[0].part),
        )

        body_candidates: list[tuple[int, str]] = []
        pic_candidates: list[tuple[int, str]] = []
        for lay in layouts:
            if is_vertical(lay):
                continue
            kinds = [s.ph_type for s in lay.slots]
            has_title = any(k in ("title", "ctrTitle") for k in kinds)
            bodies = sum(1 for k in kinds if k in ("body", "obj"))
            has_pic = "pic" in kinds
            if not has_title or (bodies == 0 and not has_pic):
                continue
            if is_title_only_cover(lay):
                continue
            top_bonus = 6 if title_near_top(lay) else -10
            ftr_bonus = 2 if "ftr" in kinds else 0
            name_bonus = 5 if "content" in lay.name.lower() else 0
            if bodies >= 1:
                body_score = 12 + top_bonus + ftr_bonus + name_bonus + (3 if bodies == 1 else 1)
                body_candidates.append((body_score, lay.part))
            if has_pic and bodies >= 1:
                pic_candidates.append((25 + top_bonus + ftr_bonus, lay.part))
            elif bodies >= 2:
                pic_candidates.append((19 + top_bonus + ftr_bonus, lay.part))
            elif bodies >= 1:
                pic_candidates.append((12 + top_bonus + ftr_bonus, lay.part))

        content_choice = max(body_candidates, key=lambda t: t[0])[1] if body_candidates else cover_choice
        picture_choice = max(pic_candidates, key=lambda t: t[0])[1] if pic_candidates else content_choice
        return {"cover": cover_choice, "content": content_choice, "picture": picture_choice}

    @classmethod
    def inspect(cls, path: Path) -> TemplateDescriptor:
        if not path.is_file():
            return TemplateDescriptor(filename=path.name, source_path=None, readable=False, is_potx=False, error="missing file")
        is_potx = path.suffix.lower() == ".potx"
        try:
            with zipfile.ZipFile(path, "r") as zf:
                members = set(zf.namelist())
                if "ppt/presentation.xml" not in members:
                    return TemplateDescriptor(
                        filename=path.name, source_path=path, readable=False, is_potx=is_potx, error="missing ppt/presentation.xml"
                    )
                pres = ET.fromstring(zf.read("ppt/presentation.xml"))
                sld_sz = pres.find("p:sldSz", XML_NS)
                sw = int(sld_sz.attrib.get("cx", str(DEFAULT_SLIDE_W))) if sld_sz is not None else DEFAULT_SLIDE_W
                sh = int(sld_sz.attrib.get("cy", str(DEFAULT_SLIDE_H))) if sld_sz is not None else DEFAULT_SLIDE_H
                stype = sld_sz.attrib.get("type", "") if sld_sz is not None else ""

                nsz = pres.find("p:notesSz", XML_NS)
                nw = int(nsz.attrib.get("cx", "6858000")) if nsz is not None else 6858000
                nh = int(nsz.attrib.get("cy", "9144000")) if nsz is not None else 9144000

                themes = sorted(m for m in members if m.startswith("ppt/theme/") and m.endswith(".xml"))
                theme_part = themes[0] if themes else ""
                theme_blob = zf.read(theme_part) if theme_part else b""
                theme_xml_sha256 = hashlib.sha256(theme_blob).hexdigest() if theme_blob else ""
                t_fonts, t_colors = cls._parse_theme(theme_blob) if theme_blob else ({}, {})

                masters = tuple(sorted(m for m in members if cls._MASTER_RX.match(m)))
                master_xml_sha256 = hashlib.sha256(zf.read(masters[0])).hexdigest() if masters else ""
                master_slots: dict[str, list[PlaceholderSlot]] = {}
                master_clrmaps: dict[str, dict[str, str]] = {}
                for mp in masters:
                    try:
                        mroot = ET.fromstring(zf.read(mp))
                        master_slots[mp] = cls._extract_slots(mroot)
                        cm = mroot.find("p:clrMap", XML_NS)
                        if cm is not None:
                            master_clrmaps[mp] = dict(cm.attrib)
                    except ET.ParseError:
                        master_slots[mp] = []

                layout_names = sorted(
                    (m for m in members if cls._LAYOUT_RX.match(m)),
                    key=lambda name: int(cls._LAYOUT_RX.match(name).group(1)),  # type: ignore[union-attr]
                )
                layouts: list[LayoutDescriptor] = []
                for lp in layout_names:
                    try:
                        lroot = ET.fromstring(zf.read(lp))
                    except ET.ParseError:
                        continue
                    csld = lroot.find("p:cSld", XML_NS)
                    lname = csld.attrib.get("name", "") if csld is not None else ""
                    ltype = lroot.attrib.get("type", "")
                    rels_p = f"ppt/slideLayouts/_rels/{posixpath.basename(lp)}.rels"
                    parent_m = cls.resolve_rel_target(lp, zf.read(rels_p), "/slideMaster") if rels_p in members else None
                    if not parent_m and masters:
                        parent_m = masters[0]
                    mslots = master_slots.get(parent_m or "", [])
                    resolved_slots: list[PlaceholderSlot] = []
                    for slot in cls._extract_slots(lroot):
                        if slot.box is None:
                            fb = cls._master_fallback_box(mslots, slot.ph_type, slot.idx)
                            resolved_slots.append(
                                PlaceholderSlot(slot.ph_type, slot.idx, slot.name, fb, from_master=(fb is not None))
                            )
                        else:
                            resolved_slots.append(slot)
                    layouts.append(LayoutDescriptor(lp, lname, ltype, parent_m or "", tuple(resolved_slots)))

                layouts_t = tuple(layouts)
                rec_map = cls.rank_layouts(layouts_t, sh)
                has_notes_m = any(m.startswith("ppt/notesMasters/") and m.endswith(".xml") for m in members)
                existing_n = sum(1 for m in members if cls._SLIDE_RX.match(m))
                return TemplateDescriptor(
                    filename=path.name,
                    source_path=path,
                    readable=True,
                    is_potx=is_potx,
                    slide_w=sw,
                    slide_h=sh,
                    slide_sz_type=stype,
                    notes_w=nw,
                    notes_h=nh,
                    theme_part=theme_part,
                    theme_xml_sha256=theme_xml_sha256,
                    master_xml_sha256=master_xml_sha256,
                    theme_fonts=t_fonts,
                    theme_colors=t_colors,
                    master_parts=masters,
                    master_color_maps=master_clrmaps,
                    layouts=layouts_t,
                    has_notes_master=has_notes_m,
                    existing_slides=existing_n,
                    recommended=rec_map,
                )
        except Exception as exc:
            return TemplateDescriptor(
                filename=path.name,
                source_path=path,
                readable=False,
                is_potx=is_potx,
                error=f"{type(exc).__name__}: {exc}",
            )

    @classmethod
    def discover_templates(cls, input_dir: Path) -> list[TemplateDescriptor]:
        if not input_dir.is_dir():
            return []
        found = sorted(
            p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".pptx", ".potx"}
        )
        return [cls.inspect(p) for p in found]
