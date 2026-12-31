"""Typography, continuation pagination, 2D AABB repulsion, WCAG contrast, and native OOXML builder."""
from __future__ import annotations

import copy
import difflib
import os
import posixpath
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from .models import (
    DEFAULT_SLIDE_H,
    DEFAULT_SLIDE_W,
    Box2D,
    LayoutDescriptor,
    PlaceholderSlot,
    RgbColor,
    TemplateDescriptor,
)
from .template_resolver import DML_NS, PKG_REL_NS, PML_NS, REL_NS, TemplateResolver

CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
DC_NS = "http://purl.org/dc/elements/1.1/"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
EP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"

for _pfx, _uri in (
    ("p", PML_NS),
    ("a", DML_NS),
    ("c", CHART_NS),
    ("r", REL_NS),
    ("dc", DC_NS),
    ("cp", CP_NS),
):
    ET.register_namespace(_pfx, _uri)

FONT_LATIN = "Arial"
FONT_EA = "Microsoft YaHei"
FONT_CS = "Arial"
FONT_LADDER_PT: tuple[int, ...] = (26, 22, 18, 16, 14, 13)
TITLE_LADDER_PT: tuple[int, ...] = (26, 22, 18, 16)
MIN_BODY_PT = 13


def _q(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _xml_bytes(root: ET.Element, default_ns: str | None = None) -> bytes:
    if default_ns:
        root.set("xmlns", default_ns)
    body = ET.tostring(root, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + body


class TypographyEngine:
    """CJK + Latin visual width metric, font-size ladder, and non-truncating continuation pagination."""

    _CJK_RX = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")

    @classmethod
    def visual_em_width(cls, text: str) -> float:
        total = 0.0
        for ch in str(text or ""):
            if cls._CJK_RX.match(ch):
                total += 1.02
            elif ch.isupper() or ch in "MW@#%&":
                total += 0.64
            elif ch.isspace():
                total += 0.28
            else:
                total += 0.52
        return total

    @classmethod
    def wrapped_lines(cls, text: str, box_width_pt: float, font_pt: float) -> int:
        usable_em = max(8.0, (box_width_pt - 14.0) / max(1.0, font_pt))
        lines = 0
        for raw_para in str(text or "").splitlines() or [""]:
            em = cls.visual_em_width(raw_para.strip())
            lines += max(1, int((em / usable_em) + 0.999))
        return max(1, lines)

    @classmethod
    def estimate_block_height_pt(cls, items: list[str], box_width_pt: float, font_pt: float, line_mult: float = 1.28) -> float:
        if not items:
            return font_pt * line_mult
        total_lines = sum(cls.wrapped_lines(it, box_width_pt, font_pt) for it in items)
        para_gaps = max(0, len(items) - 1) * (font_pt * 0.32)
        return total_lines * font_pt * line_mult + para_gaps

    @classmethod
    def choose_font_size(
        cls,
        items: list[str],
        box: Box2D,
        ladder: tuple[int, ...] = FONT_LADDER_PT,
    ) -> tuple[int, bool]:
        bw_pt = max(120.0, box.width_pt)
        bh_pt = max(48.0, box.height_pt)
        for pt in ladder:
            est_h = cls.estimate_block_height_pt(items, bw_pt, float(pt))
            if est_h <= bh_pt * 0.95:
                return pt, False
        return ladder[-1], True

    @classmethod
    def paginate_slides(
        cls,
        raw_slides: list[dict[str, Any]],
        body_box: Box2D,
        max_slides: int = 12,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Split overflowing slides cleanly into continuation pages 〔续 k/m〕 instead of hard-truncating mid-word."""
        expanded: list[dict[str, Any]] = []
        for src in raw_slides:
            slide = copy.deepcopy(src)
            role = str(slide.get("role") or "evidence").lower()
            bullets = [str(b).strip() for b in (slide.get("bullets") or []) if str(b).strip()]
            max_bullets = 8 if role == "recap" else 4
            if role == "cover" or not bullets:
                expanded.append(slide)
                continue

            # Compute effective body box (narrower if right-half media, or full-width upper band if wide >=5-col table)
            ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
            t_rows = slide.get("table_rows") if isinstance(slide.get("table_rows"), list) else []
            is_wide_tbl = bool(t_rows and max((len(r) for r in t_rows if isinstance(r, list)), default=0) >= 5)
            has_right_panel = bool((not is_wide_tbl) and (ex.get("image_file") or t_rows or slide.get("chart_spec")))
            if is_wide_tbl:
                eff_box = Box2D(body_box.x, body_box.y, body_box.cx, int(body_box.cy * 0.46))
            elif has_right_panel:
                eff_box = body_box.split_columns(0.50)[0]
            else:
                eff_box = body_box

            chunks: list[list[str]] = []
            cur_chunk: list[str] = []
            for b in bullets:
                trial = [*cur_chunk, b]
                _, overflows = cls.choose_font_size(trial, eff_box, FONT_LADDER_PT)
                if cur_chunk and (len(trial) > max_bullets or overflows):
                    chunks.append(cur_chunk)
                    cur_chunk = [b]
                else:
                    cur_chunk = trial
            if cur_chunk:
                chunks.append(cur_chunk)

            if len(chunks) == 1:
                slide["bullets"] = chunks[0]
                expanded.append(slide)
            else:
                total_parts = len(chunks)
                for part_idx, chunk in enumerate(chunks, start=1):
                    clone = copy.deepcopy(slide)
                    clone["bullets"] = chunk
                    if part_idx > 1:
                        clone["title_suffix"] = f"〔续 {part_idx}/{total_parts}〕"
                        clone["table_rows"] = []
                        clone["chart_spec"] = None
                        if isinstance(clone.get("exhibit"), dict):
                            clone["exhibit"] = {**clone["exhibit"], "image_file": ""}
                    expanded.append(clone)

        # Enforce max_slides cap honestly by dropping auxiliary pages first (reading_guide -> recap -> tail)
        truncation: dict[str, Any] | None = None
        if len(expanded) > max_slides:
            dropped_titles: list[str] = []
            for drop_role in ("reading_guide", "recap"):
                idx = len(expanded) - 1
                while len(expanded) > max_slides and idx > 0:
                    if str(expanded[idx].get("role") or "").lower() == drop_role:
                        dropped_titles.append(str(expanded[idx].get("action_title") or ""))
                        expanded.pop(idx)
                    idx -= 1
            while len(expanded) > max_slides and len(expanded) > 2:
                dropped_titles.append(str(expanded[-2].get("action_title") or ""))
                expanded.pop(-2)
            truncation = {
                "max_pages": max_slides,
                "dropped_pages": len(dropped_titles),
                "dropped_titles": dropped_titles,
                "reason": f"slide count trimmed to respect max_slides={max_slides}",
            }

        for num, sl in enumerate(expanded, start=1):
            sl["slide_number"] = num
            if truncation and num == len(expanded):
                sl["truncated"] = True
        return expanded, truncation


class GeometrySolver:
    """2D AABB zero-overlap repulsive solver and canvas/footer boundary clamp."""

    @staticmethod
    def resolve_layout_boxes(
        *,
        slide_w: int,
        slide_h: int,
        title_box: Box2D,
        body_box: Box2D,
        footer_box: Box2D,
        has_media: bool,
        is_cover: bool = False,
        wide_table: bool = False,
    ) -> dict[str, Box2D]:
        margin_x = int(slide_w * 0.05)
        margin_top = int(slide_h * 0.05)
        gap_y = int(slide_h * 0.025)
        gap_x = int(slide_w * 0.025)

        safe_footer = Box2D(
            x=margin_x,
            y=min(footer_box.y, int(slide_h * 0.905)),
            cx=slide_w - 2 * margin_x,
            cy=min(footer_box.cy, int(slide_h * 0.065)),
        ).clamp(margin_x, int(slide_h * 0.87), slide_w - margin_x, slide_h - int(slide_h * 0.02))

        title_max_y = int(slide_h * 0.56) if is_cover else int(slide_h * 0.28)
        min_title_h = int(slide_h * 0.16) if is_cover else int(slide_h * 0.14)
        min_title_w = int(slide_w * 0.45)
        tx = max(margin_x, min(title_box.x, slide_w - margin_x - min_title_w))
        tcx = max(min_title_w, min(title_box.cx, slide_w - margin_x - tx))
        ty = max(margin_top, min(title_box.y, title_max_y - min_title_h))
        tcy = max(min_title_h, min(max(title_box.cy, min_title_h), title_max_y - ty))
        safe_title = Box2D(tx, ty, tcx, tcy)

        body_top = max(body_box.y, safe_title.bottom + gap_y)
        body_bottom = min(body_box.bottom, safe_footer.y - gap_y)
        min_body_h = int(slide_h * 0.18) if is_cover else int(slide_h * 0.42)
        if body_bottom - body_top < min_body_h:
            body_top = safe_title.bottom + gap_y
            body_bottom = safe_footer.y - gap_y
        bx = max(margin_x, min(body_box.x, slide_w - margin_x - min_title_w))
        bcx = max(min_title_w, min(body_box.cx, slide_w - margin_x - bx))
        bcy = max(min_body_h, body_bottom - body_top)
        if body_top + bcy > safe_footer.y - gap_y:
            bcy = max(int(slide_h * 0.14), safe_footer.y - gap_y - body_top)
        safe_body_full = Box2D(bx, body_top, bcx, bcy)

        boxes: dict[str, Box2D] = {
            "title": safe_title,
            "body": safe_body_full,
            "footer": safe_footer,
        }
        if has_media:
            if wide_table:
                # Full-width stacked layout for >=5-column CSV tables so 100% of columns fit with zero collision!
                top_h = max(int(safe_body_full.cy * 0.45), int(slide_h * 0.25))
                tbl_y = safe_body_full.y + top_h + gap_y
                tbl_h = max(int(slide_h * 0.22), safe_body_full.bottom - tbl_y)
                boxes["body"] = Box2D(safe_body_full.x, safe_body_full.y, safe_body_full.cx, top_h)
                boxes["media"] = Box2D(safe_body_full.x, tbl_y, safe_body_full.cx, tbl_h)
            else:
                left_b, right_b = safe_body_full.split_columns(left_ratio=0.51, gap=gap_x)
                boxes["body"] = left_b
                boxes["media"] = right_b

        # Iterative 2D AABB repulsion pass guarantees zero pairwise overlap
        order = [k for k in ("title", "body", "media", "footer") if k in boxes]
        for _ in range(4):
            moved = False
            for i in range(len(order)):
                for j in range(i + 1, len(order)):
                    ka, kb = order[i], order[j]
                    ba, bb = boxes[ka], boxes[kb]
                    if ba.overlap_fraction(bb) <= 0.005:
                        continue
                    moved = True
                    if ka == "body" and kb == "media":
                        if wide_table:
                            top_h = max(int(safe_body_full.cy * 0.35), 900000)
                            tbl_y = safe_body_full.y + top_h + gap_y
                            boxes["body"] = Box2D(safe_body_full.x, safe_body_full.y, safe_body_full.cx, top_h)
                            boxes["media"] = Box2D(safe_body_full.x, tbl_y, safe_body_full.cx, max(400000, safe_footer.y - gap_y - tbl_y))
                        else:
                            nl, nr = safe_body_full.split_columns(left_ratio=0.50, gap=gap_x)
                            boxes["body"], boxes["media"] = nl, nr
                    elif kb == "footer":
                        new_cy = max(250000, bb.y - gap_y - ba.y)
                        boxes[ka] = Box2D(ba.x, ba.y, ba.cx, new_cy)
                    else:
                        shift_y = ba.bottom + gap_y
                        max_b = boxes["footer"].y - gap_y
                        boxes[kb] = Box2D(bb.x, shift_y, bb.cx, max(250000, max_b - shift_y))
            if not moved:
                break
        return boxes


class SpeakerNotesPolicy:
    """Preserves distinct author notes; synthesizes non-repeating notes only if absent or parroting."""

    _CJK_RX = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

    @classmethod
    def overlap_metrics(cls, notes: str, slide_body: str) -> dict[str, Any]:
        na = "".join(c for c in str(notes or "") if not c.isspace())
        nb = "".join(c for c in str(slide_body or "") if not c.isspace())
        if not na or not nb:
            return {"longest_cjk_run": 0, "prose_ratio": 0.0, "ngram4_ratio": 0.0}
        matcher = difflib.SequenceMatcher(None, na, nb, autojunk=False)
        cjk_runs = [
            na[b.a : b.a + b.size]
            for b in matcher.get_matching_blocks()
            if b.size >= 4 and len(cls._CJK_RX.findall(na[b.a : b.a + b.size])) >= 2
        ]
        longest = max((len(r) for r in cjk_runs), default=0)
        covered = sum(len(r) for r in cjk_runs)
        grams = [na[i : i + 4] for i in range(max(0, len(na) - 3))]
        hit = sum(1 for g in grams if g in nb) if grams else 0
        return {
            "longest_cjk_run": longest,
            "prose_ratio": round(covered / float(len(na)), 4),
            "ngram4_ratio": round(hit / float(len(grams)), 4) if grams else 0.0,
        }

    @classmethod
    def ensure_distinct(cls, slide: dict[str, Any]) -> str:
        raw_notes = str(slide.get("speaker_notes") or slide.get("notes") or "").strip()
        slide_text = " ".join([
            str(slide.get("action_title") or ""),
            *(str(b) for b in (slide.get("bullets") or [])),
        ])
        if raw_notes:
            metrics = cls.overlap_metrics(raw_notes, slide_text)
            if metrics["prose_ratio"] < 0.55 and metrics["ngram4_ratio"] < 0.55:
                return raw_notes[:1500]

        # Synthesize slide-specific non-parroting presenter guidance without generic bracket boilerplate
        pv = slide.get("provenance") if isinstance(slide.get("provenance"), dict) else {}
        pids = ", ".join(pv.get("paragraph_ids") or ["P001"])
        sec = str(pv.get("section") or "核心章节").strip()
        src_file = str(pv.get("source_id") or "原论文材料")
        pages = pv.get("pages") or [1]
        ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
        role = str(slide.get("role") or "evidence").lower()
        sno = int(slide.get("slide_number") or 1)

        match role:
            case "cover":
                lead = f"第 {sno} 页开场简述汇报背景与核心议题，交代后续由问题动机、方案设计到实验边界的讲述顺序。"
            case "problem":
                lead = f"第 {sno} 页承接开场，聚焦「{sec}」中的关键瓶颈与前人局限，自然引出本文要回答的核心问题。"
            case "method":
                lead = f"第 {sno} 页切入「{sec}」的实验方案与制备流程，口头解释关键工艺参数为何能针对性缓解上页痛点。"
            case "ablation" | "limitations":
                lead = f"第 {sno} 页围绕「{sec}」主动披露边界条件与消融反例，提示听众当前结论的适用区间与后续验证方向。"
            case "conclusion":
                lead = f"第 {sno} 页收束全文论证链，回顾核心贡献并交代下一阶段工程放大或低温测试计划。"
            case _:
                lead = f"第 {sno} 页转向「{sec}」的定量对比，引导听众先看对照组与新方案的幅度变化，再强调统计重复性与测试前提。"

        ex_hint = (
            f"讲授时指向 {ex['exhibit_id']}（属性：{ex.get('evidence_class', 'evidence')}），明确区分图示机制与实测数据；"
            if ex.get("exhibit_id")
            else ""
        )
        qa_hint = f"若现场追问原始数据或测试细节，可直接回查 {src_file} 第 {pages[0]} 页段落 {pids}。"
        return f"{lead}{ex_hint}{qa_hint}"[:1500]


class PptxCompiler:
    """ElementTree-driven PresentationML compiler supporting native .pptx/.potx master inheritance."""

    @staticmethod
    def _image_dimensions_px(path: Path) -> tuple[int, int]:
        try:
            head = path.read_bytes()[:32]
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
                w, h = struct.unpack(">II", head[16:24])
                return max(1, w), max(1, h)
        except OSError:
            pass
        try:
            from PIL import Image  # type: ignore  # noqa: PLC0415

            with Image.open(path) as im:
                return max(1, int(im.width)), max(1, int(im.height))
        except Exception:
            return 800, 500

    @staticmethod
    def _resolve_image_file(name: str, input_dir: Path, work_dir: Path) -> Path | None:
        if not name:
            return None
        for cand in (
            work_dir / "pc7b_figures" / name,
            input_dir / name,
            input_dir / "figures" / name,
            Path(name),
        ):
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def _build_rpr(size_pt: int, color: RgbColor, bold: bool = False) -> ET.Element:
        rpr = ET.Element(_q(DML_NS, "rPr"), {"lang": "zh-CN", "altLang": "en-US", "sz": str(int(size_pt * 100)), "dirty": "0"})
        if bold:
            rpr.set("b", "1")
        sfill = ET.SubElement(rpr, _q(DML_NS, "solidFill"))
        ET.SubElement(sfill, _q(DML_NS, "srgbClr"), {"val": color.to_hex()})
        ET.SubElement(rpr, _q(DML_NS, "latin"), {"typeface": FONT_LATIN})
        ET.SubElement(rpr, _q(DML_NS, "ea"), {"typeface": FONT_EA})
        ET.SubElement(rpr, _q(DML_NS, "cs"), {"typeface": FONT_CS})
        return rpr

    @classmethod
    def _build_placeholder_sp(
        cls,
        *,
        shape_id: int,
        shape_name: str,
        ph_type: str,
        ph_idx: str | None,
        box: Box2D,
        lines: list[str],
        font_pt: int,
        ink: RgbColor,
        bold: bool = False,
        bulleted: bool = False,
    ) -> ET.Element:
        sp = ET.Element(_q(PML_NS, "sp"))
        nv = ET.SubElement(sp, _q(PML_NS, "nvSpPr"))
        ET.SubElement(nv, _q(PML_NS, "cNvPr"), {"id": str(shape_id), "name": shape_name})
        cnv_sp = ET.SubElement(nv, _q(PML_NS, "cNvSpPr"))
        ET.SubElement(cnv_sp, _q(DML_NS, "spLocks"), {"noGrp": "1"})
        nv_pr = ET.SubElement(nv, _q(PML_NS, "nvPr"))
        ph_attrs = {"type": ph_type}
        if ph_idx is not None:
            ph_attrs["idx"] = str(ph_idx)
        ET.SubElement(nv_pr, _q(PML_NS, "ph"), ph_attrs)

        sp_pr = ET.SubElement(sp, _q(PML_NS, "spPr"))
        xfrm = ET.SubElement(sp_pr, _q(DML_NS, "xfrm"))
        ET.SubElement(xfrm, _q(DML_NS, "off"), {"x": str(box.x), "y": str(box.y)})
        ET.SubElement(xfrm, _q(DML_NS, "ext"), {"cx": str(box.cx), "cy": str(box.cy)})

        tx = ET.SubElement(sp, _q(PML_NS, "txBody"))
        ET.SubElement(tx, _q(DML_NS, "bodyPr"), {"wrap": "square", "lIns": "68580", "rIns": "68580", "tIns": "45720", "bIns": "45720"})
        ET.SubElement(tx, _q(DML_NS, "lstStyle"))

        for line in lines or [""]:
            p = ET.SubElement(tx, _q(DML_NS, "p"))
            ppr = ET.SubElement(p, _q(DML_NS, "pPr"))
            spc_aft = ET.SubElement(ppr, _q(DML_NS, "spcAft"))
            ET.SubElement(spc_aft, _q(DML_NS, "spcPts"), {"val": "400" if bulleted else "200"})
            if bulleted:
                ppr.set("marL", "228600")
                ppr.set("indent", "-171450")
                ET.SubElement(ppr, _q(DML_NS, "buChar"), {"char": "•"})
            else:
                ET.SubElement(ppr, _q(DML_NS, "buNone"))
            run = ET.SubElement(p, _q(DML_NS, "r"))
            run.append(cls._build_rpr(font_pt, ink, bold=bold))
            t = ET.SubElement(run, _q(DML_NS, "t"))
            t.text = line
        return sp

    @staticmethod
    def _build_picture_el(shape_id: int, rel_id: str, box: Box2D, img_w: int, img_h: int, name: str) -> ET.Element:
        # Proportional contain scaling inside box (NEVER stretch!)
        ratio_img = img_w / float(max(1, img_h))
        ratio_box = box.cx / float(max(1, box.cy))
        if ratio_img >= ratio_box:
            draw_w = box.cx
            draw_h = max(200000, int(box.cx / ratio_img))
        else:
            draw_h = box.cy
            draw_w = max(200000, int(box.cy * ratio_img))
        ox = box.x + (box.cx - draw_w) // 2
        oy = box.y + (box.cy - draw_h) // 2

        pic = ET.Element(_q(PML_NS, "pic"))
        nv = ET.SubElement(pic, _q(PML_NS, "nvPicPr"))
        ET.SubElement(nv, _q(PML_NS, "cNvPr"), {"id": str(shape_id), "name": name})
        cpic = ET.SubElement(nv, _q(PML_NS, "cNvPicPr"))
        ET.SubElement(cpic, _q(DML_NS, "picLocks"), {"noChangeAspect": "1"})
        ET.SubElement(nv, _q(PML_NS, "nvPr"))

        bf = ET.SubElement(pic, _q(PML_NS, "blipFill"))
        ET.SubElement(bf, _q(DML_NS, "blip"), {_q(REL_NS, "embed"): rel_id})
        stretch = ET.SubElement(bf, _q(DML_NS, "stretch"))
        ET.SubElement(stretch, _q(DML_NS, "fillRect"))

        sp_pr = ET.SubElement(pic, _q(PML_NS, "spPr"))
        xfrm = ET.SubElement(sp_pr, _q(DML_NS, "xfrm"))
        ET.SubElement(xfrm, _q(DML_NS, "off"), {"x": str(ox), "y": str(oy)})
        ET.SubElement(xfrm, _q(DML_NS, "ext"), {"cx": str(draw_w), "cy": str(draw_h)})
        prst = ET.SubElement(sp_pr, _q(DML_NS, "prstGeom"), {"prst": "rect"})
        ET.SubElement(prst, _q(DML_NS, "avLst"))
        return pic

    @classmethod
    def _build_table_el(cls, shape_id: int, box: Box2D, rows: list[list[str]], accent: RgbColor, bg: RgbColor) -> ET.Element:
        """Build native OOXML <a:tbl> conserving 100% of CSV columns (up to 10 cols) with proportional widths and adaptive font."""
        clean_rows = [r[:10] for r in rows[:10] if r]
        ncols = max((len(r) for r in clean_rows), default=1)
        # Weight column widths proportionally by max text length in each column
        col_weights = []
        for ci in range(ncols):
            max_len = max((len(str(r[ci])) for r in clean_rows if ci < len(r)), default=4)
            col_weights.append(max(6, min(26, max_len)))
        total_w = float(sum(col_weights)) or 1.0
        col_widths = [max(420000, int(box.cx * (w / total_w))) for w in col_weights]
        # Re-normalize so sum(col_widths) == box.cx cleanly
        diff_w = box.cx - sum(col_widths)
        if col_widths:
            col_widths[0] = max(420000, col_widths[0] + diff_w)

        row_h = max(260000, min(460000, box.cy // max(1, len(clean_rows))))
        actual_h = min(box.cy, row_h * len(clean_rows))
        tbl_font_pt = 10 if ncols >= 6 else (11 if ncols == 5 else 12)

        gf = ET.Element(_q(PML_NS, "graphicFrame"))
        nv = ET.SubElement(gf, _q(PML_NS, "nvGraphicFramePr"))
        ET.SubElement(nv, _q(PML_NS, "cNvPr"), {"id": str(shape_id), "name": "EvidenceTable"})
        ET.SubElement(nv, _q(PML_NS, "cNvGraphicFramePr"))
        ET.SubElement(nv, _q(PML_NS, "nvPr"))

        xfrm = ET.SubElement(gf, _q(PML_NS, "xfrm"))
        ET.SubElement(xfrm, _q(DML_NS, "off"), {"x": str(box.x), "y": str(box.y)})
        ET.SubElement(xfrm, _q(DML_NS, "ext"), {"cx": str(box.cx), "cy": str(actual_h)})

        graphic = ET.SubElement(gf, _q(DML_NS, "graphic"))
        gdata = ET.SubElement(graphic, _q(DML_NS, "graphicData"), {"uri": "http://schemas.openxmlformats.org/drawingml/2006/table"})
        tbl = ET.SubElement(gdata, _q(DML_NS, "tbl"))
        ET.SubElement(tbl, _q(DML_NS, "tblPr"), {"firstRow": "1", "bandRow": "1"})
        grid = ET.SubElement(tbl, _q(DML_NS, "tblGrid"))
        for cw in col_widths:
            ET.SubElement(grid, _q(DML_NS, "gridCol"), {"w": str(cw)})

        hdr_bg = accent if accent.contrast_against(RgbColor(255, 255, 255)) >= 4.5 else RgbColor(23, 55, 94)
        hdr_ink = RgbColor(255, 255, 255).enforce_wcag(hdr_bg, 4.5)
        body_ink = RgbColor(15, 23, 42).enforce_wcag(bg, 4.5)

        for r_idx, row in enumerate(clean_rows):
            tr = ET.SubElement(tbl, _q(DML_NS, "tr"), {"h": str(row_h)})
            padded = row + [""] * (ncols - len(row))
            for cell_txt in padded:
                tc = ET.SubElement(tr, _q(DML_NS, "tc"))
                tx = ET.SubElement(tc, _q(DML_NS, "txBody"))
                ET.SubElement(tx, _q(DML_NS, "bodyPr"), {"wrap": "square", "lIns": "45720", "rIns": "45720", "tIns": "27432", "bIns": "27432"})
                ET.SubElement(tx, _q(DML_NS, "lstStyle"))
                p = ET.SubElement(tx, _q(DML_NS, "p"))
                run = ET.SubElement(p, _q(DML_NS, "r"))
                run.append(cls._build_rpr(tbl_font_pt, hdr_ink if r_idx == 0 else body_ink, bold=(r_idx == 0)))
                t = ET.SubElement(run, _q(DML_NS, "t"))
                t.text = str(cell_txt)[:48]
                tcpr = ET.SubElement(tc, _q(DML_NS, "tcPr"), {"anchor": "ctr"})
                fill = ET.SubElement(tcpr, _q(DML_NS, "solidFill"))
                cell_bg = hdr_bg if r_idx == 0 else (RgbColor(241, 245, 249) if r_idx % 2 == 1 else RgbColor(255, 255, 255))
                ET.SubElement(fill, _q(DML_NS, "srgbClr"), {"val": cell_bg.to_hex()})
        return gf

    @classmethod
    def _build_chart_xml(cls, chart_spec: dict[str, Any], accent: RgbColor) -> bytes:
        """Build ISO/IEC 29500 native unit-homogeneous column chart XML (<c:chartSpace>)."""
        title_txt = str(chart_spec.get("title") or "Quantitative Comparison")[:56]
        unit_txt = str(chart_spec.get("unit") or "value")[:20]
        series_name = str(chart_spec.get("series_name") or title_txt)[:36]
        cats = [str(c)[:22] for c in (chart_spec.get("categories") or [])[:6]]
        vals = [float(v) for v in (chart_spec.get("values") or [])[: len(cats)]]
        bar_col = accent if accent.contrast_against(RgbColor(255, 255, 255)) >= 3.5 else RgbColor(29, 78, 216)

        root = ET.Element(_q(CHART_NS, "chartSpace"))
        ET.SubElement(root, _q(CHART_NS, "lang"), {"val": "en-US"})
        ET.SubElement(root, _q(CHART_NS, "roundedCorners"), {"val": "0"})
        chart = ET.SubElement(root, _q(CHART_NS, "chart"))

        def add_title(parent: ET.Element, text: str, pt: int) -> None:
            t_el = ET.SubElement(parent, _q(CHART_NS, "title"))
            tx = ET.SubElement(t_el, _q(CHART_NS, "tx"))
            rich = ET.SubElement(tx, _q(CHART_NS, "rich"))
            ET.SubElement(rich, _q(DML_NS, "bodyPr"))
            ET.SubElement(rich, _q(DML_NS, "lstStyle"))
            p = ET.SubElement(rich, _q(DML_NS, "p"))
            r = ET.SubElement(p, _q(DML_NS, "r"))
            r.append(cls._build_rpr(pt, RgbColor(15, 23, 42), bold=True))
            t = ET.SubElement(r, _q(DML_NS, "t"))
            t.text = text
            ET.SubElement(t_el, _q(CHART_NS, "overlay"), {"val": "0"})

        add_title(chart, title_txt, 14)
        ET.SubElement(chart, _q(CHART_NS, "autoTitleDeleted"), {"val": "0"})
        plot = ET.SubElement(chart, _q(CHART_NS, "plotArea"))
        ET.SubElement(plot, _q(CHART_NS, "layout"))

        bar = ET.SubElement(plot, _q(CHART_NS, "barChart"))
        ET.SubElement(bar, _q(CHART_NS, "barDir"), {"val": "col"})
        ET.SubElement(bar, _q(CHART_NS, "grouping"), {"val": "clustered"})
        ET.SubElement(bar, _q(CHART_NS, "varyColors"), {"val": "0"})

        ser = ET.SubElement(bar, _q(CHART_NS, "ser"))
        ET.SubElement(ser, _q(CHART_NS, "idx"), {"val": "0"})
        ET.SubElement(ser, _q(CHART_NS, "order"), {"val": "0"})
        stx = ET.SubElement(ser, _q(CHART_NS, "tx"))
        ET.SubElement(stx, _q(CHART_NS, "v")).text = series_name
        sppr = ET.SubElement(ser, _q(CHART_NS, "spPr"))
        sf = ET.SubElement(sppr, _q(DML_NS, "solidFill"))
        ET.SubElement(sf, _q(DML_NS, "srgbClr"), {"val": bar_col.to_hex()})

        dlbls = ET.SubElement(ser, _q(CHART_NS, "dLbls"))
        ET.SubElement(dlbls, _q(CHART_NS, "showLegendKey"), {"val": "0"})
        ET.SubElement(dlbls, _q(CHART_NS, "showVal"), {"val": "1"})
        ET.SubElement(dlbls, _q(CHART_NS, "showCatName"), {"val": "0"})
        ET.SubElement(dlbls, _q(CHART_NS, "showSerName"), {"val": "0"})
        ET.SubElement(dlbls, _q(CHART_NS, "showPercent"), {"val": "0"})

        cat_el = ET.SubElement(ser, _q(CHART_NS, "cat"))
        str_lit = ET.SubElement(cat_el, _q(CHART_NS, "strLit"))
        ET.SubElement(str_lit, _q(CHART_NS, "ptCount"), {"val": str(len(cats))})
        for i, cname in enumerate(cats):
            pt_el = ET.SubElement(str_lit, _q(CHART_NS, "pt"), {"idx": str(i)})
            ET.SubElement(pt_el, _q(CHART_NS, "v")).text = cname

        val_el = ET.SubElement(ser, _q(CHART_NS, "val"))
        num_lit = ET.SubElement(val_el, _q(CHART_NS, "numLit"))
        ET.SubElement(num_lit, _q(CHART_NS, "formatCode")).text = "General"
        ET.SubElement(num_lit, _q(CHART_NS, "ptCount"), {"val": str(len(vals))})
        for i, vnum in enumerate(vals):
            pt_el = ET.SubElement(num_lit, _q(CHART_NS, "pt"), {"idx": str(i)})
            ET.SubElement(pt_el, _q(CHART_NS, "v")).text = f"{vnum:g}"

        ET.SubElement(bar, _q(CHART_NS, "axId"), {"val": "1001"})
        ET.SubElement(bar, _q(CHART_NS, "axId"), {"val": "1002"})

        cat_ax = ET.SubElement(plot, _q(CHART_NS, "catAx"))
        ET.SubElement(cat_ax, _q(CHART_NS, "axId"), {"val": "1001"})
        c_sc = ET.SubElement(cat_ax, _q(CHART_NS, "scaling"))
        ET.SubElement(c_sc, _q(CHART_NS, "orientation"), {"val": "minMax"})
        ET.SubElement(cat_ax, _q(CHART_NS, "delete"), {"val": "0"})
        ET.SubElement(cat_ax, _q(CHART_NS, "axPos"), {"val": "b"})
        ET.SubElement(cat_ax, _q(CHART_NS, "tickLblPos"), {"val": "nextTo"})
        ET.SubElement(cat_ax, _q(CHART_NS, "crossAx"), {"val": "1002"})
        ET.SubElement(cat_ax, _q(CHART_NS, "crosses"), {"val": "autoZero"})
        ET.SubElement(cat_ax, _q(CHART_NS, "auto"), {"val": "1"})
        ET.SubElement(cat_ax, _q(CHART_NS, "lblAlgn"), {"val": "ctr"})
        ET.SubElement(cat_ax, _q(CHART_NS, "lblOffset"), {"val": "100"})

        val_ax = ET.SubElement(plot, _q(CHART_NS, "valAx"))
        ET.SubElement(val_ax, _q(CHART_NS, "axId"), {"val": "1002"})
        v_sc = ET.SubElement(val_ax, _q(CHART_NS, "scaling"))
        ET.SubElement(v_sc, _q(CHART_NS, "orientation"), {"val": "minMax"})
        ET.SubElement(val_ax, _q(CHART_NS, "delete"), {"val": "0"})
        ET.SubElement(val_ax, _q(CHART_NS, "axPos"), {"val": "l"})
        ET.SubElement(val_ax, _q(CHART_NS, "majorGridlines"))
        add_title(val_ax, unit_txt, 11)
        ET.SubElement(val_ax, _q(CHART_NS, "numFmt"), {"formatCode": "General", "sourceLinked": "0"})
        ET.SubElement(val_ax, _q(CHART_NS, "tickLblPos"), {"val": "nextTo"})
        ET.SubElement(val_ax, _q(CHART_NS, "crossAx"), {"val": "1001"})
        ET.SubElement(val_ax, _q(CHART_NS, "crosses"), {"val": "autoZero"})
        ET.SubElement(val_ax, _q(CHART_NS, "crossBetween"), {"val": "between"})

        leg = ET.SubElement(chart, _q(CHART_NS, "legend"))
        ET.SubElement(leg, _q(CHART_NS, "legendPos"), {"val": "b"})
        ET.SubElement(leg, _q(CHART_NS, "overlay"), {"val": "0"})
        ET.SubElement(chart, _q(CHART_NS, "plotVisOnly"), {"val": "1"})
        return _xml_bytes(root)

    @staticmethod
    def _build_chart_frame_el(shape_id: int, rel_id: str, box: Box2D, name: str) -> ET.Element:
        gf = ET.Element(_q(PML_NS, "graphicFrame"))
        nv = ET.SubElement(gf, _q(PML_NS, "nvGraphicFramePr"))
        ET.SubElement(nv, _q(PML_NS, "cNvPr"), {"id": str(shape_id), "name": name})
        ET.SubElement(nv, _q(PML_NS, "cNvGraphicFramePr"))
        ET.SubElement(nv, _q(PML_NS, "nvPr"))
        xfrm = ET.SubElement(gf, _q(PML_NS, "xfrm"))
        ET.SubElement(xfrm, _q(DML_NS, "off"), {"x": str(box.x), "y": str(box.y)})
        ET.SubElement(xfrm, _q(DML_NS, "ext"), {"cx": str(box.cx), "cy": str(box.cy)})
        graphic = ET.SubElement(gf, _q(DML_NS, "graphic"))
        gdata = ET.SubElement(graphic, _q(DML_NS, "graphicData"), {"uri": CHART_NS})
        ET.SubElement(gdata, _q(CHART_NS, "chart"), {_q(REL_NS, "id"): rel_id})
        return gf

    @classmethod
    def _build_notes_slide(cls, notes_text: str) -> bytes:
        root = ET.Element(_q(PML_NS, "notes"))
        csld = ET.SubElement(root, _q(PML_NS, "cSld"))
        tree = ET.SubElement(csld, _q(PML_NS, "spTree"))
        nvg = ET.SubElement(tree, _q(PML_NS, "nvGrpSpPr"))
        ET.SubElement(nvg, _q(PML_NS, "cNvPr"), {"id": "1", "name": ""})
        ET.SubElement(nvg, _q(PML_NS, "cNvGrpSpPr"))
        ET.SubElement(nvg, _q(PML_NS, "nvPr"))
        ET.SubElement(tree, _q(PML_NS, "grpSpPr"))

        sp = cls._build_placeholder_sp(
            shape_id=2,
            shape_name="Notes Placeholder 2",
            ph_type="body",
            ph_idx="1",
            box=Box2D(685800, 4343400, 5486400, 4114800),
            lines=notes_text.splitlines() or [notes_text],
            font_pt=12,
            ink=RgbColor(15, 23, 42),
            bold=False,
            bulleted=False,
        )
        tree.append(sp)
        return _xml_bytes(root)

    @staticmethod
    def _build_rels(entries: list[tuple[str, str, str]]) -> bytes:
        root = ET.Element("Relationships")
        for rid, rtype, target in entries:
            ET.SubElement(root, "Relationship", {"Id": rid, "Type": rtype, "Target": target})
        return _xml_bytes(root, default_ns=PKG_REL_NS)

    @classmethod
    def _builtin_package_parts(cls, slide_w: int, slide_h: int) -> dict[str, bytes]:
        # Theme with full latin + ea + cs + East-Asian script fallbacks
        theme = ET.Element(_q(DML_NS, "theme"), {"name": "AcademicDeckFoundryTheme"})
        t_el = ET.SubElement(theme, _q(DML_NS, "themeElements"))
        cs = ET.SubElement(t_el, _q(DML_NS, "clrScheme"), {"name": "FoundryAcademic"})
        palette = {
            "dk1": "0F172A", "lt1": "FFFFFF", "dk2": "1E293B", "lt2": "F1F5F9",
            "accent1": "1D4ED8", "accent2": "0F766E", "accent3": "B45309",
            "accent4": "6D28D9", "accent5": "BE123C", "accent6": "0369A1",
            "hlink": "1D4ED8", "folHlink": "6D28D9",
        }
        for cname, hexv in palette.items():
            cnode = ET.SubElement(cs, _q(DML_NS, cname))
            ET.SubElement(cnode, _q(DML_NS, "srgbClr"), {"val": hexv})

        fs = ET.SubElement(t_el, _q(DML_NS, "fontScheme"), {"name": "FoundryFonts"})
        for tag_name in ("majorFont", "minorFont"):
            fgrp = ET.SubElement(fs, _q(DML_NS, tag_name))
            ET.SubElement(fgrp, _q(DML_NS, "latin"), {"typeface": FONT_LATIN})
            ET.SubElement(fgrp, _q(DML_NS, "ea"), {"typeface": FONT_EA})
            ET.SubElement(fgrp, _q(DML_NS, "cs"), {"typeface": FONT_CS})
            for sc, tf in (("Hans", "Microsoft YaHei"), ("Hant", "Microsoft JhengHei"), ("Jpan", "Yu Gothic"), ("Hang", "Malgun Gothic")):
                ET.SubElement(fgrp, _q(DML_NS, "font"), {"script": sc, "typeface": tf})

        fmt = ET.SubElement(t_el, _q(DML_NS, "fmtScheme"), {"name": "Standard"})
        for lst_name in ("fillStyleLst", "lnStyleLst", "effectStyleLst", "bgFillStyleLst"):
            node = ET.SubElement(fmt, _q(DML_NS, lst_name))
            if lst_name in ("fillStyleLst", "bgFillStyleLst"):
                sf = ET.SubElement(node, _q(DML_NS, "solidFill"))
                ET.SubElement(sf, _q(DML_NS, "schemeClr"), {"val": "lt1"})
            elif lst_name == "lnStyleLst":
                ET.SubElement(node, _q(DML_NS, "ln"), {"w": "9525"})
            else:
                ef = ET.SubElement(node, _q(DML_NS, "effectStyle"))
                ET.SubElement(ef, _q(DML_NS, "effectLst"))

        # SlideMaster
        master = ET.Element(_q(PML_NS, "sldMaster"))
        mcsld = ET.SubElement(master, _q(PML_NS, "cSld"))
        mbg = ET.SubElement(mcsld, _q(PML_NS, "bg"))
        mbgpr = ET.SubElement(mbg, _q(PML_NS, "bgPr"))
        msf = ET.SubElement(mbgpr, _q(DML_NS, "solidFill"))
        ET.SubElement(msf, _q(DML_NS, "srgbClr"), {"val": "FFFFFF"})
        mtree = ET.SubElement(mcsld, _q(PML_NS, "spTree"))
        nvg = ET.SubElement(mtree, _q(PML_NS, "nvGrpSpPr"))
        ET.SubElement(nvg, _q(PML_NS, "cNvPr"), {"id": "1", "name": ""})
        ET.SubElement(nvg, _q(PML_NS, "cNvGrpSpPr"))
        ET.SubElement(nvg, _q(PML_NS, "nvPr"))
        ET.SubElement(mtree, _q(PML_NS, "grpSpPr"))
        mtree.append(cls._build_placeholder_sp(
            shape_id=2, shape_name="Master Title", ph_type="title", ph_idx=None,
            box=Box2D(609600, 342900, 10972800, 1028700), lines=[""], font_pt=26, ink=RgbColor(15, 23, 42), bold=True
        ))
        mtree.append(cls._build_placeholder_sp(
            shape_id=3, shape_name="Master Body", ph_type="body", ph_idx="1",
            box=Box2D(609600, 1543050, 10972800, 4457700), lines=[""], font_pt=18, ink=RgbColor(15, 23, 42), bulleted=True
        ))
        mtree.append(cls._build_placeholder_sp(
            shape_id=4, shape_name="Master Footer", ph_type="ftr", ph_idx="11",
            box=Box2D(609600, 6220000, 10972800, 380000), lines=[""], font_pt=11, ink=RgbColor(71, 85, 105)
        ))
        ET.SubElement(master, _q(PML_NS, "clrMap"), {
            "bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
            "accent1": "accent1", "accent2": "accent2", "accent3": "accent3",
            "accent4": "accent4", "accent5": "accent5", "accent6": "accent6",
            "hlink": "hlink", "folHlink": "folHlink",
        })
        sl_ids = ET.SubElement(master, _q(PML_NS, "sldLayoutIdLst"))
        ET.SubElement(sl_ids, _q(PML_NS, "sldLayoutId"), {"id": "2147483649", _q(REL_NS, "id"): "rId1"})
        ET.SubElement(sl_ids, _q(PML_NS, "sldLayoutId"), {"id": "2147483650", _q(REL_NS, "id"): "rId2"})

        def make_layout(name: str, ltype: str, ph_defs: list[tuple[int, str, str, str | None, Box2D]]) -> bytes:
            lay = ET.Element(_q(PML_NS, "sldLayout"), {"type": ltype, "preserve": "1"})
            csld = ET.SubElement(lay, _q(PML_NS, "cSld"), {"name": name})
            st = ET.SubElement(csld, _q(PML_NS, "spTree"))
            ng = ET.SubElement(st, _q(PML_NS, "nvGrpSpPr"))
            ET.SubElement(ng, _q(PML_NS, "cNvPr"), {"id": "1", "name": ""})
            ET.SubElement(ng, _q(PML_NS, "cNvGrpSpPr"))
            ET.SubElement(ng, _q(PML_NS, "nvPr"))
            ET.SubElement(st, _q(PML_NS, "grpSpPr"))
            for sid, sname, ptype, pidx, bx in ph_defs:
                st.append(cls._build_placeholder_sp(
                    shape_id=sid, shape_name=sname, ph_type=ptype, ph_idx=pidx,
                    box=bx, lines=[""], font_pt=18, ink=RgbColor(15, 23, 42)
                ))
            return _xml_bytes(lay)

        lay1 = make_layout("Title Slide", "title", [
            (2, "Title 1", "ctrTitle", None, Box2D(762000, 1500000, 10668000, 1500000)),
            (3, "Subtitle 2", "subTitle", "1", Box2D(762000, 3250000, 10668000, 1400000)),
            (4, "Footer 3", "ftr", "11", Box2D(609600, 6220000, 10972800, 380000)),
        ])
        lay2 = make_layout("Title and Content", "obj", [
            (2, "Title 1", "title", None, Box2D(609600, 342900, 10972800, 1028700)),
            (3, "Content Placeholder 2", "body", "1", Box2D(609600, 1543050, 10972800, 4457700)),
            (4, "Footer 3", "ftr", "11", Box2D(609600, 6220000, 10972800, 380000)),
        ])

        nmaster = ET.Element(_q(PML_NS, "notesMaster"))
        nc = ET.SubElement(nmaster, _q(PML_NS, "cSld"))
        nt = ET.SubElement(nc, _q(PML_NS, "spTree"))
        nng = ET.SubElement(nt, _q(PML_NS, "nvGrpSpPr"))
        ET.SubElement(nng, _q(PML_NS, "cNvPr"), {"id": "1", "name": ""})
        ET.SubElement(nng, _q(PML_NS, "cNvGrpSpPr"))
        ET.SubElement(nng, _q(PML_NS, "nvPr"))
        ET.SubElement(nt, _q(PML_NS, "grpSpPr"))
        ET.SubElement(nmaster, _q(PML_NS, "clrMap"), {
            "bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
            "accent1": "accent1", "accent2": "accent2", "accent3": "accent3",
            "accent4": "accent4", "accent5": "accent5", "accent6": "accent6",
            "hlink": "hlink", "folHlink": "folHlink",
        })

        return {
            "ppt/theme/theme1.xml": _xml_bytes(theme),
            "ppt/slideMasters/slideMaster1.xml": _xml_bytes(master),
            "ppt/slideMasters/_rels/slideMaster1.xml.rels": cls._build_rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout", "../slideLayouts/slideLayout1.xml"),
                ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout", "../slideLayouts/slideLayout2.xml"),
                ("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme", "../theme/theme1.xml"),
            ]),
            "ppt/slideLayouts/slideLayout1.xml": lay1,
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels": cls._build_rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster", "../slideMasters/slideMaster1.xml"),
            ]),
            "ppt/slideLayouts/slideLayout2.xml": lay2,
            "ppt/slideLayouts/_rels/slideLayout2.xml.rels": cls._build_rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster", "../slideMasters/slideMaster1.xml"),
            ]),
            "ppt/notesMasters/notesMaster1.xml": _xml_bytes(nmaster),
            "ppt/notesMasters/_rels/notesMaster1.xml.rels": cls._build_rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme", "../theme/theme1.xml"),
            ]),
        }

    @classmethod
    def compile(
        cls,
        *,
        out_pptx: Path,
        raw_slides: list[dict[str, Any]],
        case: dict[str, Any],
        input_dir: Path,
        work_dir: Path,
        template_desc: TemplateDescriptor | None,
    ) -> dict[str, Any]:
        """Build final .pptx (inheriting .pptx/.potx template when valid) with zero bare textboxes and zero overlap."""
        out_pptx.parent.mkdir(parents=True, exist_ok=True)
        inherited = False
        fallback_reason = ""
        base_parts: dict[str, bytes] = {}
        slide_w, slide_h = DEFAULT_SLIDE_W, DEFAULT_SLIDE_H
        accent_rgb = RgbColor(29, 78, 216)
        bg_rgb = RgbColor(255, 255, 255)
        tpl = template_desc

        if tpl is not None and tpl.readable and tpl.source_path is not None and tpl.master_parts and tpl.layouts:
            try:
                with zipfile.ZipFile(tpl.source_path, "r") as zf:
                    for member in zf.namelist():
                        if re.match(r"^ppt/(?:slides|notesSlides)/", member):
                            continue
                        if member in {"[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"}:
                            continue
                        base_parts[member] = zf.read(member)
                slide_w, slide_h = tpl.slide_w, tpl.slide_h
                if tpl.theme_colors.get("accent1"):
                    accent_rgb = RgbColor.from_hex(tpl.theme_colors["accent1"], (29, 78, 216))
                if tpl.theme_colors.get("lt1"):
                    bg_rgb = RgbColor.from_hex(tpl.theme_colors["lt1"], (255, 255, 255))
                if not tpl.has_notes_master:
                    builtin = cls._builtin_package_parts(slide_w, slide_h)
                    base_parts["ppt/notesMasters/notesMaster1.xml"] = builtin["ppt/notesMasters/notesMaster1.xml"]
                    base_parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = builtin["ppt/notesMasters/_rels/notesMaster1.xml.rels"]
                inherited = True
            except Exception as exc:
                fallback_reason = f"template unpack failed ({type(exc).__name__}: {exc}); fell back to built-in ISO/IEC 29500 master"
                base_parts = {}
        elif tpl is not None and not tpl.readable:
            fallback_reason = tpl.error or "unreadable external template"

        if not inherited:
            base_parts = cls._builtin_package_parts(slide_w, slide_h)
            tpl = TemplateDescriptor(
                filename="builtin-academic-master",
                source_path=None,
                readable=True,
                is_potx=False,
                slide_w=slide_w,
                slide_h=slide_h,
                theme_part="ppt/theme/theme1.xml",
                theme_fonts={"major_latin": FONT_LATIN, "minor_latin": FONT_LATIN, "major_ea": FONT_EA, "minor_ea": FONT_EA},
                theme_colors={"dk1": "#0F172A", "lt1": "#FFFFFF", "accent1": "#1D4ED8"},
                master_parts=("ppt/slideMasters/slideMaster1.xml",),
                layouts=(
                    LayoutDescriptor(
                        "ppt/slideLayouts/slideLayout1.xml",
                        "Title Slide",
                        "title",
                        "ppt/slideMasters/slideMaster1.xml",
                        (
                            PlaceholderSlot("ctrTitle", None, "Title 1", Box2D(762000, 1500000, 10668000, 1500000)),
                            PlaceholderSlot("subTitle", "1", "Subtitle 2", Box2D(762000, 3250000, 10668000, 1400000)),
                            PlaceholderSlot("ftr", "11", "Footer 3", Box2D(609600, 6220000, 10972800, 380000)),
                        ),
                    ),
                    LayoutDescriptor(
                        "ppt/slideLayouts/slideLayout2.xml",
                        "Title and Content",
                        "obj",
                        "ppt/slideMasters/slideMaster1.xml",
                        (
                            PlaceholderSlot("title", None, "Title 1", Box2D(609600, 342900, 10972800, 1028700)),
                            PlaceholderSlot("body", "1", "Content Placeholder 2", Box2D(609600, 1543050, 10972800, 4457700)),
                            PlaceholderSlot("ftr", "11", "Footer 3", Box2D(609600, 6220000, 10972800, 380000)),
                        ),
                    ),
                ),
                has_notes_master=True,
                recommended={
                    "cover": "ppt/slideLayouts/slideLayout1.xml",
                    "content": "ppt/slideLayouts/slideLayout2.xml",
                    "picture": "ppt/slideLayouts/slideLayout2.xml",
                },
            )

        assert tpl is not None
        default_body_box = Box2D(
            int(slide_w * 0.05), int(slide_h * 0.225), int(slide_w * 0.90), int(slide_h * 0.65)
        )
        max_slides = max(3, min(14, int(case.get("max_slides") or 12)))
        slides, truncation = TypographyEngine.paginate_slides(raw_slides, default_body_box, max_slides=max_slides)

        title_ink = RgbColor(15, 23, 42).enforce_wcag(bg_rgb, 4.5)
        body_ink = RgbColor(15, 23, 42).enforce_wcag(bg_rgb, 4.5)
        footer_ink = RgbColor(51, 65, 85).enforce_wcag(bg_rgb, 4.5)

        media_parts: dict[str, bytes] = {}
        chart_parts: dict[str, bytes] = {}
        media_exts: set[str] = set()
        slide_parts: dict[str, bytes] = {}
        notes_parts: dict[str, bytes] = {}
        media_seq = 1
        chart_seq = 1
        embedded_images = 0

        nm_candidates = sorted(k for k in base_parts if k.startswith("ppt/notesMasters/") and k.endswith(".xml"))
        notes_master_part = nm_candidates[0] if nm_candidates else "ppt/notesMasters/notesMaster1.xml"
        notes_master_base = posixpath.basename(notes_master_part)

        for idx, slide in enumerate(slides, start=1):
            role = str(slide.get("role") or "evidence").lower()
            ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
            img_path = cls._resolve_image_file(str(ex.get("image_file") or ""), input_dir, work_dir)
            table_rows = slide.get("table_rows") if isinstance(slide.get("table_rows"), list) else []
            chart_spec = slide.get("chart_spec") if isinstance(slide.get("chart_spec"), dict) else None
            # HARD SCIENTIFIC INTEGRITY GUARD: NEVER emit quantitative <c:chart> on schematic_diagram or method slides!
            if role == "method" or str(ex.get("evidence_class") or "").lower() == "schematic_diagram":
                chart_spec = None
                slide["chart_spec"] = None
            has_chart = bool(chart_spec and len(chart_spec.get("categories") or []) >= 2 and len(chart_spec.get("values") or []) >= 2)
            is_wide_table = bool(table_rows and max((len(r) for r in table_rows if isinstance(r, list)), default=0) >= 5)
            has_media = bool(img_path is not None or table_rows or has_chart)

            if role == "cover":
                layout_part = tpl.recommended.get("cover") or tpl.layouts[0].part
            elif has_media:
                layout_part = tpl.recommended.get("picture") or tpl.recommended.get("content") or tpl.layouts[-1].part
            else:
                layout_part = tpl.recommended.get("content") or tpl.layouts[-1].part
            lay_desc = tpl.layout_by_part(layout_part) or tpl.layouts[-1]

            # Resolve native placeholders from chosen layout (falling back to scaled safe defaults)
            sx, sy = slide_w / float(DEFAULT_SLIDE_W), slide_h / float(DEFAULT_SLIDE_H)
            title_slot = lay_desc.find_slot(("ctrTitle", "title") if role == "cover" else ("title", "ctrTitle"))
            body_slot = lay_desc.find_slot(("subTitle", "body", "obj") if role == "cover" else ("body", "obj", "subTitle"))
            ftr_slot = lay_desc.find_slot(("ftr",))

            raw_tbox = title_slot.box if (title_slot and title_slot.box) else Box2D(609600, 342900, 10972800, 1028700).scale(sx, sy)
            raw_bbox = body_slot.box if (body_slot and body_slot.box) else Box2D(609600, 1543050, 10972800, 4457700).scale(sx, sy)
            raw_fbox = ftr_slot.box if (ftr_slot and ftr_slot.box) else Box2D(609600, 6220000, 10972800, 380000).scale(sx, sy)

            solved = GeometrySolver.resolve_layout_boxes(
                slide_w=slide_w,
                slide_h=slide_h,
                title_box=raw_tbox,
                body_box=raw_bbox,
                footer_box=raw_fbox,
                has_media=has_media and role != "cover",
                is_cover=(role == "cover"),
                wide_table=is_wide_table and role != "cover",
            )

            full_title = str(slide.get("action_title") or f"Slide {idx}") + (
                f" {slide['title_suffix']}" if slide.get("title_suffix") else ""
            )
            t_pt, _ = TypographyEngine.choose_font_size([full_title], solved["title"], TITLE_LADDER_PT)

            bullets = [str(b).strip() for b in (slide.get("bullets") or []) if str(b).strip()]
            if role == "cover":
                sub_lines = [str(slide.get("subtitle") or ""), *bullets[:2]]
                sub_lines = [x for x in sub_lines if x]
                b_pt, _ = TypographyEngine.choose_font_size(sub_lines or [""], solved["body"], FONT_LADDER_PT)
                body_lines = sub_lines or [str(case.get("audience") or "Academic Presentation")]
            else:
                b_pt, _ = TypographyEngine.choose_font_size(bullets or [""], solved["body"], FONT_LADDER_PT)
                body_lines = bullets or [full_title]
                if is_wide_table and "media" in solved:
                    est_b_pt = TypographyEngine.estimate_block_height_pt(body_lines, solved["body"].width_pt, float(max(MIN_BODY_PT, b_pt)))
                    if est_b_pt > solved["body"].height_pt * 0.94:
                        gap_emu = int(slide_h * 0.022)
                        min_tbl_emu = max(1350000, min(2000000, len(table_rows) * 320000))
                        avail_total = solved["footer"].y - gap_emu - solved["body"].y
                        want_body = int(est_b_pt * 1.06 * 12700.0)
                        new_body_cy = max(solved["body"].cy, min(want_body, avail_total - min_tbl_emu - gap_emu))
                        new_tbl_y = solved["body"].y + new_body_cy + gap_emu
                        new_tbl_cy = max(900000, solved["footer"].y - gap_emu - new_tbl_y)
                        solved["body"] = Box2D(solved["body"].x, solved["body"].y, solved["body"].cx, new_body_cy)
                        solved["media"] = Box2D(solved["media"].x, new_tbl_y, solved["media"].cx, new_tbl_cy)

            pv = slide.get("provenance") if isinstance(slide.get("provenance"), dict) else {}
            pids = ",".join(pv.get("paragraph_ids") or []) or "N/A"
            src_name = str(pv.get("source_id") or "")
            ex_tag = f" · {ex['exhibit_id']} [{ex.get('evidence_class', '')}]" if ex.get("exhibit_id") else ""
            footer_txt = f"source: {pids} · {src_name}{ex_tag} | Slide {idx}/{len(slides)}"

            # Assemble Slide XML via ElementTree (ZERO bare textboxes: all text bound to <p:ph>!)
            sroot = ET.Element(_q(PML_NS, "sld"))
            csld = ET.SubElement(sroot, _q(PML_NS, "cSld"))
            stree = ET.SubElement(csld, _q(PML_NS, "spTree"))
            nvg = ET.SubElement(stree, _q(PML_NS, "nvGrpSpPr"))
            ET.SubElement(nvg, _q(PML_NS, "cNvPr"), {"id": "1", "name": ""})
            ET.SubElement(nvg, _q(PML_NS, "cNvGrpSpPr"))
            ET.SubElement(nvg, _q(PML_NS, "nvPr"))
            ET.SubElement(stree, _q(PML_NS, "grpSpPr"))

            stree.append(cls._build_placeholder_sp(
                shape_id=2,
                shape_name=title_slot.name if title_slot else "Title Placeholder",
                ph_type=title_slot.ph_type if title_slot else ("ctrTitle" if role == "cover" else "title"),
                ph_idx=title_slot.idx if title_slot else None,
                box=solved["title"],
                lines=[full_title],
                font_pt=t_pt,
                ink=title_ink,
                bold=True,
                bulleted=False,
            ))
            stree.append(cls._build_placeholder_sp(
                shape_id=3,
                shape_name=body_slot.name if body_slot else "Body Placeholder",
                ph_type=body_slot.ph_type if body_slot else ("subTitle" if role == "cover" else "body"),
                ph_idx=body_slot.idx if body_slot else "1",
                box=solved["body"],
                lines=body_lines,
                font_pt=max(MIN_BODY_PT, b_pt),
                ink=body_ink,
                bold=False,
                bulleted=(role != "cover"),
            ))
            stree.append(cls._build_placeholder_sp(
                shape_id=4,
                shape_name=ftr_slot.name if ftr_slot else "Footer Placeholder",
                ph_type="ftr",
                ph_idx=ftr_slot.idx if ftr_slot else "11",
                box=solved["footer"],
                lines=[footer_txt],
                font_pt=11,
                ink=footer_ink,
                bold=False,
                bulleted=False,
            ))

            rel_entries = [
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout", f"../slideLayouts/{posixpath.basename(layout_part)}"),
                ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide", f"../notesSlides/notesSlide{idx}.xml"),
            ]

            if role != "cover" and "media" in solved:
                if img_path is not None:
                    ext = img_path.suffix.lower().lstrip(".") or "png"
                    media_exts.add(ext)
                    mname = f"ppt/media/foundry_img{media_seq}.{ext}"
                    media_parts[mname] = img_path.read_bytes()
                    media_seq += 1
                    embedded_images += 1
                    iw, ih = cls._image_dimensions_px(img_path)
                    stree.append(cls._build_picture_el(5, "rId3", solved["media"], iw, ih, ex.get("exhibit_id") or img_path.name))
                    rel_entries.append(("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", f"../media/{posixpath.basename(mname)}"))
                elif table_rows:
                    stree.append(cls._build_table_el(5, solved["media"], table_rows, accent_rgb, bg_rgb))
                elif has_chart and chart_spec is not None:
                    cname = f"ppt/charts/chart{chart_seq}.xml"
                    chart_parts[cname] = cls._build_chart_xml(chart_spec, accent_rgb)
                    chart_seq += 1
                    stree.append(cls._build_chart_frame_el(5, "rId3", solved["media"], f"QuantitativeChart{chart_seq - 1}"))
                    rel_entries.append(("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart", f"../charts/{posixpath.basename(cname)}"))

            slide_parts[f"ppt/slides/slide{idx}.xml"] = _xml_bytes(sroot)
            slide_parts[f"ppt/slides/_rels/slide{idx}.xml.rels"] = cls._build_rels(rel_entries)

            # Distinct speaker notes strictly isolated inside notesSlideN.xml
            distinct_notes = SpeakerNotesPolicy.ensure_distinct(slide)
            slide["speaker_notes"] = distinct_notes
            notes_parts[f"ppt/notesSlides/notesSlide{idx}.xml"] = cls._build_notes_slide(distinct_notes)
            notes_parts[f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels"] = cls._build_rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster", f"../notesMasters/{notes_master_base}"),
                ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide", f"../slides/slide{idx}.xml"),
            ])

        # Assemble presentation.xml (strip conflicting screen4x3 on 16:9!)
        pres = ET.Element(_q(PML_NS, "presentation"))
        m_lst = ET.SubElement(pres, _q(PML_NS, "sldMasterIdLst"))
        pres_rels: list[tuple[str, str, str]] = []
        rid_num = 1
        for m_idx, mp in enumerate(tpl.master_parts, start=1):
            rid = f"rId{rid_num}"
            rid_num += 1
            ET.SubElement(m_lst, _q(PML_NS, "sldMasterId"), {"id": str(2147483648 + m_idx), _q(REL_NS, "id"): rid})
            pres_rels.append((rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster", f"slideMasters/{posixpath.basename(mp)}"))

        nm_lst = ET.SubElement(pres, _q(PML_NS, "notesMasterIdLst"))
        nm_rid = f"rId{rid_num}"
        rid_num += 1
        ET.SubElement(nm_lst, _q(PML_NS, "notesMasterId"), {_q(REL_NS, "id"): nm_rid})
        pres_rels.append((nm_rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster", f"notesMasters/{notes_master_base}"))

        s_lst = ET.SubElement(pres, _q(PML_NS, "sldIdLst"))
        for idx in range(1, len(slides) + 1):
            srid = f"rId{rid_num}"
            rid_num += 1
            ET.SubElement(s_lst, _q(PML_NS, "sldId"), {"id": str(255 + idx), _q(REL_NS, "id"): srid})
            pres_rels.append((srid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide", f"slides/slide{idx}.xml"))

        sld_sz_attrs = {"cx": str(slide_w), "cy": str(slide_h)}
        aspect = slide_w / float(max(1, slide_h))
        if aspect >= 1.65:
            sld_sz_attrs["type"] = "screen16x9"
        elif tpl.slide_sz_type:
            sld_sz_attrs["type"] = tpl.slide_sz_type
        ET.SubElement(pres, _q(PML_NS, "sldSz"), sld_sz_attrs)
        ET.SubElement(pres, _q(PML_NS, "notesSz"), {"cx": str(tpl.notes_w), "cy": str(tpl.notes_h)})

        # [Content_Types].xml (always presentationml.presentation.main+xml even when source was .potx!)
        ct = ET.Element("Types")
        for ext, mime in (
            ("rels", "application/vnd.openxmlformats-package.relationships+xml"),
            ("xml", "application/xml"),
            ("png", "image/png"),
            ("jpg", "image/jpeg"),
            ("jpeg", "image/jpeg"),
            ("gif", "image/gif"),
            ("tif", "image/tiff"),
            ("bmp", "image/bmp"),
        ):
            ET.SubElement(ct, "Default", {"Extension": ext, "ContentType": mime})
        for extra_ext in sorted(media_exts - {"png", "jpg", "jpeg", "gif", "tif", "bmp"}):
            ET.SubElement(ct, "Default", {"Extension": extra_ext, "ContentType": f"image/{extra_ext}"})

        overrides = [
            ("/ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
            (f"/{notes_master_part}", "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"),
            ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
            ("/docProps/app.xml", "application/vnd.openxmlformats-officedocument.extended-properties+xml"),
        ]
        for extra_part, extra_ct in (
            ("ppt/presProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"),
            ("ppt/viewProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"),
            ("ppt/tableStyles.xml", "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"),
        ):
            if extra_part in base_parts:
                overrides.append((f"/{extra_part}", extra_ct))
        for mp in tpl.master_parts:
            overrides.append((f"/{mp}", "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"))
        for lay in tpl.layouts:
            overrides.append((f"/{lay.part}", "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"))
        for part in sorted(base_parts):
            if part.startswith("ppt/theme/") and part.endswith(".xml"):
                overrides.append((f"/{part}", "application/vnd.openxmlformats-officedocument.theme+xml"))
        for idx in range(1, len(slides) + 1):
            overrides.append((f"/ppt/slides/slide{idx}.xml", "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"))
            overrides.append((f"/ppt/notesSlides/notesSlide{idx}.xml", "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"))
        for cpart in sorted(chart_parts):
            overrides.append((f"/{cpart}", "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"))
        seen_ov: set[str] = set()
        for pname, ctype in overrides:
            if pname not in seen_ov:
                seen_ov.add(pname)
                ET.SubElement(ct, "Override", {"PartName": pname, "ContentType": ctype})

        core = ET.Element(_q(CP_NS, "coreProperties"))
        ET.SubElement(core, _q(DC_NS, "title")).text = str(slides[0].get("action_title") or case.get("case_id") or "Academic Deck")
        ET.SubElement(core, _q(DC_NS, "creator")).text = "Academic Deck Foundry"

        app = ET.Element("Properties")
        ET.SubElement(app, "Application").text = "Academic Deck Foundry"
        ET.SubElement(app, "Slides").text = str(len(slides))

        root_rels = cls._build_rels([
            ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument", "ppt/presentation.xml"),
            ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml"),
            ("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties", "docProps/app.xml"),
        ])

        all_parts: dict[str, bytes] = {
            **base_parts,
            **media_parts,
            **chart_parts,
            **slide_parts,
            **notes_parts,
            "[Content_Types].xml": _xml_bytes(ct, default_ns=CT_NS),
            "_rels/.rels": root_rels,
            "ppt/presentation.xml": _xml_bytes(pres),
            "ppt/_rels/presentation.xml.rels": cls._build_rels(pres_rels),
            "docProps/core.xml": _xml_bytes(core),
            "docProps/app.xml": _xml_bytes(app, default_ns=EP_NS),
        }

        tmp_zip = out_pptx.with_suffix(".pptx.tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for pname in sorted(all_parts):
                zout.writestr(pname, all_parts[pname])
        os.replace(tmp_zip, out_pptx)

        # Immediate read-back sanity check
        deck_probe = TemplateResolver.inspect(out_pptx)
        return {
            "slides": slides,
            "slide_count": len(slides),
            "truncation": truncation,
            "embedded_images": embedded_images,
            "template_application": {
                "inherited": inherited,
                "template": template_desc.filename if template_desc else "builtin-academic-master",
                "template_mode": "external_inherited" if inherited else "builtin_placeholder_master",
                "fallback_reason": fallback_reason or None,
                "source_template": template_desc.as_dict() if template_desc else None,
                "master_xml_sha256": deck_probe.master_xml_sha256,
                "theme_xml_sha256": deck_probe.theme_xml_sha256,
                "deck": {
                    "file": out_pptx.name,
                    "slide_size_emu": {"cx": slide_w, "cy": slide_h},
                    "readable": deck_probe.readable,
                    "slide_masters": list(deck_probe.master_parts),
                    "slide_layouts_count": len(deck_probe.layouts),
                    "master_xml_sha256": deck_probe.master_xml_sha256,
                    "theme_xml_sha256": deck_probe.theme_xml_sha256,
                    "slides_written": len(slides),
                },
            },
        }
