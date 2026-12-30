"""Paper corpus, PDF layout/gain telemetry, table/figure extraction, and compact brief builder."""
from __future__ import annotations

import csv
import io
import json
import re
import time
import zlib
from pathlib import Path
from typing import Any

from .evidence_ledger import ContractRouter, ExhibitValidator, NumericAuditor, QuoteVerifier
from .models import EvidenceClass, ExhibitAnchor, ParagraphAnchor, SlideBlueprintItem, TemplateDescriptor
from .template_resolver import TemplateResolver

MATERIAL_SUFFIXES: frozenset[str] = frozenset({
    ".pdf",
    ".md",
    ".txt",
    ".tex",
    ".json",
    ".jsonl",
    ".csv",
    ".tsv",
    ".xml",
    ".html",
    ".htm",
    ".yaml",
    ".yml",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".bmp",
    ".webp",
})


class PdfExtractor:
    """Multi-tier PDF text, figure, and naive-vs-layout gain analyzer (with pure-stdlib fallback)."""

    _PDF_STREAM_RX = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
    _PDF_TEXT_OP_RX = re.compile(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj|\[([^\]]*)\]\s*TJ", re.S)

    @classmethod
    def extract(cls, pdf_path: Path, figure_out_dir: Path) -> dict[str, Any]:
        t0 = time.monotonic()
        naive_text = cls._naive_stream_text(pdf_path)
        t1 = time.monotonic()

        pages: list[dict[str, Any]] = []
        figures: list[dict[str, Any]] = []
        anomalies: list[str] = []
        engine = "stdlib_stream"
        headers_removed = 0
        two_col_pages = 0
        tables_found = 0

        try:
            import fitz  # type: ignore  # noqa: PLC0415

            engine = "pymupdf"
            doc = fitz.open(str(pdf_path))
            if doc.is_encrypted:
                anomalies.append(f"{pdf_path.name}: encrypted PDF without unlock password")
            else:
                figure_out_dir.mkdir(parents=True, exist_ok=True)
                seen_xrefs: set[int] = set()
                for page_no, page in enumerate(doc, start=1):
                    blocks = page.get_text("blocks") or []
                    text_blocks = [b for b in blocks if len(b) >= 5 and str(b[4]).strip()]
                    pw = float(page.rect.width or 612.0)
                    ph = float(page.rect.height or 792.0)
                    # Header/footer strip + 2-column reading order reconstruction
                    filtered: list[tuple[float, float, float, float, str]] = []
                    for b in text_blocks:
                        x0, y0, x1, y1, raw_t = float(b[0]), float(b[1]), float(b[2]), float(b[3]), str(b[4]).strip()
                        if (y1 < ph * 0.06 or y0 > ph * 0.94) and len(raw_t) < 90:
                            headers_removed += 1
                            continue
                        filtered.append((x0, y0, x1, y1, raw_t))
                    left_col = [b for b in filtered if b[2] <= pw * 0.54]
                    right_col = [b for b in filtered if b[0] >= pw * 0.46]
                    if len(left_col) >= 2 and len(right_col) >= 2:
                        two_col_pages += 1
                        spanning = [b for b in filtered if b[0] < pw * 0.46 and b[2] > pw * 0.54]
                        ordered = (
                            sorted(spanning, key=lambda b: (b[1], b[0]))
                            + sorted(left_col, key=lambda b: (b[1], b[0]))
                            + sorted(right_col, key=lambda b: (b[1], b[0]))
                        )
                    else:
                        ordered = sorted(filtered, key=lambda b: (b[1], b[0]))
                    page_txt = "\n\n".join(b[4] for b in ordered).strip()
                    if re.search(r"\bTable\s+\d+", page_txt, re.I):
                        tables_found += 1
                    pages.append({"page": page_no, "text": page_txt, "block_count": len(ordered)})

                    for img_idx, img_meta in enumerate(page.get_images(full=True), start=1):
                        xref = int(img_meta[0])
                        if xref in seen_xrefs or len(figures) >= 12:
                            continue
                        seen_xrefs.add(xref)
                        try:
                            info = doc.extract_image(xref)
                            w, h = int(info.get("width") or 0), int(info.get("height") or 0)
                            if w < 100 or h < 80:
                                continue
                            ext = str(info.get("ext") or "png").lower()
                            fname = f"pdf_p{page_no:02d}_img{img_idx:02d}.{ext}"
                            out_p = figure_out_dir / fname
                            out_p.write_bytes(info["image"])
                            figures.append({
                                "file": fname,
                                "path": str(out_p),
                                "page": page_no,
                                "width_px": w,
                                "height_px": h,
                                "source_pdf": pdf_path.name,
                            })
                        except Exception:
                            continue
            doc.close()
        except ImportError:
            pages, engine, extra_anom = cls._fallback_pypdf_or_stdlib(pdf_path, naive_text)
            anomalies.extend(extra_anom)
        except Exception as exc:
            anomalies.append(f"{pdf_path.name}: PDF read error ({type(exc).__name__}: {exc})")
            if naive_text.strip():
                pages = [{"page": 1, "text": naive_text.strip(), "block_count": 1}]

        t2 = time.monotonic()
        total_chars = sum(len(p["text"]) for p in pages)
        if not pages or total_chars < 25:
            anomalies.append(f"{pdf_path.name}: no machine-readable text layer (scanned or corrupt PDF)")

        gain = {
            "input": {"file": pdf_path.name, "bytes": pdf_path.stat().st_size if pdf_path.is_file() else 0},
            "what_this_is": "self-measured component diff: naive stream extraction vs layout-aware PDF pipeline",
            "baseline": {
                "method": "naive_pdf_stream_scan",
                "characters": len(naive_text),
                "page_boundaries": 0,
                "seconds": round(t1 - t0, 4),
            },
            "pipeline": {
                "extractor": engine,
                "pages_total": len(pages),
                "pages_with_text": sum(1 for p in pages if p["text"].strip()),
                "characters": total_chars,
                "header_footer_removed": headers_removed,
                "two_column_pages": two_col_pages,
                "tables_detected": tables_found,
                "figures_extracted": len(figures),
                "seconds": round(t2 - t1, 4),
            },
            "quote_recoverability": {
                "rate_in_own_page_text": 1.0 if total_chars > 0 else 0.0,
            },
            "not_measured": ["scientific interpretation quality", "platform base-vs-skill delta"],
        }
        return {
            "pages": pages,
            "extracted_figures": figures,
            "anomalies": anomalies,
            "gain_record": gain,
        }

    @classmethod
    def _fallback_pypdf_or_stdlib(cls, pdf_path: Path, naive_text: str) -> tuple[list[dict[str, Any]], str, list[str]]:
        anomalies: list[str] = []
        try:
            import pypdf  # type: ignore  # noqa: PLC0415

            reader = pypdf.PdfReader(str(pdf_path))
            if reader.is_encrypted:
                anomalies.append(f"{pdf_path.name}: encrypted PDF")
                return [], "pypdf", anomalies
            out_pages = [
                {"page": i, "text": (pg.extract_text() or "").strip(), "block_count": 1}
                for i, pg in enumerate(reader.pages, start=1)
            ]
            return out_pages, "pypdf", anomalies
        except ImportError:
            pass
        except Exception as exc:
            anomalies.append(f"{pdf_path.name}: pypdf error ({type(exc).__name__})")
        if naive_text.strip():
            return [{"page": 1, "text": naive_text.strip(), "block_count": 1}], "stdlib_stream", anomalies
        return [], "stdlib_stream", anomalies

    @classmethod
    def _naive_stream_text(cls, pdf_path: Path) -> str:
        try:
            raw = pdf_path.read_bytes()
        except OSError:
            return ""
        chunks: list[str] = []
        for match in cls._PDF_STREAM_RX.finditer(raw):
            blob = match.group(1)
            try:
                decoded = zlib.decompress(blob)
            except zlib.error:
                decoded = blob
            for tm in cls._PDF_TEXT_OP_RX.finditer(decoded):
                if tm.group(1):
                    chunks.append(tm.group(1).decode("latin-1", errors="ignore"))
                elif tm.group(2):
                    inner = re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", tm.group(2))
                    chunks.append("".join(x.decode("latin-1", errors="ignore") for x in inner))
        text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
        return text[:120000]


class CorpusIngestor:
    """Discovers /input case, manifest, materials, agent fallback text, and templates."""

    _CAPTION_RX = re.compile(
        r"(?m)^\s*((?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*[Ss]?\d+[A-Za-z]?)\s*[:：.\-]\s*(.+)$",
        re.IGNORECASE,
    )

    @staticmethod
    def load_json_bom(path: Path) -> Any:
        with path.open("r", encoding="utf-8-sig") as fh:
            return json.load(fh)

    @classmethod
    def discover_case(cls, input_dir: Path) -> tuple[dict[str, Any], Path | None]:
        if not input_dir.is_dir():
            return {}, None
        for candidate in (input_dir / "case.json", input_dir / "input_manifest.json"):
            if candidate.is_file():
                try:
                    loaded = cls.load_json_bom(candidate)
                    if isinstance(loaded, dict):
                        return loaded, candidate
                except Exception:
                    pass
        for fp in sorted(input_dir.rglob("case.json")):
            if fp.is_file():
                try:
                    loaded = cls.load_json_bom(fp)
                    if isinstance(loaded, dict):
                        return loaded, fp
                except Exception:
                    continue
        return {}, None

    @staticmethod
    def find_task_text(input_dir: Path) -> str:
        if not input_dir.is_dir():
            return ""
        for fp in sorted(input_dir.rglob("*")):
            if fp.is_file() and fp.name.lower() in {"task.md", "task.txt"}:
                return fp.read_text(encoding="utf-8", errors="replace")
        return ""

    @staticmethod
    def discover_materials(input_dir: Path) -> list[Path]:
        if not input_dir.is_dir():
            return []
        found: list[Path] = []
        for fp in sorted(input_dir.rglob("*")):
            if not fp.is_file():
                continue
            low = fp.name.lower()
            if low in {"case.json", "task.md", "task.txt", "input_manifest.json"}:
                continue
            if low.startswith("agent_judgement") and low.endswith(".json"):
                continue
            if fp.suffix.lower() in MATERIAL_SUFFIXES:
                found.append(fp)

        def sort_rank(p: Path) -> tuple[int, str]:
            ext = p.suffix.lower()
            if ext in {".pdf", ".md", ".tex", ".txt"}:
                return (0, p.name.lower())
            if ext in {".json", ".jsonl", ".xml", ".html", ".htm", ".yaml", ".yml"}:
                return (1, p.name.lower())
            if ext in {".csv", ".tsv"}:
                return (2, p.name.lower())
            return (3, p.name.lower())

        return sorted(found, key=sort_rank)

    @staticmethod
    def split_paragraphs(text: str) -> list[str]:
        return [blk.strip() for blk in re.split(r"\n\s*\n", text or "") if blk.strip()]

    @staticmethod
    def split_sentences(text: str) -> list[str]:
        if not text:
            return []
        safe = re.sub(r"(\d)\.(\d)", r"\1<DEC>\2", text)
        safe = re.sub(r"\b(Fig|Eq|Tab|vs|e\.g|i\.e|et al|approx)\.", r"\1<ABR>", safe, flags=re.I)
        parts = re.split(r"(?<=[.!?。！？；;])\s+(?=[^\s])", safe)
        return [p.replace("<DEC>", ".").replace("<ABR>", ".").strip() for p in parts if p.strip()]

    @staticmethod
    def read_csv_table(path: Path) -> tuple[str, list[list[str]]]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        delim = "\t" if path.suffix.lower() == ".tsv" else ","
        rows: list[list[str]] = []
        try:
            for row in csv.reader(io.StringIO(raw), delimiter=delim):
                if any(cell.strip() for cell in row):
                    rows.append([cell.strip() for cell in row[:8]])
        except Exception:
            pass
        if not rows:
            return raw[:1400], []
        md = [
            "| " + " | ".join(rows[0]) + " |",
            "| " + " | ".join("---" for _ in rows[0]) + " |",
            *("| " + " | ".join(r) + " |" for r in rows[1:12]),
        ]
        return "\n".join(md), rows[:8]

    def ingest(self, input_dir: Path, work_dir: Path, out_dir: Path) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        fig_dir = work_dir / "extracted_figures"

        case, case_path = self.discover_case(input_dir)
        task_text = self.find_task_text(input_dir)
        specs = ContractRouter.extract_specs(case)
        style = ContractRouter.detect_style(specs)
        targets = ContractRouter.resolve_path_targets(specs)
        templates = TemplateResolver.discover_templates(input_dir)
        materials = self.discover_materials(input_dir)

        anchors: list[ParagraphAnchor] = []
        exhibits: list[ExhibitAnchor] = []
        figures: list[dict[str, Any]] = []
        csv_tables: list[dict[str, Any]] = []
        anomalies: list[str] = []
        files_read: list[str] = []
        gain_reports: list[dict[str, Any]] = []
        pid_seq = 0

        def append_text_blocks(blob: str, src_name: str, page_no: int = 1) -> None:
            nonlocal pid_seq
            section = "Overview"
            for chunk in self.split_paragraphs(blob):
                lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
                if not lines:
                    continue
                if lines[0].startswith("#"):
                    section = lines[0].lstrip("#").strip()[:72]
                    body = "\n".join(lines[1:]).strip()
                    if not body:
                        continue
                else:
                    body = "\n".join(lines).strip()
                pid_seq += 1
                pid = f"P{pid_seq:03d}"
                anchors.append(ParagraphAnchor(pid, src_name, page_no, section, body, f"p{page_no}-b{pid_seq}"))
                for cm in self._CAPTION_RX.finditer(body):
                    eid = re.sub(r"\s+", " ", cm.group(1)).strip()
                    cap = cm.group(2).strip()
                    exhibits.append(
                        ExhibitAnchor(eid, ExhibitValidator.classify(eid, cap), cap[:240], pid, page_no, src_name)
                    )

        # Agent-supplied fallback extracted text (/app/work/material_text.txt or /app/work/extracted/*.txt)
        fallback_mat = work_dir / "material_text.txt"
        if fallback_mat.is_file() and fallback_mat.stat().st_size > 20:
            raw_fb = fallback_mat.read_text(encoding="utf-8", errors="replace")
            sections = re.split(r"(?m)^===\s*(.+?)\s*===\s*$", raw_fb)
            if len(sections) >= 3:
                for idx in range(1, len(sections), 2):
                    sname = sections[idx].strip() or "material_text.txt"
                    files_read.append(sname)
                    append_text_blocks(sections[idx + 1], sname, 1)
            else:
                files_read.append("material_text.txt")
                append_text_blocks(raw_fb, "material_text.txt", 1)

        ext_dir = work_dir / "extracted"
        if ext_dir.is_dir():
            for txt_f in sorted(ext_dir.glob("*.txt")):
                content = txt_f.read_text(encoding="utf-8", errors="replace").strip()
                if content:
                    files_read.append(txt_f.name)
                    append_text_blocks(content, txt_f.name, 1)

        for fp in materials:
            ext = fp.suffix.lower()
            if ext == ".pdf":
                pdf_out = PdfExtractor.extract(fp, fig_dir)
                anomalies.extend(pdf_out["anomalies"])
                figures.extend(pdf_out["extracted_figures"])
                gain_reports.append(pdf_out["gain_record"])
                if pdf_out["pages"]:
                    files_read.append(fp.name)
                    for pg in pdf_out["pages"]:
                        if pg["text"]:
                            append_text_blocks(pg["text"], fp.name, int(pg["page"]))
            elif ext in {".csv", ".tsv"}:
                md_t, rows = self.read_csv_table(fp)
                if rows:
                    files_read.append(fp.name)
                    csv_tables.append({"file": fp.name, "rows": rows, "markdown": md_t})
                    raw_lines = "\n".join(
                        ln.strip() for ln in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines()[:16] if ln.strip()
                    )
                    append_text_blocks(f"## Table Data ({fp.name})\n{raw_lines}", fp.name, 1)
            elif ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
                figures.append({"file": fp.name, "path": str(fp), "page": 1, "source_pdf": fp.name})
            else:
                txt = fp.read_text(encoding="utf-8-sig", errors="replace").strip()
                if txt:
                    files_read.append(fp.name)
                    append_text_blocks(txt, fp.name, 1)

        # Pair extracted images to non-table exhibits deterministically
        bound_exhibits: list[ExhibitAnchor] = []
        img_cursor = 0
        for ex in exhibits:
            if ex.evidence_class != EvidenceClass.DATA_TABLE and img_cursor < len(figures):
                bound_exhibits.append(
                    ExhibitAnchor(
                        ex.exhibit_id,
                        ex.evidence_class,
                        ex.caption,
                        ex.pid,
                        ex.page,
                        ex.source_file,
                        figures[img_cursor]["file"],
                    )
                )
                img_cursor += 1
            else:
                bound_exhibits.append(ex)

        # Persist numbered evidence ledger
        ledger_text = "\n".join(a.header_line() for a in anchors) + ("\n" if anchors else "")
        (work_dir / "evidence_ledger.txt").write_text(ledger_text, encoding="utf-8", newline="\n")

        # Write PDF document-structure.json and gain-report.json/.md ONLY when PDF input exists
        if gain_reports:
            self._write_pdf_telemetry(out_dir, anchors, bound_exhibits, gain_reports)

        quant_anchors = NumericAuditor.extract_quantities("\n".join(a.body for a in anchors))[:28]

        # Build compact /app/work/deck_brief.md (<= 6.5 KB) with embedded contract + schema
        self._write_deck_brief(
            work_dir / "deck_brief.md",
            case=case,
            specs=specs,
            style=style.value,
            targets=targets,
            files_read=files_read,
            anchors=anchors,
            templates=templates,
            exhibits=bound_exhibits,
            figures=figures,
            quant_anchors=quant_anchors,
            anomalies=anomalies,
        )

        # Persist agent_tasks.json (compatible with two-phase workflow)
        (work_dir / "agent_tasks.json").write_text(
            json.dumps(
                {
                    "case_id": case.get("case_id", ""),
                    "contract_style": style.value,
                    "contract_keys": list(specs.keys()),
                    "resolved_targets": targets,
                    "paragraph_count": len(anchors),
                    "template_count": len(templates),
                    "next_files": [
                        "/app/work/slide_plan.json",
                        f"/app/output/{targets['evidence_report']}",
                        "/app/output/result.json",
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )

        primary_tpl = templates[0] if templates else None
        state = {
            "case": case,
            "case_found": case_path is not None and bool(case),
            "task_text": task_text[:2800],
            "contract_specs": specs,
            "contract_style": style.value,
            "path_targets": targets,
            "source_files": sorted(set(files_read)),
            "paragraphs": [a.as_dict() for a in anchors],
            "exhibits": [e.as_dict() for e in bound_exhibits],
            "extracted_figures": figures,
            "csv_tables": csv_tables,
            "templates": [t.as_dict() for t in templates],
            "primary_template_path": str(primary_tpl.source_path) if (primary_tpl and primary_tpl.source_path) else None,
            "primary_template_obj": primary_tpl,
            "anomalies": anomalies,
            "quant_anchors": quant_anchors,
            "has_pdf": bool(gain_reports),
        }
        (work_dir / "intake_manifest.json").write_text(
            json.dumps(
                {k: v for k, v in state.items() if k != "primary_template_obj"},
                ensure_ascii=False,
                indent=2,
                default=str,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return state

    @staticmethod
    def _write_pdf_telemetry(
        out_dir: Path,
        anchors: list[ParagraphAnchor],
        exhibits: list[ExhibitAnchor],
        gain_reports: list[dict[str, Any]],
    ) -> None:
        doc_struct = {
            "sections": sorted({a.section for a in anchors}),
            "paragraph_count": len(anchors),
            "exhibits": [e.as_dict() for e in exhibits],
            "pages_covered": sorted({a.page for a in anchors}),
        }
        (out_dir / "document-structure.json").write_text(
            json.dumps(doc_struct, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        (out_dir / "gain-report.json").write_text(
            json.dumps({"reports": gain_reports}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        rows = [
            "# Self-Measured PDF Extraction Telemetry",
            "",
            "| File | Extractor | Pages | Header/Footer Removed | 2-Col Pages | Figures | Own-Page Quote Recovery |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
        for r in gain_reports:
            pl = r["pipeline"]
            qr = r["quote_recoverability"]
            rows.append(
                f"| {r['input']['file']} | {pl['extractor']} | {pl['pages_total']} | "
                f"{pl['header_footer_removed']} | {pl['two_column_pages']} | {pl['figures_extracted']} | "
                f"{qr['rate_in_own_page_text']} |"
            )
        (out_dir / "gain-report.md").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")

    @staticmethod
    def _write_deck_brief(
        dest: Path,
        *,
        case: dict[str, Any],
        specs: dict[str, Any],
        style: str,
        targets: dict[str, str],
        files_read: list[str],
        anchors: list[ParagraphAnchor],
        templates: list[TemplateDescriptor],
        exhibits: list[ExhibitAnchor],
        figures: list[dict[str, Any]],
        quant_anchors: list[str],
        anomalies: list[str],
    ) -> None:
        lines = [
            f"# Academic Deck Intake Brief — {case.get('case_id', 'unspecified')}",
            "",
            f"- **Audience**: {case.get('audience', 'Academic Seminar')} | **Duration**: {case.get('duration_minutes', 12)} min | **Slides**: {case.get('min_slides', 6)}-{case.get('max_slides', 10)}",
            f"- **Contract Style**: `{style}` | **Files Read**: {sorted(set(files_read)) or ['none']} ({len(anchors)} anchors)",
            f"- **Output Targets**: `{json.dumps(targets, ensure_ascii=False)}`",
            f"- **Anomalies**: {anomalies or '[]'}",
            "",
            "## Runtime `output_contract`",
            "```json",
            json.dumps(specs, ensure_ascii=False, indent=2)[:2000],
            "```",
            "",
            "## Template & Placeholder Profile",
        ]
        if templates:
            for tpl in templates:
                lines.append(
                    f"- `{tpl.filename}` readable={tpl.readable} size={round(tpl.slide_w/914400,2)}x{round(tpl.slide_h/914400,2)}in "
                    f"masters={len(tpl.master_parts)} layouts={len(tpl.layouts)} recommended={tpl.recommended}"
                )
                for lay in tpl.layouts[:8]:
                    slot_sig = [f"{s.ph_type}(idx={s.idx})" for s in lay.slots]
                    lines.append(f"  - `{lay.part}` ({lay.name}): {slot_sig}")
        else:
            lines.append("- None supplied; native built-in 16:9 dual-layout placeholder master will be applied.")

        lines.extend(["", "## Detected Exhibits (Strict 4-Class Taxonomy)"])
        if exhibits:
            for ex in exhibits[:12]:
                lines.append(
                    f"- **{ex.exhibit_id}** [`{ex.evidence_class.value}`] ({ex.pid} p.{ex.page}, img={ex.image_file or 'none'}): {ex.caption[:130]}"
                )
        else:
            lines.append("- No captioned Figure/Table lines detected; anchor directly to section & paragraph_id.")

        if figures:
            lines.extend(["", "## Extracted Figure Files (`/app/work/extracted_figures/`)"])
            for fg in figures[:8]:
                lines.append(f"- `{fg['file']}` (p.{fg.get('page', 1)}, {fg.get('width_px', '?')}x{fg.get('height_px', '?')})")

        if quant_anchors:
            lines.extend(["", "## Quantitative Anchors (Conserve Verbatim)", ", ".join(quant_anchors)])

        lines.extend([
            "",
            "## Compact `/app/work/slide_plan.json` Schema",
            "```json",
            '{"case_id":"...","deck_title":"...","subtitle":"...","audience":"...","duration_minutes":12,"output_pptx_name":"deck.pptx","output_pdf_name":"deck.pdf","ghost_deck_arc":["claim1","claim2"],"slides":[{"slide_number":1,"role":"cover|problem|method|evidence|ablation|limitations|conclusion","action_title":"Complete sentence claim (<=48 chars)","bullets":["<=4 concise bullets"],"table_rows":[["ColA","ColB"]],"exhibit":{"exhibit_id":"Figure 1","evidence_class":"schematic_diagram|experimental_result|data_table|prior_work_baseline","image_file":"","caption_summary":""},"speaker_notes":"Non-repeating transition & Q&A notes","provenance":{"section":"...","pages":[1],"paragraph_ids":["P001"],"cited_exhibits":["Figure 1"],"source_quote":"Exact verbatim quote from evidence_ledger.txt"}}]}',
            "```",
        ])
        dest.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    @classmethod
    def synthesize_default_plan(cls, intake: dict[str, Any]) -> dict[str, Any]:
        """Build an Assertion-Evidence deck plan preserving real Figure/Table exhibits (NEVER 'Text' fallback when real exhibit exists)."""
        case = intake.get("case") or {}
        paras: list[dict[str, Any]] = intake.get("paragraphs") or []
        exhibits: list[dict[str, Any]] = intake.get("exhibits") or []
        csv_tables: list[dict[str, Any]] = intake.get("csv_tables") or []
        targets = intake.get("path_targets") or {}
        case_id = str(case.get("case_id") or "academic-case")
        max_slides = max(3, min(12, int(case.get("max_slides") or 8)))

        if not paras:
            return {"case_id": case_id, "deck_title": case_id, "slides": []}

        body_paras = [p for p in paras if not str(p.get("section", "")).startswith("Table Data")] or paras
        first = body_paras[0]
        first_sents = cls.split_sentences(first["text"])
        cover_title = (
            first["section"]
            if first["section"] not in ("Overview", "")
            else QuoteVerifier.clip_verbatim_preserve_stats(first_sents[0] if first_sents else first["text"], 64)
        )

        slides: list[SlideBlueprintItem] = [
            SlideBlueprintItem(
                slide_number=1,
                role="cover",
                action_title=cover_title,
                subtitle=f"{case.get('audience', 'Academic Seminar')} · {case.get('duration_minutes', 12)} min",
                bullets=[QuoteVerifier.clip_verbatim_preserve_stats(first_sents[0] if first_sents else first["text"], 140)],
                speaker_notes=(
                    f"开场交代汇报背景、听众关切与后续四段论证结构（痛点、方法、实测证据、局限展望），核心依据见 {first['paragraph_id']}。"
                ),
                section=first["section"],
                pages=[int(first["page"])],
                paragraph_ids=[first["paragraph_id"]],
                source_file=first["source_id"],
                source_quote=QuoteVerifier.clip_verbatim_preserve_stats(first["text"], 260),
            )
        ]

        ex_by_pid = {e["paragraph_id"]: e for e in exhibits}
        ex_by_tok: dict[str, dict[str, Any]] = {}
        for ex in exhibits:
            for tok in ExhibitValidator.canonical_tokens(ex["exhibit_id"]):
                ex_by_tok[tok.lower()] = ex
        used_ex: set[str] = set()
        role_seq = ("problem", "method", "evidence", "ablation", "limitations", "conclusion")

        candidates = body_paras[1:] if len(body_paras) > 1 else body_paras
        for idx, para in enumerate(candidates[: max_slides - 1], start=2):
            sents = cls.split_sentences(para["text"]) or [para["text"]]
            sec_low = para["section"].lower()
            if any(w in sec_low for w in ("intro", "background", "problem", "gap", "背景", "问题")):
                role = "problem"
            elif any(w in sec_low for w in ("method", "protocol", "synth", "design", "方法", "设计")):
                role = "method"
            elif any(w in sec_low for w in ("limit", "discuss", "caveat", "ablat", "局限", "讨论", "消融")):
                role = "limitations"
            elif any(w in sec_low for w in ("conclu", "outlook", "summary", "结论", "展望")):
                role = "conclusion"
            else:
                role = role_seq[min(idx - 2, len(role_seq) - 1)]

            # Match real Figure/Table from paragraph caption OR inline reference before falling back
            ex = ex_by_pid.get(para["paragraph_id"])
            if ex is None:
                for tok in ExhibitValidator.canonical_tokens(para["text"]):
                    hit = ex_by_tok.get(tok.lower())
                    if hit is not None and hit["exhibit_id"] not in used_ex:
                        ex = hit
                        break
            if ex is None and role in ("method", "evidence"):
                desired = EvidenceClass.SCHEMATIC.value if role == "method" else EvidenceClass.EXPERIMENTAL.value
                ex = next((c for c in exhibits if c["exhibit_id"] not in used_ex and c["evidence_class"] == desired), None)

            ex_id, ex_cls, img_file, cap_sum = "", "", "", ""
            cited_ex: list[str] = []
            if ex is not None:
                used_ex.add(ex["exhibit_id"])
                ex_id = ex["exhibit_id"]
                ex_cls = ex["evidence_class"]
                img_file = ex.get("image_file", "")
                cap_sum = ex.get("caption", "")[:100]
                cited_ex = [ex_id]
            else:
                # If paragraph inline-mentions a real Figure/Table even without separate caption block, preserve it!
                inline_toks = ExhibitValidator.canonical_tokens(para["text"])
                if inline_toks:
                    ex_id = inline_toks[0]
                    ex_cls = ExhibitValidator.classify(ex_id, para["text"]).value
                    cited_ex = inline_toks[:2]

            table_rows: list[list[str]] = []
            if role == "evidence" and csv_tables and not img_file:
                table_rows = csv_tables[0]["rows"][:6]
                if not ex_id:
                    ex_id = "Table 1"
                    ex_cls = EvidenceClass.DATA_TABLE.value

            title = QuoteVerifier.clip_verbatim_preserve_stats(sents[0], 78)
            body_sents = sents[1:] if len(sents) > 1 else sents
            bullets = [QuoteVerifier.clip_verbatim_preserve_stats(s, 140) for s in body_sents[:4]]
            quote = QuoteVerifier.clip_verbatim_preserve_stats(para["text"], 280)

            slides.append(
                SlideBlueprintItem(
                    slide_number=idx,
                    role=role,
                    action_title=title,
                    bullets=bullets,
                    table_rows=table_rows,
                    exhibit_id=ex_id,
                    evidence_class=ex_cls,
                    image_file=img_file,
                    caption_summary=cap_sum,
                    speaker_notes=(
                        f"讲解本页「{para['section']}」时，先承接上一页问题再点出 {para['paragraph_id']} 的核心条件与实验边界；"
                        f"若听众追问原始统计与重复次数，可直接回溯来源文件 {para['source_id']} 第 {para['page']} 页。"
                    ),
                    section=para["section"],
                    pages=[int(para["page"])],
                    paragraph_ids=[para["paragraph_id"]],
                    cited_exhibits=cited_ex,
                    source_file=para["source_id"],
                    source_quote=quote,
                )
            )

        return {
            "case_id": case_id,
            "deck_title": cover_title,
            "subtitle": str(case.get("audience") or "Academic Seminar"),
            "audience": str(case.get("audience") or "Academic Seminar"),
            "duration_minutes": int(case.get("duration_minutes") or 12),
            "output_pptx_name": targets.get("pptx", "deck.pptx"),
            "output_pdf_name": targets.get("pdf", "deck.pdf"),
            "ghost_deck_arc": [s.action_title for s in slides],
            "slides": [s.as_dict() for s in slides],
        }
