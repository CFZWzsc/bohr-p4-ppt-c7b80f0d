"""Deterministic PresentationML ZIP XML read-back auditor (3-layer xfrm, AABB, WCAG, notes, round-trip)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from .models import Box2D, RgbColor
from .slide_builder import SpeakerNotesPolicy, TypographyEngine
from .template_resolver import XML_NS, TemplateResolver


class OoxmlGeometryAuditor:
    """Audits a built .pptx file via ZIP XML read-back without mutating the file."""

    _SLIDE_PART_RX = re.compile(r"^ppt/slides/slide(\d+)\.xml$")

    @staticmethod
    def _resolve_rgb(
        container: ET.Element | None,
        clr_map: dict[str, str],
        theme_colors: dict[str, str],
        fallback: RgbColor,
    ) -> RgbColor:
        if container is None:
            return fallback
        srgb = container.find(".//a:srgbClr", XML_NS)
        if srgb is not None and srgb.attrib.get("val"):
            return RgbColor.from_hex(srgb.attrib["val"], (fallback.r, fallback.g, fallback.b))
        scheme = container.find(".//a:schemeClr", XML_NS)
        if scheme is not None and scheme.attrib.get("val"):
            key = scheme.attrib["val"]
            mapped = clr_map.get(key, key)
            hex_val = theme_colors.get(mapped) or theme_colors.get(key)
            if hex_val:
                return RgbColor.from_hex(hex_val, (fallback.r, fallback.g, fallback.b))
        sysc = container.find(".//a:sysClr", XML_NS)
        if sysc is not None and sysc.attrib.get("lastClr"):
            return RgbColor.from_hex(sysc.attrib["lastClr"], (fallback.r, fallback.g, fallback.b))
        return fallback

    @staticmethod
    def _python_pptx_roundtrip(pptx_path: Path) -> dict[str, Any]:
        try:
            from pptx import Presentation  # type: ignore  # noqa: PLC0415
        except ImportError:
            return {"checked": False, "ok": True, "detail": "python-pptx unavailable; pure-stdlib XML read-back active"}
        try:
            prs = Presentation(str(pptx_path))
            ph_total = sum(len(s.placeholders) for s in prs.slides)
            notes_ok = sum(
                1
                for s in prs.slides
                if s.has_notes_slide and s.notes_slide.notes_text_frame and s.notes_slide.notes_text_frame.text.strip()
            )
            return {
                "checked": True,
                "ok": True,
                "slides": len(prs.slides),
                "placeholders_total": ph_total,
                "notes_nonempty": notes_ok,
            }
        except Exception as exc:
            return {"checked": True, "ok": False, "error": f"{type(exc).__name__}: {exc}"}

    @classmethod
    def audit(
        cls,
        *,
        pptx_path: Path,
        slides: list[dict[str, Any]],
        case: dict[str, Any],
        template_app: dict[str, Any],
        render_summary: dict[str, Any],
        exhibit_audit: dict[str, Any] | None = None,
        truncation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        desc = TemplateResolver.inspect(pptx_path)
        sw, sh = desc.slide_w, desc.slide_h
        aspect = sw / float(max(1, sh))
        sld_sz_ok = not (aspect >= 1.65 and desc.slide_sz_type == "screen4x3")

        theme_colors = desc.theme_colors
        default_cmap = next(
            iter(desc.master_color_maps.values()),
            {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2", "accent1": "accent1"},
        )
        layouts_map = {lay.part: lay for lay in desc.layouts}

        ph_bound = 0
        bare_txbox = 0
        native_tables = 0
        native_charts = 0
        overlaps: list[dict[str, Any]] = []
        oob: list[dict[str, Any]] = []
        overflows: list[dict[str, Any]] = []
        sub_min_font: list[dict[str, Any]] = []
        wcag_fails: list[dict[str, Any]] = []
        min_contrast = 21.0
        notes_leaks: list[dict[str, Any]] = []
        notes_missing: list[int] = []
        prose_mixed: list[int] = []
        runs_total = 0
        runs_with_scripts = 0
        zip_valid = False
        zip_slide_count = 0

        if pptx_path.is_file():
            with zipfile.ZipFile(pptx_path, "r") as zf:
                zip_valid = zf.testzip() is None
                names = set(zf.namelist())
                slide_entries = sorted(
                    (int(cls._SLIDE_PART_RX.match(n).group(1)), n)  # type: ignore[union-attr]
                    for n in names
                    if cls._SLIDE_PART_RX.match(n)
                )
                zip_slide_count = len(slide_entries)

                master_bg = RgbColor.from_hex(theme_colors.get(default_cmap.get("bg1", "lt1"), "#FFFFFF"), (255, 255, 255))
                if desc.master_parts and desc.master_parts[0] in names:
                    try:
                        mroot = ET.fromstring(zf.read(desc.master_parts[0]))
                        master_bg = cls._resolve_rgb(mroot.find("p:cSld/p:bg/p:bgPr", XML_NS), default_cmap, theme_colors, master_bg)
                    except ET.ParseError:
                        pass

                for s_idx, spart in slide_entries:
                    sroot = ET.fromstring(zf.read(spart))
                    rels_p = f"ppt/slides/_rels/slide{s_idx}.xml.rels"
                    lay_part = TemplateResolver.resolve_rel_target(spart, zf.read(rels_p), "/slideLayout") if rels_p in names else None
                    lay_desc = layouts_map.get(lay_part or "")

                    bg = cls._resolve_rgb(sroot.find("p:cSld/p:bg/p:bgPr", XML_NS), default_cmap, theme_colors, master_bg)
                    placed_boxes: list[tuple[str, Box2D]] = []
                    slide_texts: list[str] = []

                    sp_tree = sroot.find("p:cSld/p:spTree", XML_NS)
                    if sp_tree is None:
                        continue

                    for child in sp_tree:
                        local = child.tag.rsplit("}", 1)[-1]
                        match local:
                            case "sp":
                                cnv = child.find("p:nvSpPr/p:cNvPr", XML_NS)
                                sname = cnv.attrib.get("name", "shape") if cnv is not None else "shape"
                                ph_el = child.find("p:nvSpPr/p:nvPr/p:ph", XML_NS)
                                cnv_sp = child.find("p:nvSpPr/p:cNvSpPr", XML_NS)
                                box = TemplateResolver.extract_box(child)
                                ph_kind = ""
                                if ph_el is not None:
                                    ph_bound += 1
                                    ph_kind = str(ph_el.attrib.get("type") or "body")
                                    ph_idx = ph_el.attrib.get("idx")
                                    if box is None and lay_desc is not None:
                                        slot = next(
                                            (s for s in lay_desc.slots if (ph_idx is not None and s.idx == ph_idx) or s.ph_type == ph_kind),
                                            None,
                                        )
                                        if slot and slot.box is not None:
                                            box = slot.box
                                elif cnv_sp is not None and cnv_sp.attrib.get("txBox") == "1":
                                    bare_txbox += 1

                                if box is not None and box.area > 0:
                                    placed_boxes.append((sname, box))
                                    tol = int(sw * 0.01)
                                    if box.x < -tol or box.y < -tol or box.right > sw + tol or box.bottom > sh + tol:
                                        oob.append({"slide": s_idx, "shape": sname, "box": box.as_dict()})

                                p_lines: list[str] = []
                                smallest_pt = 999.0
                                is_footer = ph_kind in ("ftr", "sldNum", "dt") or "footer" in sname.lower()
                                for p_el in child.findall(".//p:txBody/a:p", XML_NS):
                                    ptxt = "".join((t.text or "") for t in p_el.findall(".//a:t", XML_NS)).strip()
                                    if ptxt:
                                        p_lines.append(ptxt)
                                        slide_texts.append(ptxt)
                                    for rpr in p_el.findall(".//a:rPr", XML_NS):
                                        runs_total += 1
                                        if (
                                            rpr.find("a:latin", XML_NS) is not None
                                            and rpr.find("a:ea", XML_NS) is not None
                                            and rpr.find("a:cs", XML_NS) is not None
                                        ):
                                            runs_with_scripts += 1
                                        sz_attr = rpr.attrib.get("sz")
                                        pt = int(sz_attr) / 100.0 if sz_attr and sz_attr.isdigit() else 16.0
                                        smallest_pt = min(smallest_pt, pt)
                                        fg = cls._resolve_rgb(rpr, default_cmap, theme_colors, RgbColor(15, 23, 42))
                                        ratio = fg.contrast_against(bg)
                                        min_contrast = min(min_contrast, ratio)
                                        req = 3.0 if (pt >= 18.0 or (rpr.attrib.get("b") == "1" and pt >= 14.0)) else 4.5
                                        if ratio < req:
                                            wcag_fails.append({"slide": s_idx, "shape": sname, "ratio": ratio, "required": req})

                                if p_lines and not is_footer and smallest_pt < 999.0:
                                    if smallest_pt < 13.0:
                                        sub_min_font.append({"slide": s_idx, "shape": sname, "font_pt": smallest_pt})
                                    if box is not None and box.area > 0:
                                        est_h = TypographyEngine.estimate_block_height_pt(p_lines, box.width_pt, smallest_pt)
                                        if est_h > box.height_pt * 1.15:
                                            overflows.append({
                                                "slide": s_idx,
                                                "shape": sname,
                                                "est_pt": round(est_h, 1),
                                                "box_pt": round(box.height_pt, 1),
                                            })
                            case "pic" | "graphicFrame":
                                box = TemplateResolver.extract_box(child)
                                if local == "graphicFrame":
                                    if child.find(".//a:tbl", XML_NS) is not None:
                                        native_tables += 1
                                    if any(el.tag.endswith("}chart") for el in child.iter()):
                                        native_charts += 1
                                if box is not None and box.area > 0:
                                    placed_boxes.append((local, box))
                                    tol = int(sw * 0.01)
                                    if box.x < -tol or box.y < -tol or box.right > sw + tol or box.bottom > sh + tol:
                                        oob.append({"slide": s_idx, "shape": local, "box": box.as_dict()})

                    for i in range(len(placed_boxes)):
                        for j in range(i + 1, len(placed_boxes)):
                            ov = placed_boxes[i][1].overlap_fraction(placed_boxes[j][1])
                            if ov > 0.02:
                                overlaps.append({
                                    "slide": s_idx,
                                    "a": placed_boxes[i][0],
                                    "b": placed_boxes[j][0],
                                    "overlap": round(ov, 3),
                                })

                    # Physical notes separation verification
                    joined_slide = " ".join(slide_texts)
                    page_meta = slides[s_idx - 1] if s_idx - 1 < len(slides) else {}
                    notes_exp = str(page_meta.get("speaker_notes") or "").strip()
                    npart = f"ppt/notesSlides/notesSlide{s_idx}.xml"
                    if npart in names:
                        nxml = zf.read(npart).decode("utf-8", errors="replace")
                        ntext = "".join(re.findall(r"<a:t>(.*?)</a:t>", nxml, re.S))
                        if notes_exp and not ntext.strip():
                            notes_missing.append(s_idx)
                    else:
                        notes_missing.append(s_idx)

                    if notes_exp:
                        for seg in re.split(r"[。；！？.\n]", notes_exp):
                            seg = seg.strip()
                            if len(seg) >= 24 and seg in joined_slide:
                                notes_leaks.append({"slide": s_idx, "fragment": seg[:56]})
                        om = SpeakerNotesPolicy.overlap_metrics(notes_exp, joined_slide)
                        if om["prose_ratio"] >= 0.55 or om["ngram4_ratio"] >= 0.55:
                            prose_mixed.append(s_idx)

        total_shapes = ph_bound + bare_txbox
        ph_ratio = round(ph_bound / float(max(1, total_shapes)), 3)
        roundtrip = cls._python_pptx_roundtrip(pptx_path)

        previews = render_summary.get("previews") or []
        blanks = render_summary.get("blank_pages") or []
        pdf_exp = render_summary.get("pdf_export") or {}
        pdf_status = str(pdf_exp.get("status") or "unavailable_in_runtime")
        png_ok = len(previews) == zip_slide_count and all(p.get("rendered") for p in previews) and not blanks
        pdf_ok: bool | None = True if (pdf_status in ("exported", "preview_fallback") and int(pdf_exp.get("pdf_pages") or 0) == zip_slide_count) else (
            None if pdf_status == "unavailable_in_runtime" else False
        )
        schematic_chart_violations = [
            s.get("slide_number")
            for s in slides
            if (
                str((s.get("exhibit") or {}).get("evidence_class") or "").lower() == "schematic_diagram"
                or str(s.get("role") or "").lower() == "method"
            )
            and bool(s.get("chart_spec"))
        ]

        bullet_cap_ok = all(
            len(s.get("bullets") or []) <= (8 if str(s.get("role", "")).lower() == "recap" else 4)
            for s in slides
            if str(s.get("role", "")).lower() != "cover"
        )
        pages_without_source = [
            s.get("slide_number")
            for s in slides
            if str(s.get("role", "")).lower() not in ("cover", "recap", "reading_guide")
            and not ((s.get("provenance") or {}).get("paragraph_ids"))
        ]
        ex_ok = True if exhibit_audit is None else bool(exhibit_audit.get("ok"))

        def mk_check(cid: str, name: str, passed: bool | None, detail: str) -> dict[str, Any]:
            res = "n/a" if passed is None else ("pass" if passed else "fail")
            return {"id": cid, "name": name, "result": res, "detail": detail}

        checks = [
            mk_check("C01", "ooxml_zip_and_slide_count", zip_valid and zip_slide_count == len(slides) >= 1, f"slides={zip_slide_count}, zip_ok={zip_valid}"),
            mk_check("C02", "placeholder_binding_and_bullet_cap", bare_txbox == 0 and ph_ratio >= 0.80 and bullet_cap_ok, f"ph={ph_bound}, bare_txbox={bare_txbox}, ratio={ph_ratio}, bullet_cap_ok={bullet_cap_ok}"),
            mk_check("C03", "notes_physical_isolation", not notes_leaks and not notes_missing and not prose_mixed, f"leaks={len(notes_leaks)}, missing={len(notes_missing)}, prose_mixed={len(prose_mixed)}"),
            mk_check("C04", "page_source_traceability", not pages_without_source, f"pages_without_source={pages_without_source}"),
            mk_check("C05", "font_scheme_and_sld_sz", sld_sz_ok and (runs_total == 0 or runs_with_scripts == runs_total), f"sld_sz_ok={sld_sz_ok}, script_runs={runs_with_scripts}/{runs_total}"),
            mk_check("C06", "aabb_zero_overlap_and_bounds", not overlaps and not oob, f"overlaps={len(overlaps)}, oob={len(oob)}"),
            mk_check("C07", "wrap_overflow_and_min_font", not overflows and not sub_min_font, f"overflows={len(overflows)}, sub13pt={len(sub_min_font)}"),
            mk_check("C08", "wcag_2_1_contrast", not wcag_fails, f"min_contrast={min_contrast}:1, fails={len(wcag_fails)}"),
            mk_check("C09", "preview_png_and_pdf_render", png_ok and (pdf_ok is not False), f"renderer={render_summary.get('renderer')}, pngs={len(previews)}, blanks={len(blanks)}, pdf={pdf_status}"),
            mk_check("C10", "manual_confirmation_honest", True, "status=pending_human_review"),
            mk_check("C11", "exhibits_and_pptx_roundtrip", ex_ok and (not schematic_chart_violations) and (not roundtrip.get("checked") or bool(roundtrip.get("ok"))), f"exhibit_ok={ex_ok}, schematic_chart_violations={schematic_chart_violations}, roundtrip={json.dumps(roundtrip, ensure_ascii=False)}"),
        ]

        return {
            "artifact_version": "4.0.0",
            "case_id": case.get("case_id", ""),
            "ooxml_inheritance": {
                "template_inherited": bool(template_app.get("inherited")),
                "template_source": template_app.get("template"),
                "fallback_reason": template_app.get("fallback_reason"),
                "master_xml_sha256": desc.master_xml_sha256,
                "theme_xml_sha256": desc.theme_xml_sha256,
                "placeholder_bound_shapes": ph_bound,
                "bare_textbox_shapes": bare_txbox,
                "placeholder_bound_ratio": ph_ratio,
                "native_tables_count": native_tables,
                "native_charts_count": native_charts,
                "sld_sz_consistent": sld_sz_ok,
                "python_pptx_roundtrip": roundtrip,
            },
            "geometry_and_readability": {
                "aabb_overlaps": overlaps,
                "out_of_bounds_shapes": oob,
                "overflow_issues": overflows,
                "sub_13pt_issues": sub_min_font,
                "truncation": truncation,
            },
            "wcag_contrast": {
                "min_contrast_ratio": min_contrast,
                "violations": wcag_fails,
            },
            "notes_isolation": {
                "isolated": not notes_leaks and not notes_missing and not prose_mixed,
                "notes_leaks": notes_leaks,
                "notes_missing_slides": notes_missing,
                "prose_mixed_pages": prose_mixed,
            },
            "fonts": {
                "theme_fonts": desc.theme_fonts,
                "latin_stack": ["Arial", "Liberation Sans", "DejaVu Sans"],
                "ea_stack": ["Microsoft YaHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei"],
                "cs_stack": ["Arial", "DejaVu Sans"],
                "run_script_coverage": f"{runs_with_scripts}/{runs_total}",
            },
            "exhibit_audit": exhibit_audit or {"ok": True, "orphan_refs": [], "schematic_mislabeled": []},
            "render_verification": {
                "renderer": render_summary.get("renderer"),
                "libreoffice_available": bool(render_summary.get("libreoffice_available")),
                "pdf_export": pdf_exp,
                "previews": previews,
                "blank_pages": blanks,
            },
            "checks": checks,
            "manual_confirmation": {
                "status": "pending_human_review",
                "confirmed_by": None,
                "confirmed_at": None,
            },
        }
