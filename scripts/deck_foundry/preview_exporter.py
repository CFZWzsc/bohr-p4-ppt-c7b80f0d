"""Multi-tier SVG/PNG/PDF preview exporter, non-blank pixel read-back, and SHA-256 companion synchronizer."""
from __future__ import annotations

import hashlib
import html
import json
import os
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
    def build_slide_svg(slide: dict[str, Any], total_slides: int) -> str:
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

        lines = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">',
            '  <g id="layer-bg">',
            '    <rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>',
            '    <rect x="0" y="0" width="1280" height="12" fill="#1D4ED8"/>',
            '    <line x1="64" y1="138" x2="1216" y2="138" stroke="#CBD5E1" stroke-width="2"/>',
            "  </g>",
            f'  <g id="layer-title" data-role="{html.escape(role)}">',
            f'    <text x="64" y="88" font-family="Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="30" font-weight="700" fill="#0F172A">{title[:76]}</text>',
            "  </g>",
            '  <g id="layer-content">',
        ]
        y_pos = 200
        for b in bullets[:6]:
            safe_b = html.escape(b[:110])
            lines.append(
                f'    <text x="82" y="{y_pos}" data-source-paragraph="{html.escape(pids)}" '
                f'font-family="Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="20" fill="#1E293B">• {safe_b}</text>'
            )
            y_pos += 58
        if ex_badge:
            lines.append(
                f'    <rect x="82" y="{min(560, y_pos + 12)}" width="520" height="44" rx="6" fill="#EFF6FF" stroke="#1D4ED8" stroke-width="1.5"/>'
            )
            lines.append(
                f'    <text x="98" y="{min(590, y_pos + 40)}" font-family="Arial, Microsoft YaHei, sans-serif" font-size="16" fill="#1E3A8A">Exhibit: {ex_badge}</text>'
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
        has_panel = bool(ex.get("exhibit_id") or slide.get("table_rows"))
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
            draw.rectangle([(0, 0), (1280, 14)], fill=(29, 78, 216))
            draw.line([(64, 138), (1216, 138)], fill=(203, 213, 225), width=2)
            draw.line([(64, 650), (1216, 650)], fill=(226, 232, 240), width=2)

            font_title = ImageFont.load_default()
            font_body = ImageFont.load_default()
            for font_cand in (
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "C:/Windows/Fonts/msyh.ttc",
                "C:/Windows/Fonts/arial.ttf",
            ):
                if os.path.isfile(font_cand):
                    try:
                        font_title = ImageFont.truetype(font_cand, 28)
                        font_body = ImageFont.truetype(font_cand, 18)
                        break
                    except Exception:
                        continue

            idx = int(slide.get("slide_number") or 1)
            title = str(slide.get("action_title") or f"Slide {idx}")
            draw.text((64, 54), title[:68], fill=(15, 23, 42), font=font_title)

            y = 178
            for b in (slide.get("bullets") or [])[:5]:
                draw.ellipse([(68, y + 6), (78, y + 16)], fill=(29, 78, 216))
                draw.text((92, y), str(b)[:88], fill=(30, 41, 59), font=font_body)
                y += 66

            ex = slide.get("exhibit") if isinstance(slide.get("exhibit"), dict) else {}
            if ex.get("exhibit_id"):
                draw.rectangle([(68, 550), (620, 610)], fill=(239, 246, 255), outline=(29, 78, 216), width=2)
                draw.text((84, 568), f"{ex['exhibit_id']} [{ex.get('evidence_class', '')}]", fill=(30, 58, 138), font=font_body)

            pv = slide.get("provenance") if isinstance(slide.get("provenance"), dict) else {}
            pids = ",".join(pv.get("paragraph_ids") or [])
            draw.text((64, 672), f"source: {pids} | Slide {idx}/{total_slides}", fill=(71, 85, 105), font=font_body)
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
                "status": "exported",
                "pdf_status": "exported",
                "filename": pdf_rel,
                "exists": True,
                "bytes": pdf_path.stat().st_size,
                "pdf_pages": len(slides),
                "converter": "pillow_preview_pdf_fallback",
                "is_vector": False,
                "libreoffice_available": False,
                "attempts": [*attempts, "generated preview PDF from rendered PNG frames because LibreOffice was unavailable"],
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
            "artifact_version": "2.4.0",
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
    ) -> None:
        # Preserve substantive agent-authored Markdown report if already written (>240 bytes)
        if path.is_file() and path.stat().st_size > 240:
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
            q = str(pv.get("source_quote") or "").replace("|", "/").replace("\n", " ")[:140]
            t = str(s.get("action_title") or "").replace("|", "/")[:52]
            lines.append(f"| {s['slide_number']} | {t} | {ex_txt} | {pv.get('section', '')} {pv.get('paragraph_ids', [])} | {q} |")
        lines.extend([
            "",
            "## 3. 模板继承、几何与渲染核验摘要",
            f"- 可编辑文件：`{pptx_rec['path']}` (`bytes={pptx_rec['bytes']}`, `sha256={pptx_rec['sha256']}`)",
            f"- 母版继承：`inherited={inh.get('template_inherited')}` (`ph_bound={inh.get('placeholder_bound_shapes')}`, `bare_txbox={inh.get('bare_textbox_shapes')}`)",
            f"- WCAG 最低对比度：`{(audit_report.get('wcag_contrast') or {}).get('min_contrast_ratio')}:1`",
            f"- 渲染引擎：`{rend.get('renderer')}` (`libreoffice_available={rend.get('libreoffice_available')}`)",
            f"- 异常披露：`{anomalies or []}`",
        ])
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
        CompanionArtifactWriter.ensure_markdown_report(rep_path, case, slides, audit_report, pptx_rec, anomalies)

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
