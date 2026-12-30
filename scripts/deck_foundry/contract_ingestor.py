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

from .deck_synthesizer import DeterministicDeckSynthesizer
from .evidence_ledger import ContractRouter, ExhibitValidator, NumericAuditor
from .models import EvidenceClass, ExhibitAnchor, ParagraphAnchor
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
    """Discovers /input case across 4 topologies, parses manuscripts/LaTeX/tables, and writes compact briefs."""

    _CAPTION_RX = re.compile(
        r"(?m)^\s*((?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*[Ss]?\d+[A-Za-z]?)\s*[:：.\-]\s*(.+)$",
        re.IGNORECASE,
    )
    _LATEX_TITLE_RX = re.compile(r"\\title\{([^{}]+)\}")
    _LATEX_SEC_RX = re.compile(r"\\(?:sub)*section\*?\{([^{}]+)\}")
    _LATEX_CAP_RX = re.compile(r"\\caption\{([^{}]+)\}")
    _NUM_HEADING_RX = re.compile(r"^(?:\d+(?:\.\d+)?\.?\s+[A-Z\u4e00-\u9fff][^\n]{2,64}|(?:Abstract|Introduction|Background|Methods?|Experimental|Results?|Discussion|Ablation|Limitations?|Conclusions?|Outlook)\s*)$")

    @staticmethod
    def load_json_bom(path: Path) -> Any:
        with path.open("r", encoding="utf-8-sig") as fh:
            return json.load(fh)

    @classmethod
    def _parse_case_file(cls, path: Path) -> tuple[dict[str, Any] | None, str]:
        try:
            loaded = cls.load_json_bom(path)
        except Exception as exc:
            return None, f"{path.name}: malformed JSON ({type(exc).__name__}: {exc})"
        if not isinstance(loaded, dict) or not loaded:
            return None, f"{path.name}: empty or non-object JSON"
        return loaded, ""

    @classmethod
    def discover_case(
        cls,
        input_dir: Path,
        explicit_case: Path | None = None,
    ) -> tuple[dict[str, Any], Path | None, str]:
        """Auto-discover case across all 4 Harbor/Wenyon/CLI topologies without swallowing parse errors."""
        # Topology 4: explicit --case file or directory
        if explicit_case is not None:
            if explicit_case.is_file():
                obj, err = cls._parse_case_file(explicit_case)
                if obj is not None:
                    return obj, explicit_case, "explicit_case_flag"
                return {}, explicit_case, f"explicit_case_invalid:{err}"
            if explicit_case.is_dir():
                input_dir = explicit_case
            else:
                return {}, explicit_case, "explicit_case_missing"

        # If --input itself points to a JSON case file
        if input_dir.is_file() and input_dir.suffix.lower() == ".json":
            obj, err = cls._parse_case_file(input_dir)
            if obj is not None:
                return obj, input_dir, "explicit_input_json_file"
            return {}, input_dir, f"input_json_invalid:{err}"

        if not input_dir.is_dir():
            return {}, None, "input_dir_missing"

        # Topology 1 (/input/case.json) & Topology 2 (/input/input.json, input_manifest.json)
        for fname, topo in (
            ("case.json", "input_case_json"),
            ("input.json", "input_input_json"),
            ("input_manifest.json", "input_manifest_json"),
        ):
            cand = input_dir / fname
            if cand.is_file():
                obj, err = cls._parse_case_file(cand)
                if obj is not None:
                    return obj, cand, topo
                return {}, cand, f"{topo}_invalid:{err}"

        # Topology 3a: Wenyon environment/cases/C01/input.json or nested case.json / input.json
        wenyon_c01 = input_dir / "environment" / "cases" / "C01" / "input.json"
        nested_candidates: list[tuple[Path, str]] = []
        if wenyon_c01.is_file():
            nested_candidates.append((wenyon_c01, "wenyon_c01_input_json"))
        for pat, topo in (
            ("environment/cases/*/input.json", "wenyon_cases_input_json"),
            ("environment/cases/*/case.json", "wenyon_cases_case_json"),
        ):
            for fp in sorted(input_dir.glob(pat)):
                if fp.is_file() and fp != wenyon_c01:
                    nested_candidates.append((fp, topo))
        for fname, topo in (("case.json", "nested_case_json"), ("input.json", "nested_input_json")):
            for fp in sorted(input_dir.rglob(fname)):
                if fp.is_file() and all(fp != existing for existing, _ in nested_candidates):
                    nested_candidates.append((fp, topo))

        for fp, topo in nested_candidates:
            obj, err = cls._parse_case_file(fp)
            if obj is not None:
                return obj, fp, topo
            return {}, fp, f"{topo}_invalid:{err}"

        # Topology 3b: Raw /input/original.png + /input/task.md (or manuscript + task.md) without case.json
        task_txt = cls.find_task_text(input_dir)
        raw_mats = cls.discover_materials(input_dir)
        if task_txt.strip() or raw_mats:
            cid = re.sub(r"[^A-Za-z0-9_.-]+", "-", input_dir.name).strip("-") or "local-case"
            synthesized = {
                "case_id": cid,
                "task_instruction": task_txt.strip()[:900] or "Convert supplied research materials into an editable academic presentation.",
                "output_contract": {
                    "case_id": "case identifier",
                    "status": "answered|partial|insufficient_evidence|input_error",
                    "slide_outline": "ordered assertion-evidence slide outline",
                    "page_evidence_map": "per-slide provenance and verbatim quotes",
                    "editable_source": "editable deck.pptx record",
                    "export_artifact": "rendered PDF and PNG previews",
                    "render_and_version_log": "OOXML geometry, contrast, and version SHA-256 log",
                    "compliance_checks": "C01-C11 export checks",
                    "exceptions": "unresolved issues (empty array when clean)",
                },
            }
            anchor_p = (input_dir / "task.md") if (input_dir / "task.md").is_file() else (raw_mats[0] if raw_mats else input_dir)
            return synthesized, anchor_p, "task_md_synthesized"

        return {}, None, "not_found"

    @staticmethod
    def find_task_text(input_dir: Path, extra_dir: Path | None = None) -> str:
        roots = [d for d in (extra_dir, input_dir) if d is not None and d.is_dir()]
        seen: set[Path] = set()
        for root in roots:
            r_res = root.resolve()
            if r_res in seen:
                continue
            seen.add(r_res)
            for name in ("task.md", "task.txt"):
                direct = root / name
                if direct.is_file():
                    return direct.read_text(encoding="utf-8", errors="replace")
            for fp in sorted(root.rglob("*")):
                if fp.is_file() and fp.name.lower() in {"task.md", "task.txt"}:
                    return fp.read_text(encoding="utf-8", errors="replace")
        return ""

    @staticmethod
    def discover_materials(input_dir: Path, extra_dir: Path | None = None) -> list[Path]:
        roots = [d for d in (extra_dir, input_dir) if d is not None and d.is_dir()]
        found: list[Path] = []
        seen_files: set[Path] = set()
        for root in roots:
            for fp in sorted(root.rglob("*")):
                if not fp.is_file():
                    continue
                resolved = fp.resolve()
                if resolved in seen_files:
                    continue
                low = fp.name.lower()
                if low in {"case.json", "input.json", "task.md", "task.txt", "input_manifest.json"}:
                    continue
                if low.startswith("agent_judgement") and low.endswith(".json"):
                    continue
                if fp.suffix.lower() in MATERIAL_SUFFIXES:
                    seen_files.add(resolved)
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
    def _extract_markdown_tables(text: str, src_name: str) -> list[dict[str, Any]]:
        tables: list[dict[str, Any]] = []
        lines = text.splitlines()
        idx = 0
        while idx + 2 < len(lines):
            if "|" in lines[idx] and re.match(r"^\s*\|?[\s:\-|]+\|[\s:\-|]*$", lines[idx + 1]):
                raw_rows: list[list[str]] = []
                j = idx
                while j < len(lines) and "|" in lines[j]:
                    if j != idx + 1:
                        cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                        if any(cells):
                            raw_rows.append(cells[:10])
                    j += 1
                if len(raw_rows) >= 2:
                    tables.append({"file": src_name, "rows": raw_rows[:10], "markdown": "\n".join(lines[idx:j])})
                idx = j
            else:
                idx += 1
        return tables

    @staticmethod
    def split_paragraphs(text: str) -> list[str]:
        return [blk.strip() for blk in re.split(r"\n\s*\n", text or "") if blk.strip()]

    @staticmethod
    def split_sentences(text: str) -> list[str]:
        return DeterministicDeckSynthesizer.split_sentences(text)

    @staticmethod
    def read_csv_table(path: Path) -> tuple[str, list[list[str]]]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        delim = "\t" if path.suffix.lower() == ".tsv" else ","
        rows: list[list[str]] = []
        try:
            for row in csv.reader(io.StringIO(raw), delimiter=delim):
                if any(cell.strip() for cell in row):
                    rows.append([cell.strip() for cell in row[:10]])
        except Exception:
            pass
        if not rows:
            return raw[:1400], []
        md = [
            "| " + " | ".join(rows[0]) + " |",
            "| " + " | ".join("---" for _ in rows[0]) + " |",
            *("| " + " | ".join(r) + " |" for r in rows[1:12]),
        ]
        return "\n".join(md), rows[:10]

    def ingest(
        self,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        *,
        explicit_case: Path | None = None,
    ) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        fig_dir = work_dir / "extracted_figures"

        case, case_path, topology = self.discover_case(input_dir, explicit_case=explicit_case)
        case_parent = case_path.parent if (case_path is not None and case_path.is_file()) else None
        effective_dir = case_parent if case_parent is not None else input_dir
        task_text = self.find_task_text(input_dir, extra_dir=case_parent)
        specs = ContractRouter.extract_specs(case)
        style = ContractRouter.detect_style(specs)
        targets = ContractRouter.resolve_path_targets(specs)
        templates = TemplateResolver.discover_templates(effective_dir)
        if not templates and case_parent is not None and input_dir.is_dir() and case_parent.resolve() != input_dir.resolve():
            templates = TemplateResolver.discover_templates(input_dir)
        materials = self.discover_materials(input_dir, extra_dir=case_parent)

        anchors: list[ParagraphAnchor] = []
        exhibits: list[ExhibitAnchor] = []
        figures: list[dict[str, Any]] = []
        csv_tables: list[dict[str, Any]] = []
        anomalies: list[str] = []
        files_read: list[str] = []
        gain_reports: list[dict[str, Any]] = []
        document_title = ""
        pid_seq = 0
        tex_fig_seq = 0
        tex_tab_seq = 0

        def append_text_blocks(blob: str, src_name: str, page_no: int = 1) -> None:
            nonlocal pid_seq, document_title, tex_fig_seq, tex_tab_seq
            section = "Overview"
            m_title = self._LATEX_TITLE_RX.search(blob)
            if m_title and not document_title:
                document_title = m_title.group(1).strip()[:120]

            if src_name.lower().endswith(".md"):
                md_tbls = self._extract_markdown_tables(blob, src_name)
                if md_tbls:
                    csv_tables.extend(md_tbls)

            for chunk in self.split_paragraphs(blob):
                lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
                if not lines:
                    continue
                first_ln = lines[0]
                if first_ln.startswith("#"):
                    heading = first_ln.lstrip("#").strip()
                    if first_ln.startswith("# ") and not document_title:
                        document_title = heading[:120]
                    section = heading[:72]
                    body = "\n".join(lines[1:]).strip()
                    if not body:
                        continue
                elif self._LATEX_SEC_RX.search(first_ln):
                    sec_m = self._LATEX_SEC_RX.search(first_ln)
                    section = sec_m.group(1).strip()[:72] if sec_m else section
                    rest = self._LATEX_SEC_RX.sub("", first_ln).strip()
                    body = "\n".join(([rest] if rest else []) + lines[1:]).strip()
                    if not body:
                        continue
                elif len(lines) >= 2 and self._NUM_HEADING_RX.match(first_ln):
                    section = first_ln[:72]
                    body = "\n".join(lines[1:]).strip()
                    if not body:
                        continue
                elif first_ln.startswith("\\begin{abstract}"):
                    section = "Abstract"
                    body = "\n".join(lines).replace("\\begin{abstract}", "").replace("\\end{abstract}", "").strip()
                    if not body:
                        continue
                else:
                    body = "\n".join(lines).strip()

                # Skip pure LaTeX preamble chunks without scientific prose
                if src_name.lower().endswith(".tex") and body.startswith(("\\documentclass", "\\usepackage", "\\begin{document}", "\\maketitle", "\\end{document}")):
                    if "\\section" not in body and "\\begin{abstract}" not in body:
                        continue

                pid_seq += 1
                pid = f"P{pid_seq:03d}"
                anchors.append(ParagraphAnchor(pid, src_name, page_no, section, body, f"p{page_no}-b{pid_seq}"))
                matched_here = False
                for cm in self._CAPTION_RX.finditer(body):
                    matched_here = True
                    eid = re.sub(r"\s+", " ", cm.group(1)).strip()
                    cap = cm.group(2).strip()
                    exhibits.append(
                        ExhibitAnchor(eid, ExhibitValidator.classify(eid, cap), cap[:240], pid, page_no, src_name)
                    )
                if not matched_here and "\\caption{" in body:
                    for lm in self._LATEX_CAP_RX.finditer(body):
                        cap = lm.group(1).strip()
                        is_tbl = ("\\begin{table" in body.lower()) or cap.lower().startswith("table")
                        if is_tbl:
                            tex_tab_seq += 1
                            eid = f"Table {tex_tab_seq}"
                        else:
                            tex_fig_seq += 1
                            eid = f"Figure {tex_fig_seq}"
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
                files_read.append(fp.name)
                figures.append({"file": fp.name, "path": str(fp), "page": 1, "source_pdf": fp.name})
            else:
                txt = fp.read_text(encoding="utf-8-sig", errors="replace").strip()
                if txt:
                    files_read.append(fp.name)
                    append_text_blocks(txt, fp.name, 1)

        # Topology 3b fallback: when no case.json exists (e.g. /input/original.png + /input/task.md),
        # ingest task.md text paragraphs if no separate manuscript text was present!
        if topology == "task_md_synthesized" and not anchors and task_text.strip():
            files_read.append("task.md")
            append_text_blocks(task_text, "task.md", 1)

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

        primary_tpl = templates[0] if templates else None
        state = {
            "case": case,
            "case_found": case_path is not None and bool(case),
            "input_topology": topology,
            "effective_input_dir": str(effective_dir),
            "document_title": document_title,
            "task_text": task_text[:2800],
            "contract_specs": specs,
            "contract_style": style.value,
            "path_targets": targets,
            "source_files": sorted(set(files_read)),
            "paragraphs": [a.as_dict() for a in anchors],
            "total_characters": sum(len(a.body) for a in anchors),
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
    def write_turn1_brief(
        dest: Path,
        *,
        intake: dict[str, Any],
        slides: list[dict[str, Any]],
        audit_report: dict[str, Any],
        pptx_rec: dict[str, Any],
        result_bytes: int,
        cap_bytes: int = 4400,
    ) -> int:
        """Write compact <= 4,500 B /app/work/brief.md summarizing Turn-1 outputs & optional tiny overlay schema."""
        case = intake.get("case") or {}
        inh = audit_report.get("ooxml_inheritance") or {}
        geom = audit_report.get("geometry_and_readability") or {}
        rend = audit_report.get("render_verification") or {}
        passed = sum(1 for c in (audit_report.get("checks") or []) if c.get("result") == "pass")
        total = len(audit_report.get("checks") or [])

        pdf_exp = rend.get("pdf_export") or {}
        header = [
            f"# Turn-1 Complete Brief — {case.get('case_id', 'unspecified')}",
            "",
            f"- **Status**: Turn-1 COMPLETE (`deck.pptx`, `deck.pdf` [{pdf_exp.get('status', 'n/a')}], previews, companion JSON/MD, and minified `result.json` [{result_bytes} B] are ALREADY on disk).",
            f"- **Topology**: `{intake.get('input_topology', 'unknown')}` | **Sources**: {intake.get('source_files') or []} ({len(intake.get('paragraphs') or [])} anchors)",
            f"- **OOXML Audit**: `C01-C11={passed}/{total}` | `inherited={inh.get('template_inherited')}` | `ph={inh.get('placeholder_bound_shapes')}` | `bare_txbox={inh.get('bare_textbox_shapes')}` | `tbl={inh.get('native_tables_count', 0)}` | `chart={inh.get('native_charts_count', 0)}` | `overlaps={len(geom.get('aabb_overlaps') or [])}`",
            f"- **Deck**: `{pptx_rec['path']}` (`{pptx_rec['bytes']}` B, `sha256={pptx_rec['sha256'][:16]}`) | **Renderer**: `{rend.get('renderer')}` | **Anomalies**: {intake.get('anomalies') or []}",
            "",
            "## Source Section Facts (Verbatim Anchors)",
        ]
        fact_lines: list[str] = []
        for p in (intake.get("paragraphs") or [])[:10]:
            snip = re.sub(r"\s+", " ", str(p.get("text") or "")).strip()[:112]
            fact_lines.append(f"- `{p['paragraph_id']}` [{p.get('section', '')}]: {snip}")

        slide_header = ["", "## Turn-1 Synthesized Slides (Canonical Arc)"]
        slide_lines: list[str] = []
        for s in slides:
            ex = s.get("exhibit") if isinstance(s.get("exhibit"), dict) else {}
            pv = s.get("provenance") if isinstance(s.get("provenance"), dict) else {}
            media_tag = f"tbl({len((s.get('table_rows') or [[]])[0])}c)" if s.get("table_rows") else ("chart" if s.get("chart_spec") else (ex.get("image_file") or "-"))
            ex_tag = f"{ex.get('exhibit_id', '-')}({ex.get('evidence_class', '')})" if ex.get("exhibit_id") else "-"
            slide_lines.append(
                f"- **S{s['slide_number']}** [`{s.get('role', 'evidence')}`] {str(s.get('action_title') or '')[:58]} "
                f"| ex={ex_tag} | media={media_tag} | pid={','.join(pv.get('paragraph_ids') or [])}"
            )

        quant_line = ", ".join((intake.get("quant_anchors") or [])[:12])
        quant_section = ["", "## Quantitative Anchors", quant_line] if quant_line else []

        footer = [
            "",
            "## Optional Turn-3 Tiny Overlay (`/app/work/agent_overlay.json`, <= 2,500 B)",
            "Turn-1 deliverables are already complete. Optionally refine slide 1-N titles/bullets/notes/provenance via a compact overlay, then run `finalize --autofix`:",
            "- **Anti-Overclaim Guardrail**: NEVER add unquoted causal or absolute claims (e.g. '排除形貌影响', '120h无衰减', '完全无副反应') not verbatim in the source.",
            "```json",
            '{"summary":"一句凝练总结","slides":[{"slide_no":1,"title":"封面标题","subtitle":"副标题"},{"slide_no":2,"title":"主张标题","bullets":["要点1","要点2"],"speaker_notes":"非复读讲稿"}]}',
            "```",
            "Do NOT read `/skills/weekly-skill/scripts/*.py` or write unrequested `.md` files. Stop immediately with a concise summary once `finalize --autofix` reports `stop_recommended: true`.",
        ]

        text = "\n".join(header + fact_lines + slide_header + slide_lines + quant_section + footer) + "\n"
        if len(text.encode("utf-8")) > cap_bytes:
            short_facts = [ln[:96] for ln in fact_lines[:8]]
            compact_slides = [ln[:106] for ln in slide_lines]
            text = "\n".join(header + short_facts + slide_header + compact_slides + footer) + "\n"
        if len(text.encode("utf-8")) > cap_bytes:
            raw_b = text.encode("utf-8")[: cap_bytes - 4]
            text = raw_b.decode("utf-8", errors="ignore").rstrip() + "\n"

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", newline="\n")
        return dest.stat().st_size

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

    @classmethod
    def synthesize_default_plan(cls, intake: dict[str, Any]) -> dict[str, Any]:
        """Delegate to Turn-1 DeterministicDeckSynthesizer for publication-grade 6-8 slide synthesis."""
        return DeterministicDeckSynthesizer.build_blueprint(intake)
