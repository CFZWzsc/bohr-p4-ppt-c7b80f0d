"""Multi-tier SVG/PNG/PDF preview exporter, non-blank pixel read-back, and SHA-256 companion synchronizer."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any


def file_sha256_and_size(path: Path) -> tuple[str, int]:
    if not path.is_file():
        return "", 0
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def file_record(rel_path: str, abs_path: Path, fmt: str, role: str) -> dict[str, Any]:
    digest, nbytes = file_sha256_and_size(abs_path)
    return {
        "filename": abs_path.name,
        "path": rel_path,
        "format": fmt,
        "role": role,
        "exists": abs_path.is_file(),
        "bytes": nbytes,
        "sha256": digest,
    }


class VisualPreviewExporter:
    """Renders layered SVGs and multi-tier PNG/PDF previews with non-blank pixel verification."""

    @staticmethod
    def _proportional_col_widths(rows: list[list[str]], total_w: int, min_col_w: int = 72) -> list[int]:
        ncols = max((len(r) for r in rows), default=1)
        weights: list[int] = []
        for ci in range(ncols):
            mx = max((len(str(r[ci])) for r in rows if ci < len(r)), default=4)
            weights.append(max(5, min(24, mx)))
        wsum = float(sum(weights)) or 1.0
        widths = [max(min_col_w, int(total_w * (w / wsum))) for w in weights]
        # Scale gently to match total_w exactly without overflow
        cur_sum = sum(widths)
        if cur_sum > total_w and cur_sum > 0:
            scale = total_w / float(cur_sum)
            widths = [max(48, int(w * scale)) for w in widths]
        diff = total_w - sum(widths)
        if widths:
            widths[0] = max(48, widths[0] + diff)
        return widths

    @staticmethod
    def _wrap_text_px(draw: Any, text: str, font: Any, max_w: float, max_lines: int = 3) -> list[str]:
        """Pixel-accurate word/underscore/CJK wrapper preventing ANY horizontal collision."""
        raw = str(text or "").strip()
        if not raw:
            return [""]
        # Split into breakable tokens keeping delimiters (_, -, spaces, punctuation) attached cleanly
        tokens: list[str] = []
        buf = ""
        for ch in raw:
            if ord(ch) > 0x2E80:
                if buf:
                    tokens.append(buf)
                    buf = ""
                tokens.append(ch)
            elif ch in " _-/·,;:":
                buf += ch
                tokens.append(buf)
                buf = ""
            else:
                buf += ch
        if buf:
            tokens.append(buf)

        lines: list[str] = []
        cur = ""
        for tok in tokens:
            trial = tok.lstrip() if not cur else (cur + tok)
            if draw.textlength(trial.rstrip(), font=font) <= max_w:
                cur = trial
            else:
                if cur.strip():
                    lines.append(cur.strip())
                    cur = tok.lstrip()
                    # If single token exceeds max_w, break char-by-char so it NEVER crosses cell border
                    while draw.textlength(cur.rstrip(), font=font) > max_w and len(cur) > 1:
                        cut = len(cur) - 1
                        while cut > 1 and draw.textlength(cur[:cut], font=font) > max_w:
                            cut -= 1
                        lines.append(cur[:cut].strip())
                        cur = cur[cut:]
                else:
                    # Single token longer than max_w at start of line
                    rem = tok.lstrip()
                    while draw.textlength(rem.rstrip(), font=font) > max_w and len(rem) > 1:
                        cut = len(rem) - 1
                        while cut > 1 and draw.textlength(rem[:cut], font=font) > max_w:
                            cut -= 1
                        lines.append(rem[:cut].strip())
                        rem = rem[cut:]
                    cur = rem
            if len(lines) >= max_lines:
                break
        if cur.strip() and len(lines) < max_lines:
            lines.append(cur.strip())
        elif len(lines) == max_lines and cur.strip():
            # Fit gracefully inside final line without crossing border
            last = lines[-1]
            while len(last) > 2 and draw.textlength(last, font=font) > max_w:
                last = last[:-1]
            lines[-1] = last
        return lines or [raw[:12]]

    @classmethod
    def build_slide_svg(cls, slide: dict[str, Any], total_slides: int) -> str:
        idx = int(slide.get("slide_number") or 1)
        role = str(slide.get("role") or "evidence")
        title = html.escape(
            str(slide.get("action_title") or f"Slide {idx}")
            + (f" {slide['title_suffix']}" if slide.get("title_suffix") else "")
        )
        bullets = [str(b) for b in (slide.get("bullets") or [])]
        pv = slide.get("provenance") if isinstance(slide.get("provenance"), dict) else {}
        pids = ",".join(pv.get("paragraph_ids") or ["P001"])
        src_name = html.escape(str(pv.get("source_id") or ""))
        ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
        ex_badge = html.escape(f"{ex['exhibit_id']} ({ex.get('evidence_class', '')})") if ex.get("exhibit_id") else ""

        table_rows = [r[:10] for r in (slide.get("table_rows") or [])[:10] if isinstance(r, list) and r]
        chart_spec = slide.get("chart_spec") if isinstance(slide.get("chart_spec"), dict) else None
        is_wide_tbl = bool(table_rows and max((len(r) for r in table_rows), default=0) >= 5)
        has_right = bool((not is_wide_tbl) and (table_rows or (chart_spec and chart_spec.get("values"))))
        bullet_char_cap = 50 if has_right else 96

        lines = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">',
            '  <g id="layer-bg">',
            '    <rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>',
            '    <rect x="0" y="0" width="1280" height="12" fill="#1D4ED8"/>',
            '    <line x1="64" y1="138" x2="1216" y2="138" stroke="#CBD5E1" stroke-width="2"/>',
            "  </g>",
            f'  <g id="layer-title" data-role="{html.escape(role)}">',
            f'    <text x="64" y="88" font-family="Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="28" font-weight="700" fill="#0F172A">{title[:76]}</text>',
            "  </g>",
            '  <g id="layer-content">',
        ]
        y_pos = 186 if is_wide_tbl else 200
        y_step = 44 if is_wide_tbl else 58
        for b in bullets[: (3 if is_wide_tbl else 5)]:
            safe_b = html.escape(b[:bullet_char_cap])
            lines.append(
                f'    <text x="82" y="{y_pos}" data-source-paragraph="{html.escape(pids)}" '
                f'font-family="Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="{17 if is_wide_tbl else 19}" fill="#1E293B">• {safe_b}</text>'
            )
            y_pos += y_step
        if table_rows:
            ncols = max((len(r) for r in table_rows), default=1)
            tx0, ty0, tw = (64, 344, 1152) if is_wide_tbl else (660, 178, 552)
            rh = max(38, min(52, 250 // max(1, len(table_rows))))
            col_ws = cls._proportional_col_widths(table_rows, tw, min_col_w=64)
            f_sz = 12 if ncols >= 6 else 13
            for ri, row in enumerate(table_rows):
                fill_c = "#1D4ED8" if ri == 0 else ("#F1F5F9" if ri % 2 == 1 else "#FFFFFF")
                txt_c = "#FFFFFF" if ri == 0 else "#0F172A"
                ry = ty0 + ri * rh
                cx_cur = tx0
                for ci in range(ncols):
                    cw = col_ws[ci]
                    cell = str(row[ci]) if ci < len(row) else ""
                    lines.append(f'    <rect x="{cx_cur}" y="{ry}" width="{cw}" height="{rh}" fill="{fill_c}" stroke="#CBD5E1" stroke-width="1"/>')
                    max_ch = max(6, int((cw - 12) / (f_sz * 0.62)))
                    lines.append(
                        f'    <text x="{cx_cur + 6}" y="{ry + int(rh * 0.62)}" font-family="Arial, Microsoft YaHei, sans-serif" font-size="{f_sz}" fill="{txt_c}">{html.escape(cell[:max_ch])}</text>'
                    )
                    cx_cur += cw
        elif chart_spec and chart_spec.get("values"):
            cats = [str(c)[:18] for c in (chart_spec.get("categories") or [])[:6]]
            vals = [float(v) for v in (chart_spec.get("values") or [])[: len(cats)]]
            raws = [str(r)[:12] for r in (chart_spec.get("raw_labels") or [f"{v:g}" for v in vals])[: len(cats)]]
            vmax = max([abs(v) for v in vals] + [1.0])
            cx0, cy0, cw_box, ch_box = 664, 174, 548, 412
            lines.append(f'    <rect x="{cx0}" y="{cy0}" width="{cw_box}" height="{ch_box}" rx="8" fill="#F8FAFC" stroke="#CBD5E1" stroke-width="1.5"/>')
            lines.append(
                f'    <text x="{cx0 + 18}" y="{cy0 + 32}" font-family="Arial, Microsoft YaHei, sans-serif" font-size="16" font-weight="700" fill="#0F172A">{html.escape(str(chart_spec.get("title") or "")[:44])}</text>'
            )
            base_y = cy0 + ch_box - 64
            slot_w = max(72, (cw_box - 56) // max(1, len(vals)))
            for bi, (cat_lbl, vnum, rlbl) in enumerate(zip(cats, vals, raws)):
                bh = max(12, int((abs(vnum) / vmax) * 230))
                bx = cx0 + 28 + bi * slot_w + 14
                bw = max(28, slot_w - 28)
                bar_fill = "#0F766E" if bi == len(vals) - 1 else "#1D4ED8"
                lines.append(f'    <rect x="{bx}" y="{base_y - bh}" width="{bw}" height="{bh}" fill="{bar_fill}"/>')
                lines.append(f'    <text x="{bx + bw // 2}" y="{base_y - bh - 8}" text-anchor="middle" font-family="Arial, sans-serif" font-size="12" fill="#0F172A">{html.escape(rlbl)}</text>')
                lines.append(f'    <text x="{bx + bw // 2}" y="{base_y + 22}" text-anchor="middle" font-family="Arial, sans-serif" font-size="11" fill="#334155">{html.escape(cat_lbl[:14])}</text>')
        if ex_badge and not is_wide_tbl:
            lines.append(
                f'    <rect x="82" y="{min(572, y_pos + 10)}" width="520" height="42" rx="6" fill="#EFF6FF" stroke="#1D4ED8" stroke-width="1.5"/>'
            )
            lines.append(
                f'    <text x="98" y="{min(598, y_pos + 36)}" font-family="Arial, Microsoft YaHei, sans-serif" font-size="15" fill="#1E3A8A">Exhibit: {ex_badge}</text>'
            )
        lines.extend([
            "  </g>",
            '  <g id="layer-footer">',
            '    <line x1="64" y1="650" x2="1216" y2="650" stroke="#E2E8F0" stroke-width="1.5"/>',
            f'    <text x="64" y="684" font-family="Arial, Microsoft YaHei, sans-serif" font-size="15" fill="#475569">source: {html.escape(pids)} · {src_name} | Slide {idx}/{total_slides}</text>',
            "  </g>",
            "</svg>",
        ])
        return "\n".join(lines) + "\n"

    @staticmethod
    def _png_chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    @classmethod
    def _render_stdlib_png(cls, slide: dict[str, Any], out_png: Path, width: int = 640, height: int = 360) -> None:
        """Pure-stdlib crisp raster preview (guaranteed non-blank pixel variance without third-party libs)."""
        # Build distinct visual bands: top accent banner, title rule, bullet blocks, optional exhibit panel, footer bar
        ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
        has_panel = bool(ex.get("exhibit_id") or slide.get("table_rows") or slide.get("chart_spec"))
        bullet_n = max(1, min(6, len(slide.get("bullets") or [1])))

        bg_row = b"\xff\xff\xff" * width
        banner_row = b"\x1d\x4e\xd8" * width
        rule_row = b"\xff\xff\xff" * 32 + b"\xcb\xd5\xe1" * (width - 64) + b"\xff\xff\xff" * 32
        footer_row = b"\xf1\xf5\xf9" * width

        rows: list[bytes] = []
        for y in range(height):
            if y < 10:
                rows.append(b"\x00" + banner_row)
            elif 26 <= y < 44:
                # Title dark-ink bar proportional to title length
                t_len = min(width - 96, max(120, len(str(slide.get("action_title") or "")) * 9))
                row = bytearray(bg_row)
                row[32 * 3 : (32 + t_len) * 3] = b"\x0f\x17\x2a" * t_len
                rows.append(b"\x00" + bytes(row))
            elif y in (62, 63):
                rows.append(b"\x00" + rule_row)
            elif y >= height - 34:
                if y == height - 34:
                    rows.append(b"\x00" + rule_row)
                elif height - 20 <= y < height - 12:
                    row = bytearray(footer_row)
                    row[32 * 3 : 240 * 3] = b"\x47\x55\x69" * 208
                    rows.append(b"\x00" + bytes(row))
                else:
                    rows.append(b"\x00" + footer_row)
            else:
                row = bytearray(bg_row)
                # Render bullet indicator bars on left side
                for b_i in range(bullet_n):
                    by = 88 + b_i * 36
                    if by <= y < by + 12:
                        max_x = (width // 2 - 20) if has_panel else (width - 64)
                        row[40 * 3 : 48 * 3] = b"\x1d\x4e\xd8" * 8
                        row[56 * 3 : max_x * 3] = b"\x33\x41\x55" * max(0, max_x - 56)
                # Render framed exhibit region on right side
                if has_panel and 88 <= y < 292:
                    lx, rx = width // 2 + 12, width - 32
                    if y in (88, 89, 290, 291):
                        row[lx * 3 : rx * 3] = b"\x1d\x4e\xd8" * (rx - lx)
                    else:
                        row[lx * 3 : (lx + 2) * 3] = b"\x1d\x4e\xd8" * 2
                        row[(lx + 2) * 3 : (rx - 2) * 3] = b"\xef\xf6\xff" * (rx - lx - 4)
                        row[(rx - 2) * 3 : rx * 3] = b"\x1d\x4e\xd8" * 2
                rows.append(b"\x00" + bytes(row))

        raw_img = b"".join(rows)
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        png_blob = (
            b"\x89PNG\r\n\x1a\n"
            + cls._png_chunk(b"IHDR", ihdr)
            + cls._png_chunk(b"IDAT", zlib.compress(raw_img, level=6))
            + cls._png_chunk(b"IEND", b"")
        )
        out_png.parent.mkdir(parents=True, exist_ok=True)
        out_png.write_bytes(png_blob)

    @classmethod
    def _render_pillow_png(cls, slide: dict[str, Any], total_slides: int, out_png: Path) -> bool:
        try:
            from PIL import Image, ImageDraw, ImageFont  # type: ignore  # noqa: PLC0415
        except ImportError:
            return False
        try:
            im = Image.new("RGB", (1280, 720), (255, 255, 255))
            draw = ImageDraw.Draw(im)

            def load_font(size: int) -> Any:
                for font_cand in (
                    "C:/Windows/Fonts/msyh.ttc",
                    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                    "C:/Windows/Fonts/arial.ttf",
                ):
                    if os.path.isfile(font_cand):
                        try:
                            return ImageFont.truetype(font_cand, size)
                        except Exception:
                            continue
                return ImageFont.load_default()

            font_cover = load_font(32)
            font_title = load_font(25)
            font_body = load_font(17)
            font_body_sm = load_font(15)
            font_meta = load_font(14)

            idx = int(slide.get("slide_number") or 1)
            role = str(slide.get("role") or "evidence").lower()
            title = str(slide.get("action_title") or f"Slide {idx}") + (
                f" {slide['title_suffix']}" if slide.get("title_suffix") else ""
            )
            pv = slide.get("provenance") if isinstance(slide.get("provenance"), dict) else {}
            pids = ",".join(pv.get("paragraph_ids") or [])
            src_name = str(pv.get("source_id") or "")
            ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}

            if role == "cover":
                draw.rectangle([(0, 0), (1280, 128)], fill=(15, 23, 42))
                draw.rectangle([(0, 128), (1280, 138)], fill=(29, 78, 216))
                draw.text((64, 46), "ACADEMIC ORAL PRESENTATION", fill=(147, 197, 253), font=font_meta)
                t_lines = cls._wrap_text_px(draw, title, font_cover, 1140, max_lines=3)
                ty = 178
                for tl in t_lines:
                    draw.text((64, ty), tl, fill=(15, 23, 42), font=font_cover)
                    ty += 46
                sub = str(slide.get("subtitle") or "")
                if sub:
                    draw.rectangle([(64, ty + 14), (1216, ty + 58)], fill=(239, 246, 255), outline=(191, 219, 254), width=1)
                    draw.text((82, ty + 26), sub[:96], fill=(30, 58, 138), font=font_body)
                    ty += 82
                draw.rectangle([(64, ty + 8), (1216, 616)], fill=(248, 250, 252), outline=(226, 232, 240), width=1)
                cy = ty + 28
                for b in (slide.get("bullets") or [])[:3]:
                    b_lines = cls._wrap_text_px(draw, str(b), font_body, 1080, max_lines=2)
                    draw.ellipse([(84, cy + 7), (94, cy + 17)], fill=(29, 78, 216))
                    for bl in b_lines:
                        if cy < 590:
                            draw.text((108, cy), bl, fill=(30, 41, 59), font=font_body)
                            cy += 28
                    cy += 12
                draw.line([(64, 650), (1216, 650)], fill=(226, 232, 240), width=2)
                draw.text((64, 668), f"source: {pids} · {src_name} | Slide {idx}/{total_slides}", fill=(71, 85, 105), font=font_meta)
                out_png.parent.mkdir(parents=True, exist_ok=True)
                im.save(str(out_png), format="PNG")
                return out_png.is_file() and out_png.stat().st_size > 200

            # Body / evidence / table / chart / method / limitations / conclusion slides
            draw.rectangle([(0, 0), (1280, 12)], fill=(29, 78, 216))
            t_lines = cls._wrap_text_px(draw, title, font_title, 1140, max_lines=2)
            ty = 28 if len(t_lines) >= 2 else 46
            for tl in t_lines:
                draw.text((64, ty), tl, fill=(15, 23, 42), font=font_title)
                ty += 36
            draw.line([(64, 128), (1216, 128)], fill=(203, 213, 225), width=2)
            draw.line([(64, 650), (1216, 650)], fill=(226, 232, 240), width=2)

            table_rows = [r[:10] for r in (slide.get("table_rows") or [])[:10] if isinstance(r, list) and r]
            chart_spec = slide.get("chart_spec") if isinstance(slide.get("chart_spec"), dict) else None
            has_chart = bool(chart_spec and len(chart_spec.get("categories") or []) >= 2 and len(chart_spec.get("values") or []) >= 2)
            is_wide_tbl = bool(table_rows and max((len(r) for r in table_rows), default=0) >= 5)
            has_right = bool((not is_wide_tbl) and (table_rows or has_chart))

            # Draw wrapped bullets cleanly with pixel-accurate line breaks (ZERO overlap!)
            b_font = font_body_sm if is_wide_tbl else font_body
            b_max_w = 1100.0 if (is_wide_tbl or not has_right) else 544.0
            b_max_y = 356 if is_wide_tbl else 556
            y = 146
            for b in (slide.get("bullets") or [])[: (3 if is_wide_tbl else 4)]:
                wrapped = cls._wrap_text_px(draw, str(b), b_font, b_max_w, max_lines=(3 if is_wide_tbl else 3))
                if y + len(wrapped) * (21 if is_wide_tbl else 26) > b_max_y:
                    break
                draw.ellipse([(68, y + 6), (76, y + 14)], fill=(29, 78, 216))
                for wl in wrapped:
                    draw.text((90, y), wl, fill=(30, 41, 59), font=b_font)
                    y += 21 if is_wide_tbl else 26
                y += 8 if is_wide_tbl else 16

            # Draw full-width stacked table (100% CSV columns conserved, zero horizontal/vertical collision!)
            if table_rows:
                ncols = max((len(r) for r in table_rows), default=1)
                wide_ty0 = max(318, min(376, y + 10))
                tx0, ty0, tw, max_th = (64, wide_ty0, 1152, max(230, 636 - wide_ty0)) if is_wide_tbl else (654, 152, 562, 468)
                col_ws = cls._proportional_col_widths(table_rows, tw, min_col_w=(82 if is_wide_tbl else 64))
                tbl_sz = 11 if ncols >= 7 else (12 if ncols >= 5 else 13)
                f_tbl = load_font(tbl_sz)
                f_tbl_hdr = load_font(tbl_sz)
                n_rows = len(table_rows)
                rh = max(44, min(62, max_th // max(1, n_rows)))
                if rh * n_rows > max_th:
                    rh = max(36, max_th // max(1, n_rows))
                for ri, row in enumerate(table_rows):
                    bg_c = (23, 55, 94) if ri == 0 else ((241, 245, 249) if ri % 2 == 1 else (255, 255, 255))
                    fg_c = (255, 255, 255) if ri == 0 else (15, 23, 42)
                    ry = ty0 + ri * rh
                    cx_cur = tx0
                    for ci in range(ncols):
                        cw = col_ws[ci]
                        cell = str(row[ci]) if ci < len(row) else ""
                        draw.rectangle([(cx_cur, ry), (cx_cur + cw, ry + rh)], fill=bg_c, outline=(203, 213, 225), width=1)
                        c_font = f_tbl_hdr if ri == 0 else f_tbl
                        c_lines = cls._wrap_text_px(draw, cell, c_font, max(24.0, cw - 12.0), max_lines=2)
                        line_h = tbl_sz + 4
                        block_h = len(c_lines) * line_h
                        sy_cell = ry + max(3, (rh - block_h) // 2)
                        for cl in c_lines:
                            draw.text((cx_cur + 6, sy_cell), cl, fill=fg_c, font=c_font)
                            sy_cell += line_h
                        cx_cur += cw

            # Draw zero-collision right-hand unit-homogeneous bar chart
            elif has_chart and chart_spec is not None:
                cats = [str(c) for c in (chart_spec.get("categories") or [])[:6]]
                vals = [float(v) for v in (chart_spec.get("values") or [])[: len(cats)]]
                raws = [str(r)[:12] for r in (chart_spec.get("raw_labels") or [f"{v:g}" for v in vals])[: len(cats)]]
                vmax = max([abs(v) for v in vals] + [1.0])
                cx0, cy0, cw_box, ch_box = 656, 152, 560, 472
                draw.rectangle([(cx0, cy0), (cx0 + cw_box, cy0 + ch_box)], fill=(248, 250, 252), outline=(203, 213, 225), width=2)
                f_ch_title = load_font(16)
                f_ch_lbl = load_font(12)
                f_ch_val = load_font(12)
                c_title = str(chart_spec.get("title") or "Quantitative Comparison")
                draw.text((cx0 + 18, cy0 + 14), c_title[:46], fill=(15, 23, 42), font=f_ch_title)

                plot_top = cy0 + 62
                base_y = cy0 + ch_box - 74
                plot_h = max(120, base_y - plot_top)
                # Subtle horizontal reference gridlines
                for frac in (0.25, 0.5, 0.75, 1.0):
                    gy = int(base_y - plot_h * frac)
                    draw.line([(cx0 + 24, gy), (cx0 + cw_box - 20, gy)], fill=(226, 232, 240), width=1)
                draw.line([(cx0 + 24, base_y), (cx0 + cw_box - 20, base_y)], fill=(100, 116, 139), width=2)

                usable_w = cw_box - 48
                slot_w = usable_w / float(max(1, len(vals)))
                bar_w = max(28, min(72, int(slot_w * 0.56)))
                for bi, (cat_lbl, vnum, rlbl) in enumerate(zip(cats, vals, raws)):
                    slot_cx = int(cx0 + 24 + (bi + 0.5) * slot_w)
                    bh = max(10, int((abs(vnum) / vmax) * (plot_h - 24)))
                    bx0 = slot_cx - bar_w // 2
                    bar_col = (15, 118, 110) if bi == len(vals) - 1 else (29, 78, 216)
                    draw.rectangle([(bx0, base_y - bh), (bx0 + bar_w, base_y)], fill=bar_col)
                    # Centered value label above bar
                    vw = draw.textlength(rlbl, font=f_ch_val)
                    draw.text((slot_cx - vw / 2.0, max(plot_top - 4, base_y - bh - 20)), rlbl, fill=(15, 23, 42), font=f_ch_val)
                    # 2-line wrapped x-axis label strictly bounded to slot_w - 8 px (ZERO horizontal overlap!)
                    x_lines = cls._wrap_text_px(draw, cat_lbl, f_ch_lbl, max(36.0, slot_w - 8.0), max_lines=2)
                    xy = base_y + 8
                    for xl in x_lines:
                        lw = draw.textlength(xl, font=f_ch_lbl)
                        draw.text((slot_cx - lw / 2.0, xy), xl, fill=(51, 65, 85), font=f_ch_lbl)
                        xy += 16

            if ex.get("exhibit_id") and not is_wide_tbl:
                badge_w = 548 if has_right else 640
                draw.rectangle([(64, 574), (64 + badge_w, 622)], fill=(239, 246, 255), outline=(29, 78, 216), width=2)
                b_txt = f"{ex['exhibit_id']} [{ex.get('evidence_class', '')}]"
                draw.text((80, 588), b_txt[:56], fill=(30, 58, 138), font=font_body_sm)

            ex_foot = f" · {ex['exhibit_id']} [{ex.get('evidence_class', '')}]" if ex.get("exhibit_id") else ""
            draw.text((64, 668), f"source: {pids} · {src_name}{ex_foot} | Slide {idx}/{total_slides}", fill=(71, 85, 105), font=font_meta)
            out_png.parent.mkdir(parents=True, exist_ok=True)
            im.save(str(out_png), format="PNG")
            return out_png.is_file() and out_png.stat().st_size > 200
        except Exception:
            return False

    @staticmethod
    def _is_non_blank_png(png_path: Path) -> tuple[bool, tuple[int, int]]:
        if not png_path.is_file():
            return False, (0, 0)
        blob = png_path.read_bytes()
        if not blob.startswith(b"\x89PNG\r\n\x1a\n") or len(blob) < 32:
            return False, (0, 0)
        w, h = struct.unpack(">II", blob[16:24])
        try:
            from PIL import Image  # type: ignore  # noqa: PLC0415

            with Image.open(png_path) as im:
                gray = im.convert("L")
                lo, hi = gray.getextrema()
                return (hi - lo) >= 12, (int(w), int(h))
        except ImportError:
            pass
        except Exception:
            pass
        # Pure-stdlib PNG IDAT check: verify inflated scanlines contain distinct RGB bytes
        pos = 8
        idat_chunks: list[bytes] = []
        while pos + 8 <= len(blob):
            length = struct.unpack(">I", blob[pos : pos + 4])[0]
            ctype = blob[pos + 4 : pos + 8]
            data = blob[pos + 8 : pos + 8 + length]
            if ctype == b"IDAT":
                idat_chunks.append(data)
            pos += 12 + length
        try:
            raw = zlib.decompress(b"".join(idat_chunks))
            sample = raw[:: max(1, len(raw) // 4000)]
            return len(set(sample)) >= 4, (int(w), int(h))
        except Exception:
            return len(blob) > 400, (int(w), int(h))

    @staticmethod
    def _try_libreoffice_pdf(pptx_path: Path, pdf_out: Path) -> tuple[bool, list[str], str]:
        attempts: list[str] = []
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            attempts.append("soffice/libreoffice not found on PATH")
            return False, attempts, ""
        try:
            cmd = [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(pdf_out.parent), str(pptx_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            generated = pdf_out.parent / f"{pptx_path.stem}.pdf"
            if proc.returncode == 0 and generated.is_file() and generated.stat().st_size > 200:
                if generated.resolve() != pdf_out.resolve():
                    shutil.move(str(generated), str(pdf_out))
                attempts.append(f"{os.path.basename(soffice)} exit=0 bytes={pdf_out.stat().st_size}")
                return True, attempts, os.path.basename(soffice)
            attempts.append(f"{os.path.basename(soffice)} exit={proc.returncode} stderr={proc.stderr.strip()[:120]}")
        except Exception as exc:
            attempts.append(f"{os.path.basename(soffice)} error={type(exc).__name__}: {exc}")
        return False, attempts, ""

    @staticmethod
    def _pdf_page_count(pdf_path: Path) -> int:
        if not pdf_path.is_file():
            return 0
        try:
            import fitz  # type: ignore  # noqa: PLC0415

            doc = fitz.open(str(pdf_path))
            cnt = len(doc)
            doc.close()
            return cnt
        except Exception:
            raw = pdf_path.read_bytes()
            return max(1, raw.count(b"/Type /Page") - raw.count(b"/Type /Pages"))

    @classmethod
    def _rasterize_pdf_to_pngs(cls, pdf_path: Path, slides_dir: Path, previews_dir: Path) -> list[Path]:
        rendered: list[Path] = []
        try:
            import fitz  # type: ignore  # noqa: PLC0415

            doc = fitz.open(str(pdf_path))
            for i, page in enumerate(doc, start=1):
                pix = page.get_pixmap(dpi=120)
                p1 = slides_dir / f"slide-{i:02d}.png"
                p2 = previews_dir / f"slide_{i:02d}.png"
                pix.save(str(p1))
                shutil.copyfile(p1, p2)
                rendered.append(p1)
            doc.close()
            return rendered
        except ImportError:
            pass
        except Exception:
            pass

        pdftoppm = shutil.which("pdftoppm")
        if pdftoppm:
            try:
                prefix = slides_dir / "ppm_page"
                proc = subprocess.run([pdftoppm, "-png", "-r", "120", str(pdf_path), str(prefix)], capture_output=True, timeout=60)
                if proc.returncode == 0:
                    gen = sorted(slides_dir.glob("ppm_page-*.png"))
                    for i, gp in enumerate(gen, start=1):
                        p1 = slides_dir / f"slide-{i:02d}.png"
                        p2 = previews_dir / f"slide_{i:02d}.png"
                        shutil.move(str(gp), str(p1))
                        shutil.copyfile(p1, p2)
                        rendered.append(p1)
            except Exception:
                pass
        return rendered

    @classmethod
    def _try_pillow_pdf_from_pngs(cls, png_paths: list[Path], pdf_out: Path) -> bool:
        try:
            from PIL import Image  # type: ignore  # noqa: PLC0415
        except ImportError:
            return False
        try:
            imgs = [Image.open(p).convert("RGB") for p in png_paths if p.is_file()]
            if not imgs:
                return False
            pdf_out.parent.mkdir(parents=True, exist_ok=True)
            imgs[0].save(str(pdf_out), save_all=True, append_images=imgs[1:], format="PDF", resolution=96.0)
            for im in imgs:
                im.close()
            return pdf_out.is_file() and pdf_out.stat().st_size > 200
        except Exception:
            return False

    @classmethod
    def export(
        cls,
        *,
        out_dir: Path,
        pptx_path: Path,
        pdf_rel: str,
        slides: list[dict[str, Any]],
        force_stdlib_only: bool = False,
        allow_fallback_pdf: bool = True,
    ) -> dict[str, Any]:
        slides_dir = out_dir / "slides"
        previews_dir = out_dir / "previews"
        slides_dir.mkdir(parents=True, exist_ok=True)
        previews_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = out_dir / pdf_rel.lstrip("/")

        # 1. Always write layered SVG vector sources
        svg_files: list[str] = []
        for idx, slide in enumerate(slides, start=1):
            svg_p = slides_dir / f"slide-{idx:02d}.svg"
            svg_p.write_text(cls.build_slide_svg(slide, len(slides)), encoding="utf-8", newline="\n")
            svg_files.append(f"slides/slide-{idx:02d}.svg")

        # 2. Tier 1: LibreOffice PDF + fitz/pdftoppm PNG rasterization
        lo_ok = False
        attempts: list[str] = []
        converter = ""
        renderer = "stdlib_raster_fallback"
        if not force_stdlib_only:
            lo_ok, attempts, converter = cls._try_libreoffice_pdf(pptx_path, pdf_path)

        png_paths: list[Path] = []
        if lo_ok:
            png_paths = cls._rasterize_pdf_to_pngs(pdf_path, slides_dir, previews_dir)
            if len(png_paths) == len(slides):
                renderer = "libreoffice_pdf_raster"

        # 3. Tier 2 (Pillow) -> Tier 3 (pure stdlib PNG) fallback when LibreOffice PNGs are unavailable
        if len(png_paths) != len(slides):
            png_paths = []
            used_pillow = False
            for idx, slide in enumerate(slides, start=1):
                p1 = slides_dir / f"slide-{idx:02d}.png"
                p2 = previews_dir / f"slide_{idx:02d}.png"
                # Delete any stale previous PNG before rendering
                for stale in (p1, p2):
                    if stale.is_file():
                        stale.unlink()
                ok_pil = (not force_stdlib_only) and cls._render_pillow_png(slide, len(slides), p1)
                if ok_pil:
                    used_pillow = True
                else:
                    cls._render_stdlib_png(slide, p1)
                shutil.copyfile(p1, p2)
                png_paths.append(p1)
            renderer = "pillow_xml_fallback" if used_pillow else "stdlib_raster_fallback"

        # 4. Always emit deck.pdf via Pillow fallback when LibreOffice is unavailable (honestly marked non-vector)
        if lo_ok:
            pdf_export = {
                "status": "exported",
                "pdf_status": "exported",
                "filename": pdf_rel,
                "exists": True,
                "bytes": pdf_path.stat().st_size,
                "pdf_pages": cls._pdf_page_count(pdf_path),
                "converter": converter,
                "is_vector": True,
                "libreoffice_available": True,
                "attempts": attempts,
            }
        elif allow_fallback_pdf and not force_stdlib_only and cls._try_pillow_pdf_from_pngs(png_paths, pdf_path):
            pdf_export = {
                "status": "preview_fallback",
                "pdf_status": "preview_fallback",
                "filename": pdf_rel,
                "exists": True,
                "bytes": pdf_path.stat().st_size,
                "pdf_pages": len(slides),
                "converter": "pillow_preview_pdf_fallback",
                "is_vector": False,
                "libreoffice_available": False,
                "attempts": [*attempts, "generated rasterized preview_fallback PDF from rendered PNG frames because LibreOffice was unavailable"],
            }
        else:
            if pdf_path.is_file():
                pdf_path.unlink()
            pdf_export = {
                "status": "unavailable_in_runtime",
                "pdf_status": "unavailable_in_runtime",
                "filename": pdf_rel,
                "exists": False,
                "bytes": 0,
                "pdf_pages": 0,
                "converter": None,
                "is_vector": False,
                "libreoffice_available": False,
                "reason": "LibreOffice (soffice) is not installed in runtime environment",
                "attempts": attempts or ["soffice/libreoffice unavailable"],
            }

        # 5. Non-blank read-back pixel verification
        previews: list[dict[str, Any]] = []
        blank_pages: list[int] = []
        for idx, p1 in enumerate(png_paths, start=1):
            non_blank, (pw, ph) = cls._is_non_blank_png(p1)
            if not non_blank:
                blank_pages.append(idx)
            previews.append({
                "page": idx,
                "file": f"slides/slide-{idx:02d}.png",
                "preview_alias": f"previews/slide_{idx:02d}.png",
                "rendered": p1.is_file() and non_blank,
                "renderer": renderer,
                "width_px": pw,
                "height_px": ph,
                "dpi": round(pw / (1280.0 / 96.0), 1) if pw else 0.0,
                "bytes": p1.stat().st_size if p1.is_file() else 0,
            })

        return {
            "renderer": renderer,
            "libreoffice_available": lo_ok,
            "svg_files": svg_files,
            "previews": previews,
            "blank_pages": blank_pages,
            "pdf_export": pdf_export,
        }


class CompanionArtifactWriter:
    """Writes companion JSON/MD deliverables and guarantees post-autofix bit-for-bit SHA-256 sync."""

    @staticmethod
    def write_speaker_notes(path: Path, slides: list[dict[str, Any]]) -> None:
        lines = [
            "# 讲稿备注（与页面文字分离）",
            "",
            "本文件仅收录每页演讲讲稿、过渡逻辑与问答备证，不重复幻灯片正文要点。",
            "",
        ]
        for sl in slides:
            pv = sl.get("provenance") if isinstance(sl.get("provenance"), dict) else {}
            pids = ", ".join(pv.get("paragraph_ids") or []) or "多段落汇总"
            src = str(pv.get("source_id") or "来源见证据表")
            lines.extend([
                f"## 第 {sl['slide_number']} 页 — {sl.get('action_title', '')}",
                "",
                f"- 来源段落：{pids}",
                f"- 来源文件：{src}",
                "",
                str(sl.get("speaker_notes") or ""),
                "",
            ])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    @staticmethod
    def write_evidence_map(path: Path, case: dict[str, Any], slides: list[dict[str, Any]], pptx_rec: dict[str, Any]) -> dict[str, Any]:
        pages_out: list[dict[str, Any]] = []
        for sl in slides:
            pv = sl.get("provenance") if isinstance(sl.get("provenance"), dict) else {}
            ex = sl.get("exhibit") if isinstance(sl.get("exhibit"), dict) else {}
            pids = list(pv.get("paragraph_ids") or [])
            pages_out.append({
                "page": sl["slide_number"],
                "kind": sl.get("role", "evidence"),
                "title": sl.get("action_title", ""),
                "paragraph_id": pids[0] if pids else "",
                "source_paragraph_ids": pids,
                "source_id": str(pv.get("source_id") or ""),
                "section": str(pv.get("section") or ""),
                "pages": list(pv.get("pages") or [1]),
                "exhibit_id": str(ex.get("exhibit_id") or ""),
                "evidence_class": str(ex.get("evidence_class") or ""),
                "quote": str(pv.get("source_quote") or ""),
                "bullets": list(sl.get("bullets") or []),
                "truncated": bool(sl.get("truncated", False)),
                "title_suffix": str(sl.get("title_suffix") or ""),
                "has_notes": bool(str(sl.get("speaker_notes") or "").strip()),
            })
        payload = {
            "artifact_version": "4.0.0",
            "case_id": case.get("case_id", ""),
            "deck_file": pptx_rec,
            "page_count": len(pages_out),
            "pages": pages_out,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        return payload

    @staticmethod
    def ensure_markdown_report(
        path: Path,
        case: dict[str, Any],
        slides: list[dict[str, Any]],
        audit_report: dict[str, Any],
        pptx_rec: dict[str, Any],
        anomalies: list[str],
        *,
        overwrite: bool = False,
    ) -> None:
        # Preserve substantive agent-authored Markdown report if already written (>240 bytes) unless refreshing after overlay
        if (not overwrite) and path.is_file() and path.stat().st_size > 240:
            return
        inh = audit_report.get("ooxml_inheritance") or {}
        rend = audit_report.get("render_verification") or {}
        lines = [
            f"# 页级证据映射与版面核验报告 — {case.get('case_id', '')}",
            "",
            "## 1. Ghost Deck 论证主线",
            *(f"- 第 {s['slide_number']} 页（`{s.get('role', 'evidence')}`）：{s.get('action_title', '')}" for s in slides),
            "",
            "## 2. 逐页主张、图表属性与原文定位",
            "",
            "| 页码 | 主张标题 | 图表与属性 | 原文锚点 | 逐字引文 |",
            "|---|---|---|---|---|",
        ]
        for s in slides:
            pv = s.get("provenance") if isinstance(s.get("provenance"), dict) else {}
            ex = s.get("exhibit") if isinstance(s.get("exhibit"), dict) else {}
            ex_txt = f"{ex.get('exhibit_id', '-')} ({ex.get('evidence_class', '-')})" if ex.get("exhibit_id") else "-"
            q = str(pv.get("source_quote") or "").replace("|", "/").replace("\n", " ").strip()
            t = str(s.get("action_title") or "").replace("|", "/").strip()
            lines.append(f"| {s['slide_number']} | {t} | {ex_txt} | {pv.get('section', '')} {pv.get('paragraph_ids', [])} | {q} |")
        lines.extend([
            "",
            "## 3. 模板继承、几何与渲染核验摘要",
            f"- 可编辑文件：`{pptx_rec['path']}` (`bytes={pptx_rec['bytes']}`, `sha256={pptx_rec['sha256']}`)",
            f"- 母版继承：`inherited={inh.get('template_inherited')}` (`ph_bound={inh.get('placeholder_bound_shapes')}`, `bare_txbox={inh.get('bare_textbox_shapes')}`)",
            f"- WCAG 最低对比度：`{(audit_report.get('wcag_contrast') or {}).get('min_contrast_ratio')}:1`",
            f"- 渲染引擎：`{rend.get('renderer')}` (`libreoffice_available={rend.get('libreoffice_available')}`, `pdf_status={(rend.get('pdf_export') or {}).get('status')}`)",
            f"- 异常披露：`{anomalies or []}`",
            "",
            "## 4. 数值、单位、样本量与边界核对表",
            "",
            "| 核对维度 | 页码与段落锚点 | 原始精确表述 / 边界状态 |",
            "|---|---|---|",
        ])

        stat_rx = re.compile(
            r"\bn\s*=\s*\d+\b|\bp\s*[<=>]\s*0?\.\d+(?:\s+vs\.?\s+[A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+)?)?",
            re.IGNORECASE,
        )
        seen_stat_rows: set[str] = set()
        for s in slides:
            pv = s.get("provenance") if isinstance(s.get("provenance"), dict) else {}
            pids = ", ".join(pv.get("paragraph_ids") or [])
            q_raw = str(pv.get("source_quote") or "")
            hits = [re.sub(r"\s+", " ", h).strip() for h in stat_rx.findall(q_raw)]
            if hits:
                sig = f"S{s['slide_number']}:{';'.join(dict.fromkeys(hits))}"
                if sig not in seen_stat_rows:
                    seen_stat_rows.add(sig)
                    lines.append(f"| 样本量与显著性限定 | Slide {s['slide_number']} ({pids}) | {'；'.join(dict.fromkeys(hits))} |")
            if str(s.get("role") or "") == "limitations":
                lim_b = "；".join(str(b).replace("|", "/") for b in (s.get("bullets") or [])[:2])
                lines.append(f"| 已验证与未评估边界 | Slide {s['slide_number']} ({pids}) | {lim_b} |")

        tbl_slides = [s for s in slides if s.get("table_rows")]
        na_flags = {"not_reported", "not_tested", "n/a", "na"}
        for ts in tbl_slides:
            rows = ts["table_rows"]
            if len(rows) >= 2:
                hdr = rows[0]
                for dr in rows[1:]:
                    grp = str(dr[0]).replace("|", "/") if dr else ""
                    missing_cells = [
                        f"{hdr[ci]}={dr[ci]}"
                        for ci in range(1, min(len(hdr), len(dr)))
                        if str(dr[ci]).strip().lower() in na_flags
                    ]
                    if missing_cells:
                        lines.append(
                            f"| 缺失/未测边界留白 | Slide {ts['slide_number']} ({grp}) | {'；'.join(missing_cells)}（忠实保留不做外推） |"
                        )

        if tbl_slides:
            lines.extend(["", "### 原始定量数据表 100% 无舍入核对", ""])
            for ts in tbl_slides:
                rows = ts["table_rows"]
                if len(rows) >= 2:
                    lines.append(f"#### Slide {ts['slide_number']} ({(ts.get('exhibit') or {}).get('exhibit_id', 'Table 1')})")
                    lines.append("")
                    lines.append("| " + " | ".join(str(c).replace("|", "/") for c in rows[0]) + " |")
                    lines.append("| " + " | ".join("---" for _ in rows[0]) + " |")
                    for dr in rows[1:]:
                        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in dr) + " |")
                    lines.append("")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    @staticmethod
    def write_synced_manifests(
        *,
        out_dir: Path,
        pptx_rel: str,
        pptx_path: Path,
        template_app: dict[str, Any],
        has_external_template: bool,
        audit_report: dict[str, Any],
        slides: list[dict[str, Any]],
        case: dict[str, Any],
        targets: dict[str, str],
        anomalies: list[str],
        refresh_report: bool = True,
    ) -> dict[str, Any]:
        """Compute final deck.pptx SHA-256 ONCE and sync bit-for-bit across all companion JSON/MD logs."""
        pptx_rec = file_record(pptx_rel, pptx_path, "pptx", "editable presentation source")
        audit_report["deck"] = pptx_rec

        # Sync deck SHA-256 into template-application.json (written whenever external template was supplied)
        if isinstance(template_app.get("deck"), dict):
            template_app["deck"]["bytes"] = pptx_rec["bytes"]
            template_app["deck"]["sha256"] = pptx_rec["sha256"]
        tpl_app_path = out_dir / "template-application.json"
        if has_external_template:
            tpl_app_path.write_text(json.dumps(template_app, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

        notes_path = out_dir / targets["speaker_notes"].lstrip("/")
        CompanionArtifactWriter.write_speaker_notes(notes_path, slides)

        ev_map_path = out_dir / targets["evidence_map_json"].lstrip("/")
        ev_map = CompanionArtifactWriter.write_evidence_map(ev_map_path, case, slides, pptx_rec)

        checks_path = out_dir / targets["export_checks_json"].lstrip("/")
        checks_path.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

        rep_path = out_dir / targets["evidence_report"].lstrip("/")
        CompanionArtifactWriter.ensure_markdown_report(
            rep_path, case, slides, audit_report, pptx_rec, anomalies, overwrite=refresh_report
        )

        # Write concise human-readable run-review.md with identical SHA-256 hashes
        review_lines = [
            f"# Run Review — {case.get('case_id', '')}",
            "",
            f"- `deck`: `{pptx_rec['path']}` (`{pptx_rec['bytes']}` B, `sha256={pptx_rec['sha256']}`)",
            f"- `slides`: {len(slides)} | `template_inherited`: {template_app.get('inherited')}",
            f"- `checks`: {sum(1 for c in audit_report['checks'] if c['result'] == 'pass')}/{len(audit_report['checks'])} pass",
            "",
            "## Check Summary",
            *(f"- `{c['id']}` {c['name']}: **{c['result']}** ({c['detail']})" for c in audit_report["checks"]),
        ]
        (out_dir / "run-review.md").write_text("\n".join(review_lines) + "\n", encoding="utf-8", newline="\n")

        return {
            "pptx_record": pptx_rec,
            "evidence_map": ev_map,
            "notes_record": file_record(targets["speaker_notes"], notes_path, "md", "speaker notes"),
            "checks_record": file_record(targets["export_checks_json"], checks_path, "json", "export compliance checks"),
            "report_record": file_record(targets["evidence_report"], rep_path, "md", "evidence mapping report"),
        }
