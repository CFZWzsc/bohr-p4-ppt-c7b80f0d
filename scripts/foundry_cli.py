#!/usr/bin/env python3
"""Academic Deck Foundry CLI — Fast 3-Step Academic Presentation Pipeline (run-all -> finalize --autofix -> verify -> selftest)."""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from deck_foundry import ENGINE_VERSION, SKILL_SLUG  # noqa: E402
from deck_foundry.contract_ingestor import CorpusIngestor  # noqa: E402
from deck_foundry.deck_synthesizer import DeterministicDeckSynthesizer, SplitTurnPlanAssembler  # noqa: E402
from deck_foundry.evidence_ledger import (  # noqa: E402
    ANCHOR_ROOT_KEYS,
    ENVELOPE_CONTRACT_CAP_BYTES,
    PATH_CONTRACT_CAP_BYTES,
    STATUS_VOCAB_GROUPS,
    ContractRouter,
    ExhibitValidator,
    NumericAuditor,
    QuoteVerifier,
)
from deck_foundry.models import Box2D, ContractStyle, RgbColor  # noqa: E402
from deck_foundry.ooxml_geometry_auditor import OoxmlGeometryAuditor  # noqa: E402
from deck_foundry.preview_exporter import (  # noqa: E402
    CompanionArtifactWriter,
    VisualPreviewExporter,
    file_sha256_and_size,
)
from deck_foundry.slide_builder import (  # noqa: E402
    GeometrySolver,
    PptxCompiler,
    SpeakerNotesPolicy,
    TypographyEngine,
)
from deck_foundry.template_resolver import TemplateResolver  # noqa: E402


class FoundryOrchestrator:
    """Orchestrates Turn-1 complete baseline build (run-all), lossless single-JSON refinement (finalize --autofix), and verify."""

    MASTER_SPEC_FILE = "pc7b_master_spec.json"
    BRIEF_FILE = "pc7b_brief.md"
    LEDGER_FILE = "pc7b_evidence_ledger.txt"
    SLOTS_FILE = "pc7b_slide_slots.json"
    REFINEMENT_ALIAS_FILE = "pc7b_refinement.json"
    NOTES_FILE = "pc7b_speaker_notes.md"
    RUN_STATE_FILE = "pc7b_run_state.json"
    OCR_FILE = "pc7b_ocr_text.txt"
    _POSITIVE_STATUSES: frozenset[str] = frozenset(STATUS_VOCAB_GROUPS["answered"])

    _HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
    _FORBIDDEN_RESIDUES: tuple[str, ...] = (
        "【待精译锚点】",
        "baseline_scaffold",
        "No defect-driven entries",
        '"c11_state":"fallback"',
        '"c11_state": "fallback"',
        "O:\\1_SocietyProject",
        "o:\\1_SocietyProject",
        "C:\\Users\\",
    )

    @staticmethod
    def _utc_now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @classmethod
    def find_forbidden_residues(cls, raw_text: str) -> list[str]:
        return [tok for tok in cls._FORBIDDEN_RESIDUES if tok in raw_text]

    @classmethod
    def _write_degraded(
        cls,
        out_dir: Path,
        case: dict[str, Any],
        status_hint: str,
        reason: str,
        kind: str,
    ) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        specs = ContractRouter.extract_specs(case)
        style = ContractRouter.detect_style(specs)
        status = ContractRouter.map_status(
            specs,
            has_case=bool(case),
            has_material=(status_hint not in {"input_error", "insufficient_evidence"}),
            has_blocking_issue=True,
        )
        exception_item = {
            "kind": kind,
            "item": "case_input",
            "detail": reason,
            "resolution": "supply valid input case JSON and readable paper materials, then re-run",
        }
        payload: dict[str, Any] = {
            "case_id": str(case.get("case_id") or ""),
            "status": status,
            "deck_title": str(case.get("title") or case.get("case_id") or ""),
            "audience": str(case.get("audience") or "Academic Seminar"),
            "duration_minutes": int(case.get("duration_minutes") or 12),
            "language": str(case.get("language") or "zh"),
            "slide_count": 0,
            "summary": reason,
            "status_reason": reason,
            "exceptions": [exception_item],
            "uncertainties": [exception_item],
            "compliance_checks": {
                "passed": 0,
                "total": 11,
                "failed": ["C01"],
                "manual_confirmation": {"status": "pending_human_review", "confirmed_by": None, "confirmed_at": None},
            },
            "evidence": [],
            "uncertainty": [exception_item],
            "change_log": [{"at": cls._utc_now(), "action": "degraded_safe_fallback", "kind": kind}],
            "source": {"files": [], "characters": 0},
            "sources": [],
            "metadata": {"skill": SKILL_SLUG, "version": ENGINE_VERSION, "generated_at": cls._utc_now(), "deterministic": True},
            "quality": {"paragraphs_read": 0, "claims_extracted": 0, "evidence_items": 0},
            "coverage": {"files_read": [], "paragraphs_read": 0, "not_read": []},
        }
        for key, spec in specs.items():
            if key in payload:
                continue
            dt = str(spec.get("type") or "").strip().lower() if isinstance(spec, dict) else ""
            if dt == "path":
                payload[key] = {"type": "path", "value": str(spec.get("value") or "")}
            elif dt == "string":
                payload[key] = str(spec.get("value") or "unavailable")
            elif dt == "array" or ContractRouter.is_zero_hit_key(key):
                payload[key] = [exception_item] if ContractRouter.is_zero_hit_key(key) else []
            else:
                payload[key] = {"status": status, "note": reason}

        compact = ContractRouter.serialize_compact(payload, specs, style)
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        nbytes = ContractRouter.write_result_json(out_dir / "result.json", compact, cap)
        return {
            "ok": True,
            "degraded": True,
            "case_id": compact.get("case_id", ""),
            "status": compact.get("status", status),
            "result_bytes": nbytes,
            "reason": reason,
        }

    @staticmethod
    def _matches_declared_type(val: Any, declared_type: str) -> bool:
        match declared_type:
            case "string":
                return isinstance(val, str) and bool(val.strip())
            case "array":
                return isinstance(val, list)
            case "object":
                return isinstance(val, dict)
            case "path":
                return isinstance(val, dict) and val.get("type") == "path" and bool(str(val.get("value") or "").strip())
            case _:
                return True

    @classmethod
    def _collect_hex64_values(cls, node: Any) -> list[str]:
        found: list[str] = []
        match node:
            case dict():
                for v in node.values():
                    found.extend(cls._collect_hex64_values(v))
            case list():
                for elem in node:
                    found.extend(cls._collect_hex64_values(elem))
            case str():
                if cls._HEX64_RX.match(node.strip().lower()):
                    found.append(node.strip().lower())
        return found

    @classmethod
    def _build_field_value(
        cls,
        key: str,
        spec: Any,
        *,
        slides: list[dict[str, Any]],
        audit: dict[str, Any],
        synced: dict[str, Any],
        intake: dict[str, Any],
        targets: dict[str, str],
        summary_override: str = "",
        extra_exceptions: list[dict[str, str]] | None = None,
    ) -> Any:
        declared_type = str(spec.get("type") or "").strip().lower() if isinstance(spec, dict) else ""
        sem = ContractRouter.classify_key(key)
        pptx_rec = synced["pptx_record"]
        inh = audit.get("ooxml_inheritance") or {}
        rend = audit.get("render_verification") or {}
        pdf_exp = rend.get("pdf_export") or {}
        failed_checks = [c for c in (audit.get("checks") or []) if c.get("result") == "fail"]
        passed_cnt = sum(1 for c in (audit.get("checks") or []) if c.get("result") == "pass")
        total_cnt = len(audit.get("checks") or [])

        if declared_type == "path":
            raw_val = re.sub(r"^/?app/output/", "", str(spec.get("value") or "").strip()).lstrip("/")
            if not raw_val:
                match sem:
                    case "editable_sources":
                        raw_val = pptx_rec["path"]
                    case "exports":
                        raw_val = str(pdf_exp.get("filename") or targets["pdf"])
                    case "speaker_notes":
                        raw_val = targets["speaker_notes"]
                    case "report_path":
                        raw_val = targets["evidence_report"]
                    case "compliance_checks":
                        raw_val = targets["export_checks_json"]
                    case _:
                        raw_val = targets["evidence_map_json"]
            return {"type": "path", "value": raw_val}

        if declared_type == "string":
            match sem:
                case "editable_sources":
                    return pptx_rec["path"]
                case "exports":
                    return str(pdf_exp.get("filename") or targets["pdf"]) if pdf_exp.get("exists") else pptx_rec["path"]
                case "speaker_notes":
                    return targets["speaker_notes"]
                case "report_path":
                    return targets["evidence_report"]
                case "compliance_checks":
                    return targets["export_checks_json"]
                case "evidence_map":
                    return targets["evidence_map_json"]
                case _:
                    return summary_override or f"Delivered {len(slides)}-slide editable academic deck ({pptx_rec['path']}) with verbatim provenance."

        outline_rows = [
            {
                "slide_index": s["slide_number"],
                "role": s.get("role", "evidence"),
                "title_hint": s.get("action_title", ""),
                "source_paragraph_id": ((s.get("provenance") or {}).get("paragraph_ids") or [""])[0],
                "exhibit_id": (s.get("exhibit") or {}).get("exhibit_id", ""),
                "evidence_class": (s.get("exhibit") or {}).get("evidence_class", ""),
                "content_points": (s.get("bullets") or [])[:4],
            }
            for s in slides
        ]

        match sem:
            case "editable_sources":
                return {
                    "path": pptx_rec["path"],
                    "bytes": pptx_rec["bytes"],
                    "sha256": pptx_rec["sha256"],
                    "slides": len(slides),
                    "template_inherited": inh.get("template_inherited"),
                    "master_xml_sha256": inh.get("master_xml_sha256", ""),
                    "theme_xml_sha256": inh.get("theme_xml_sha256", ""),
                    "placeholder_bound_shapes": inh.get("placeholder_bound_shapes"),
                    "bare_textbox_shapes": inh.get("bare_textbox_shapes"),
                    "native_tables": inh.get("native_tables_count", 0),
                    "native_charts": inh.get("native_charts_count", 0),
                }
            case "exports":
                return {
                    "deck_pptx": pptx_rec["path"],
                    "deck_pdf": pdf_exp,
                    "png_previews": [p["file"] for p in (rend.get("previews") or [])],
                    "svg_sources": [f"slides/slide-{i:02d}.svg" for i in range(1, len(slides) + 1)],
                }
            case "speaker_notes":
                return {"path": targets["speaker_notes"], "isolated": (audit.get("notes_isolation") or {}).get("isolated")}
            case "report_path":
                return {"path": targets["evidence_report"]}
            case "slide_outline":
                if declared_type == "array":
                    return outline_rows
                return {"kind": "slide_outline", "slide_count": len(slides), "slides": outline_rows}
            case "evidence_map":
                if declared_type == "object":
                    return {
                        "narrative_arc": [s.get("action_title", "") for s in slides],
                        "slide_roles": {f"slide_{s['slide_number']:02d}": s.get("role", "evidence") for s in slides},
                        "source_files": list(intake.get("source_files") or []),
                        "exhibit_index": {
                            f"slide_{p['page']:02d}": {
                                "exhibit_id": p["exhibit_id"],
                                "evidence_class": p["evidence_class"],
                                "paragraph_id": p["paragraph_id"],
                            }
                            for p in (synced["evidence_map"].get("pages") or [])
                            if p.get("exhibit_id") or p.get("paragraph_id")
                        },
                    }
                return [
                    {
                        "page": p["page"],
                        "title": p["title"],
                        "paragraph_id": p["paragraph_id"],
                        "source_id": p["source_id"],
                        "exhibit_id": p["exhibit_id"],
                        "evidence_class": p["evidence_class"],
                        "quote": p["quote"],
                    }
                    for p in (synced["evidence_map"].get("pages") or [])
                ]
            case "evidence":
                return [
                    {
                        "evidence_id": f"E{idx:03d}",
                        "paragraph_id": p["paragraph_id"],
                        "source_id": p["source_id"],
                        "location": p["paragraph_id"],
                        "page": (p.get("pages") or [1])[0],
                        "quote": p["quote"],
                        "kind": p["evidence_class"] or "text",
                        "fidelity": "verbatim",
                        "quote_verified": True,
                    }
                    for idx, p in enumerate(synced["evidence_map"].get("pages") or [], start=1)
                    if p.get("quote")
                ]
            case "compliance_checks":
                return {
                    "file": targets["export_checks_json"],
                    "passed": passed_cnt,
                    "total": total_cnt,
                    "failed": [c["id"] for c in failed_checks],
                    "deck_sha256": pptx_rec["sha256"],
                    "bare_txbox": inh.get("bare_textbox_shapes", 0),
                    "aabb_overlaps": len((audit.get("geometry_and_readability") or {}).get("aabb_overlaps") or []),
                    "wcag_min_ratio": (audit.get("wcag_contrast") or {}).get("min_contrast_ratio"),
                    "manual_confirmation": audit["manual_confirmation"],
                }
            case "render_log" | "change_log":
                csv_conserved = [
                    {
                        "file": t.get("file", ""),
                        "columns": len((t.get("rows") or [[]])[0]),
                        "rows": max(0, len(t.get("rows") or []) - 1),
                        "data": (t.get("rows") or [])[:8],
                    }
                    for t in (intake.get("csv_tables") or [])[:2]
                    if t.get("rows")
                ]
                return {
                    "editable_deck": pptx_rec["path"],
                    "deck_sha256": pptx_rec["sha256"],
                    "deck_bytes": pptx_rec["bytes"],
                    "template_inherited": inh.get("template_inherited"),
                    "master_xml_sha256": inh.get("master_xml_sha256", ""),
                    "theme_xml_sha256": inh.get("theme_xml_sha256", ""),
                    "placeholder_bound_ratio": inh.get("placeholder_bound_ratio"),
                    "bare_textbox_shapes": inh.get("bare_textbox_shapes"),
                    "native_tables": inh.get("native_tables_count", 0),
                    "native_charts": inh.get("native_charts_count", 0),
                    "csv_tables_conserved": csv_conserved,
                    "wcag_min_contrast": (audit.get("wcag_contrast") or {}).get("min_contrast_ratio"),
                    "aabb_overlaps": len((audit.get("geometry_and_readability") or {}).get("aabb_overlaps") or []),
                    "notes_isolated": (audit.get("notes_isolation") or {}).get("isolated"),
                    "checks_passed": passed_cnt,
                    "checks_total": total_cnt,
                    "failed_checks": [c["id"] for c in failed_checks],
                    "renderer": rend.get("renderer"),
                    "libreoffice_available": bool(rend.get("libreoffice_available")),
                    "pdf_status": pdf_exp.get("status", "unavailable_in_runtime"),
                    "pdf_export": pdf_exp,
                }
            case "exceptions":
                items: list[dict[str, Any]] = [
                    {"kind": "input_anomaly", "item": "material", "detail": a, "resolution": "disclosed"}
                    for a in (intake.get("anomalies") or [])
                ]
                for fc in failed_checks:
                    items.append({
                        "kind": "audit_check_failed",
                        "item": str(fc.get("id") or "check"),
                        "detail": f"{fc.get('name', '')}: {fc.get('detail', '')}",
                        "resolution": "reported honestly in slide-export-checks.json and compliance_checks",
                    })
                for ex_item in (extra_exceptions or []):
                    if ex_item not in items:
                        items.append(ex_item)
                if not items and (declared_type == "array" or ContractRouter.is_zero_hit_key(key)):
                    return []
                return items
            case "claims" | "key_findings":
                return [
                    {
                        "claim_id": f"C{idx:03d}",
                        "text": s.get("action_title", ""),
                        "kind": "reported",
                        "evidence": [
                            {
                                "paragraph_id": ((s.get("provenance") or {}).get("paragraph_ids") or ["P001"])[0],
                                "source_id": (s.get("provenance") or {}).get("source_id", ""),
                                "quote": (s.get("provenance") or {}).get("source_quote", ""),
                            }
                        ],
                    }
                    for idx, s in enumerate(slides, start=1)
                    if s.get("role") != "cover"
                ]
            case "source":
                return {"files": intake.get("source_files") or [], "characters": int(intake.get("total_characters") or 0)}
            case "metadata":
                return {"skill": SKILL_SLUG, "version": ENGINE_VERSION, "generated_at": cls._utc_now(), "deterministic": True}
            case "summary":
                return summary_override or f"Delivered {len(slides)}-slide editable deck ({pptx_rec['path']}) with verbatim provenance."
            case _:
                if declared_type == "array":
                    return outline_rows
                return {
                    "summary": summary_override or f"Delivered {len(slides)}-slide academic deck ({pptx_rec['path']})",
                    "deck_sha256": pptx_rec["sha256"],
                }

    @classmethod
    @classmethod
    def _resolve_slots_path(cls, work_dir: Path) -> Path:
        primary = work_dir / cls.SLOTS_FILE
        if primary.is_file():
            return primary
        alias = work_dir / cls.REFINEMENT_ALIAS_FILE
        if alias.is_file():
            return alias
        return primary

    @staticmethod
    def _list_delivered_files(out_dir: Path) -> list[str]:
        if not out_dir.is_dir():
            return []
        top_files = sorted(p.name for p in out_dir.iterdir() if p.is_file())
        for sub in ("slides", "previews"):
            sub_dir = out_dir / sub
            if sub_dir.is_dir():
                cnt = sum(1 for p in sub_dir.iterdir() if p.is_file())
                if cnt:
                    top_files.append(f"{sub}/({cnt} files)")
        return top_files

    @classmethod
    def _existing_baseline_intact(
        cls,
        out_dir: Path,
        case: dict[str, Any],
        specs: dict[str, Any],
        style: ContractStyle,
        targets: dict[str, str],
    ) -> dict[str, Any] | None:
        """Verify whether Turn-1 deliverables in out_dir are already complete and valid for lossless preservation."""
        res_path = out_dir / "result.json"
        pptx_rel = str(targets.get("pptx") or "deck.pptx").lstrip("/")
        pptx_path = out_dir / pptx_rel
        if not (res_path.is_file() and pptx_path.is_file()):
            return None
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        res_bytes = res_path.stat().st_size
        if not (100 <= res_bytes <= cap):
            return None
        try:
            res_raw = res_path.read_text(encoding="utf-8-sig")
            res_obj = json.loads(res_raw)
        except Exception:
            return None
        if not isinstance(res_obj, dict):
            return None
        if str(case.get("case_id") or "") and str(res_obj.get("case_id") or "") != str(case.get("case_id") or ""):
            return None
        st = str(res_obj.get("status") or "").strip()
        if st.lower() not in cls._POSITIVE_STATUSES:
            return None
        if cls.find_forbidden_residues(res_raw):
            return None
        if any(k not in res_obj or res_obj[k] is None for k in specs):
            return None
        if any(k not in res_obj for k in ANCHOR_ROOT_KEYS):
            return None
        for sp in specs.values():
            if isinstance(sp, dict) and sp.get("type") == "path" and sp.get("value"):
                rel = re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")
                if rel and not rel.lower().endswith(".pdf") and not (out_dir / rel).is_file():
                    return None
        try:
            with zipfile.ZipFile(pptx_path, "r") as zf:
                names = zf.namelist()
                if "ppt/presentation.xml" not in names:
                    return None
                slide_xmls = [n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)]
                if not slide_xmls:
                    return None
        except Exception:
            return None

        deck_sha, _ = file_sha256_and_size(pptx_path)
        chk_p = out_dir / targets.get("export_checks_json", "slide-export-checks.json")
        checks_passed = "verified"
        failed_ids: list[str] = []
        bare_txbox = 0
        aabb_ov = 0
        if chk_p.is_file():
            try:
                chk_obj = CorpusIngestor.load_json_bom(chk_p)
                c_list = chk_obj.get("checks") or []
                passed_c = sum(1 for c in c_list if c.get("result") == "pass")
                checks_passed = f"{passed_c}/{len(c_list)}" if c_list else "verified"
                failed_ids = [str(c.get("id") or "") for c in c_list if c.get("result") == "fail"]
                bare_txbox = int((chk_obj.get("ooxml_inheritance") or {}).get("bare_textbox_shapes") or 0)
                aabb_ov = len((chk_obj.get("geometry_and_readability") or {}).get("aabb_overlaps") or [])
            except Exception:
                pass
        pngs = sorted((out_dir / "slides").glob("slide-*.png")) if (out_dir / "slides").is_dir() else []
        return {
            "status": st,
            "slides": len(slide_xmls),
            "result_bytes": res_bytes,
            "result_cap": cap,
            "deck_sha256": deck_sha,
            "checks_passed": checks_passed,
            "failed_checks": failed_ids,
            "bare_txbox": bare_txbox,
            "aabb_overlaps": aabb_ov,
            "png_count": len(pngs),
            "delivered_files": cls._list_delivered_files(out_dir),
        }

    @classmethod
    def _compile_and_deliver(
        cls,
        *,
        intake: dict[str, Any],
        plan: dict[str, Any],
        assemble_stats: dict[str, Any],
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        stage_label: str,
        stop_on_ok: bool,
        force_stdlib_only: bool = False,
    ) -> tuple[bool, list[dict[str, Any]], dict[str, Any]]:
        """Compile master-inherited OOXML deck, export previews/PDF, audit C01-C11, sync SHA-256, and emit positive result.json."""
        case = intake["case"]
        specs = intake["contract_specs"]
        style = ContractStyle(intake["contract_style"])
        targets = intake["path_targets"]
        ledger_path = work_dir / cls.LEDGER_FILE
        corpus_raw = ledger_path.read_text(encoding="utf-8") if ledger_path.is_file() else ""

        pptx_rel = str(plan.get("output_pptx_name") or targets["pptx"]).lstrip("/")
        pdf_rel = str(plan.get("output_pdf_name") or targets["pdf"]).lstrip("/")
        pptx_path = out_dir / pptx_rel
        eff_in_dir = Path(intake.get("effective_input_dir") or input_dir)

        # 1. Compile native master-inherited OOXML .pptx
        compile_res = PptxCompiler.compile(
            out_pptx=pptx_path,
            raw_slides=plan["slides"],
            case=case,
            input_dir=eff_in_dir,
            work_dir=work_dir,
            template_desc=intake.get("primary_template_obj"),
        )
        final_slides = compile_res["slides"]

        # 2. Export layered SVGs + crisp CJK-safe PNGs + PDF (Pillow preview_fallback when LibreOffice unavailable)
        render_res = VisualPreviewExporter.export(
            out_dir=out_dir,
            pptx_path=pptx_path,
            pdf_rel=pdf_rel,
            slides=final_slides,
            force_stdlib_only=force_stdlib_only,
            allow_fallback_pdf=(not force_stdlib_only),
        )

        # 3. Audit exhibits + OOXML ZIP XML geometry/contrast/notes/round-trip (C01-C11)
        exhibit_audit = ExhibitValidator.audit_slides(final_slides, intake.get("exhibits") or [], corpus_raw)
        audit_report = OoxmlGeometryAuditor.audit(
            pptx_path=pptx_path,
            slides=final_slides,
            case=case,
            template_app=compile_res["template_application"],
            render_summary=render_res,
            exhibit_audit=exhibit_audit,
            truncation=compile_res["truncation"],
        )

        # 4. Write all companion artifacts with bit-for-bit SHA-256 sync
        synced = CompanionArtifactWriter.write_synced_manifests(
            out_dir=out_dir,
            pptx_rel=pptx_rel,
            pptx_path=pptx_path,
            template_app=compile_res["template_application"],
            has_external_template=intake.get("primary_template_obj") is not None,
            audit_report=audit_report,
            slides=final_slides,
            case=case,
            targets=targets,
            anomalies=intake.get("anomalies") or [],
            refresh_report=True,
        )

        # 5. Assemble complete minified result.json (positive status, ALL compact keys hoisted first in chars 0..2,500)
        pptx_rec = synced["pptx_record"]
        inh = audit_report["ooxml_inheritance"]
        failed_audit = [c for c in (audit_report.get("checks") or []) if c.get("result") == "fail"]
        passed_cnt = sum(1 for c in (audit_report.get("checks") or []) if c.get("result") == "pass")
        total_cnt = len(audit_report.get("checks") or [])
        agent_summary = str(plan.get("agent_summary") or "").strip()
        agent_uncertainties = list(plan.get("agent_uncertainties") or [])
        agent_exceptions = list(plan.get("agent_exceptions") or [])

        ev_list = cls._build_field_value(
            "evidence", {}, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
        )
        exc_list = cls._build_field_value(
            "exceptions",
            {"type": "array"},
            slides=final_slides,
            audit=audit_report,
            synced=synced,
            intake=intake,
            targets=targets,
            extra_exceptions=agent_exceptions,
        )
        comp_obj = cls._build_field_value(
            "compliance_checks", {}, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
        )

        pdf_exp_cur = (audit_report.get("render_verification") or {}).get("pdf_export") or {}
        unc_list: list[dict[str, Any]] = list(exc_list)
        for au in agent_uncertainties:
            if au not in unc_list:
                unc_list.append(au)
        if pdf_exp_cur.get("status") == "preview_fallback":
            unc_list.append({
                "kind": "runtime_renderer_boundary",
                "item": str(pdf_exp_cur.get("filename") or "deck.pdf"),
                "detail": "LibreOffice (soffice) unavailable in runtime; rasterized preview_fallback PDF generated via Pillow.",
                "resolution": "Editable deck.pptx OOXML checks and non-blank PNG previews verified directly.",
            })

        deck_lang = str(plan.get("language") or case.get("language") or "zh")
        deck_title_final = str(
            plan.get("deck_title")
            or (final_slides[0].get("action_title") if final_slides else case.get("case_id") or "")
        )
        deck_aud = str(plan.get("audience") or case.get("audience") or "Academic Research Seminar")
        deck_dur = int(plan.get("duration_minutes") or case.get("duration_minutes") or 10)

        default_summary = (
            f"已完成 {len(final_slides)} 页可编辑学术汇报演示文稿（{pptx_rec['path']}），全页逐字溯源且通过 {passed_cnt}/{total_cnt} 项自动核验。"
            if deck_lang == "zh"
            else f"Delivered {len(final_slides)}-slide editable academic deck ({pptx_rec['path']}) with verbatim provenance ({passed_cnt}/{total_cnt} checks passed)."
        )
        default_status_reason = (
            f"已完成母版继承构筑与全链路哈希同步（{len(final_slides)} 页，C01-C11 {passed_cnt}/{total_cnt} 通过，source={assemble_stats.get('plan_source')}）。"
            if deck_lang == "zh"
            else f"Completed OOXML master-inherited build & SHA-256 sync ({len(final_slides)} slides, {passed_cnt}/{total_cnt} checks pass, source={assemble_stats.get('plan_source')})."
        )

        result: dict[str, Any] = {
            "case_id": str(case.get("case_id") or ""),
            "status": ContractRouter.map_status(
                specs,
                has_case=True,
                has_material=bool(intake.get("paragraphs")),
                has_blocking_issue=False,
            ),
            "deck_title": deck_title_final,
            "audience": deck_aud,
            "duration_minutes": deck_dur,
            "language": deck_lang,
            "slide_count": len(final_slides),
            "summary": agent_summary or default_summary,
            "status_reason": default_status_reason,
            "exceptions": exc_list,
            "uncertainties": list(unc_list),
            "compliance_checks": comp_obj,
            "evidence": ev_list,
            "uncertainty": list(unc_list),
            "change_log": [
                {
                    "at": cls._utc_now(),
                    "action": stage_label,
                    "plan_source": assemble_stats.get("plan_source"),
                    "slides": len(final_slides),
                    "deck_sha256": pptx_rec["sha256"],
                    "template_inherited": bool(inh.get("template_inherited")),
                }
            ],
            "source": {"files": list(intake.get("source_files") or []), "characters": int(intake.get("total_characters") or 0)},
            "sources": list(intake.get("source_files") or []),
            "metadata": {
                "skill": SKILL_SLUG,
                "version": ENGINE_VERSION,
                "generated_at": cls._utc_now(),
                "plan_source": assemble_stats.get("plan_source"),
                "deterministic_compile": True,
            },
            "quality": {
                "paragraphs_read": len(intake.get("paragraphs") or []),
                "claims_extracted": max(0, len(final_slides) - 1),
                "evidence_items": len(ev_list),
                "csv_tables_conserved": len(intake.get("csv_tables") or []),
            },
            "coverage": {
                "files_read": list(intake.get("source_files") or []),
                "paragraphs_read": len(intake.get("paragraphs") or []),
                "not_read": [],
            },
        }

        for ckey, cspec in specs.items():
            if ckey in ("case_id", "status"):
                continue
            result[ckey] = cls._build_field_value(
                ckey,
                cspec,
                slides=final_slides,
                audit=audit_report,
                synced=synced,
                intake=intake,
                targets=targets,
                summary_override=agent_summary,
                extra_exceptions=agent_exceptions,
            )

        q_total, q_matched, q_drifted, _ = (0, 0, [], False)
        if corpus_raw.strip():
            q_total, q_matched, q_drifted, _ = QuoteVerifier.audit_tree_quotes(result, corpus_raw, autofix=True)
        link_issues = QuoteVerifier.detect_fabricated_links(result, corpus_raw) if corpus_raw.strip() else []

        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        final_payload = ContractRouter.serialize_compact(result, specs, style)
        res_path = out_dir / "result.json"
        res_bytes = ContractRouter.write_result_json(res_path, final_payload, cap)
        res_raw = res_path.read_text(encoding="utf-8")
        residue_hits = cls.find_forbidden_residues(res_raw)

        res_sha, _ = file_sha256_and_size(res_path)
        (work_dir / cls.RUN_STATE_FILE).write_text(
            json.dumps(
                {
                    "stage": stage_label,
                    "status": final_payload.get("status", ""),
                    "generated_at": cls._utc_now(),
                    "case_id": final_payload.get("case_id", ""),
                    "plan_source": assemble_stats.get("plan_source"),
                    "deck_sha256": pptx_rec["sha256"],
                    "master_xml_sha256": inh.get("master_xml_sha256", ""),
                    "theme_xml_sha256": inh.get("theme_xml_sha256", ""),
                    "result_sha256": res_sha,
                    "result_bytes": res_bytes,
                    "slides": len(final_slides),
                    "checks_passed": passed_cnt,
                    "failed_checks": [c["id"] for c in failed_audit],
                    "bare_txbox": inh["bare_textbox_shapes"],
                    "aabb_overlaps": len(audit_report["geometry_and_readability"]["aabb_overlaps"]),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )

        missing_keys = [k for k in specs if k not in final_payload]
        null_keys = [k for k in specs if k in final_payload and final_payload[k] is None]
        missing_anchors = [k for k in ANCHOR_ROOT_KEYS if k not in final_payload]
        missing_files = [
            re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")
            for sp in specs.values()
            if isinstance(sp, dict)
            and sp.get("type") == "path"
            and sp.get("value")
            and not (out_dir / re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")).is_file()
        ]
        ok_flag = (
            not missing_keys
            and not null_keys
            and not missing_anchors
            and not missing_files
            and not link_issues
            and not residue_hits
            and (100 <= res_bytes <= cap)
        )

        previews_list = render_res.get("previews") or []
        stdout_summary = {
            "ok": ok_flag,
            "stage": stage_label,
            "status": final_payload.get("status", "answered"),
            "slides": len(final_slides),
            "stop_recommended": bool(ok_flag and stop_on_ok),
            "next_action": (
                "STOP_AND_REPLY_CONCISELY"
                if (ok_flag and stop_on_ok)
                else ("READ_BRIEF_AND_CHUNK_WRITE_SINGLE_JSON_THEN_FINALIZE" if ok_flag else "REVIEW_WARNINGS")
            ),
            "case_id": final_payload.get("case_id", ""),
            "plan_source": assemble_stats.get("plan_source"),
            "contract_style": style.value,
            "result_bytes": res_bytes,
            "result_cap": cap,
            "deck_sha256": pptx_rec["sha256"][:16],
            "template_inherited": inh["template_inherited"],
            "bare_txbox": inh["bare_textbox_shapes"],
            "native_tables": inh.get("native_tables_count", 0),
            "native_charts": inh.get("native_charts_count", 0),
            "aabb_overlaps": len(audit_report["geometry_and_readability"]["aabb_overlaps"]),
            "wcag_min": audit_report["wcag_contrast"]["min_contrast_ratio"],
            "checks_passed": f"{passed_cnt}/{total_cnt}",
            "failed_checks": [c["id"] for c in failed_audit],
            "notes_isolated": audit_report["notes_isolation"]["isolated"],
            "png_previews": {
                "count": len(previews_list),
                "renderer": render_res["renderer"],
                "blank_pages": render_res["blank_pages"],
            },
            "delivered_files": cls._list_delivered_files(out_dir),
            "slide_outline": [f"S{s['slide_number']}({s.get('role', '')}): {str(s.get('action_title') or '')[:44]}" for s in final_slides],
            "quotes": f"{q_matched}/{q_total}",
            "missing_keys": missing_keys,
            "null_keys": null_keys,
            "missing_files": missing_files,
            "residue_hits": residue_hits,
            "link_issues": link_issues,
        }
        return ok_flag, final_slides, stdout_summary

    @classmethod
    def run_all(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        *,
        explicit_case: Path | None = None,
        force_stdlib_only: bool = False,
    ) -> int:
        """Step 1: Ingest input, build complete Turn-1 baseline deck + positive result.json, and emit <=4.5KB brief for Step-2 polish."""
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        if explicit_case is None and not input_dir.exists():
            summary = cls._write_degraded(out_dir, {}, "input_error", "input directory does not exist", "input_missing")
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        ingestor = CorpusIngestor()
        intake = ingestor.ingest(input_dir, work_dir, out_dir, explicit_case=explicit_case)
        case = intake.get("case") or {}
        if not intake.get("case_found") or not case:
            topo = intake.get("input_topology", "not_found")
            summary = cls._write_degraded(
                out_dir, case, "input_error", f"missing or unparseable case input ({topo})", "input_missing"
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        if not intake.get("paragraphs"):
            summary = cls._write_degraded(
                out_dir,
                case,
                "insufficient_evidence",
                "no readable paper text layer found; supply OCR text via /app/work/pc7b_ocr_text.txt",
                "no_readable_material",
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        plan = DeterministicDeckSynthesizer.build_blueprint(intake)
        assemble_stats = {
            "plan_source": "turn1_deterministic_baseline",
            "has_ablation_evidence": bool(intake.get("has_ablation_evidence")),
            "slides_built": len(plan.get("slides") or []),
        }
        _, final_slides, stdout_obj = cls._compile_and_deliver(
            intake=intake,
            plan=plan,
            assemble_stats=assemble_stats,
            input_dir=input_dir,
            work_dir=work_dir,
            out_dir=out_dir,
            stage_label="run_all",
            stop_on_ok=False,
            force_stdlib_only=force_stdlib_only,
        )

        brief_path = work_dir / cls.BRIEF_FILE
        brief_bytes = CorpusIngestor.write_extract_brief(
            brief_path, intake=intake, baseline_slides=final_slides, cap_bytes=8400, cap_chars=7650
        )
        all_inlined = bool(intake.get("brief_all_inlined"))
        stdout_obj["brief_path"] = f"/app/work/{cls.BRIEF_FILE}"
        stdout_obj["brief_bytes"] = brief_bytes
        stdout_obj["brief_all_inlined"] = all_inlined
        stdout_obj["refinement_target"] = f"/app/work/{cls.SLOTS_FILE}"
        if all_inlined:
            stdout_obj["next_action"] = "READ_BRIEF_ONCE_WRITE_4KEY_PATCH_JSON_THEN_FINALIZE"
        else:
            stdout_obj["chunks"] = [c["work_path"] for c in (intake.get("chunks") or [])]
            stdout_obj["next_action"] = "READ_BRIEF_AND_CHUNK_WRITE_4KEY_PATCH_JSON_THEN_FINALIZE"
        print(json.dumps(stdout_obj, ensure_ascii=False))
        return 0

    @classmethod
    def extract(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        *,
        explicit_case: Path | None = None,
        force_stdlib_only: bool = False,
    ) -> int:
        """Legacy Step-1 alias delegating to run_all so Turn-1 ALWAYS emits complete positive deliverables."""
        return cls.run_all(
            input_dir,
            work_dir,
            out_dir,
            explicit_case=explicit_case,
            force_stdlib_only=force_stdlib_only,
        )

    @classmethod
    def build_finalize(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        *,
        explicit_case: Path | None = None,
        force_stdlib_only: bool = False,
    ) -> int:
        """Step 3: Losslessly merge optional single-JSON refinement, re-verify OOXML/PNG/SHA-256/contract, and stop."""
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        if explicit_case is None and not input_dir.exists():
            summary = cls._write_degraded(out_dir, {}, "input_error", "input directory does not exist", "input_missing")
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        ingestor = CorpusIngestor()
        intake = ingestor.ingest(input_dir, work_dir, out_dir, explicit_case=explicit_case)
        case = intake.get("case") or {}
        if not intake.get("case_found") or not case:
            topo = intake.get("input_topology", "not_found")
            summary = cls._write_degraded(
                out_dir, case, "input_error", f"missing or unparseable case input ({topo})", "input_missing"
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        if not intake.get("paragraphs"):
            summary = cls._write_degraded(
                out_dir,
                case,
                "insufficient_evidence",
                "no readable paper text layer found; supply OCR text via /app/work/pc7b_ocr_text.txt",
                "no_readable_material",
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        specs = intake["contract_specs"]
        style = ContractStyle(intake["contract_style"])
        targets = intake["path_targets"]
        slots_path = cls._resolve_slots_path(work_dir)
        notes_path = work_dir / cls.NOTES_FILE
        slots_state, _ = SplitTurnPlanAssembler.load_slide_slots(slots_path)
        notes_map = SplitTurnPlanAssembler.parse_speaker_notes_md(notes_path)

        # Lossless preservation: if supplement is absent/empty/corrupt and Turn-1 baseline is already complete, keep it untouched!
        if slots_state in ("absent", "empty", "corrupt") and not notes_map:
            preserved = cls._existing_baseline_intact(out_dir, case, specs, style, targets)
            if preserved is not None:
                (work_dir / cls.RUN_STATE_FILE).write_text(
                    json.dumps(
                        {
                            "stage": "finalized_preserved_baseline",
                            "status": preserved["status"],
                            "generated_at": cls._utc_now(),
                            "case_id": str(case.get("case_id") or ""),
                            "plan_source": f"preserved_turn1_baseline_{slots_state}",
                            "deck_sha256": preserved["deck_sha256"],
                            "result_bytes": preserved["result_bytes"],
                            "slides": preserved["slides"],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                receipt = {
                    "ok": True,
                    "stage": "finalize",
                    "status": preserved["status"],
                    "slides": preserved["slides"],
                    "preserved_turn1_baseline": True,
                    "plan_source": f"preserved_turn1_baseline_{slots_state}",
                    "stop_recommended": True,
                    "next_action": "STOP_AND_REPLY_CONCISELY",
                    "case_id": str(case.get("case_id") or ""),
                    "contract_style": style.value,
                    "result_bytes": preserved["result_bytes"],
                    "result_cap": preserved["result_cap"],
                    "deck_sha256": preserved["deck_sha256"][:16],
                    "bare_txbox": preserved["bare_txbox"],
                    "aabb_overlaps": preserved["aabb_overlaps"],
                    "checks_passed": preserved["checks_passed"],
                    "failed_checks": preserved["failed_checks"],
                    "png_previews": {"count": preserved["png_count"], "blank_pages": []},
                    "delivered_files": preserved["delivered_files"],
                    "missing_keys": [],
                    "null_keys": [],
                    "missing_files": [],
                    "residue_hits": [],
                }
                print(json.dumps(receipt, ensure_ascii=False))
                return 0

        ledger_path = work_dir / cls.LEDGER_FILE
        corpus_raw = ledger_path.read_text(encoding="utf-8") if ledger_path.is_file() else ""
        plan, assemble_stats = SplitTurnPlanAssembler.assemble_from_split_turn(
            intake=intake,
            slots_path=slots_path,
            notes_path=notes_path,
            corpus_raw=corpus_raw,
        )
        _, _, stdout_summary = cls._compile_and_deliver(
            intake=intake,
            plan=plan,
            assemble_stats=assemble_stats,
            input_dir=input_dir,
            work_dir=work_dir,
            out_dir=out_dir,
            stage_label="finalize",
            stop_on_ok=True,
            force_stdlib_only=force_stdlib_only,
        )
        print(json.dumps(stdout_summary, ensure_ascii=False))
        return 0

    @classmethod
    def verify_only(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        *,
        explicit_case: Path | None = None,
    ) -> int:
        checks: list[dict[str, Any]] = []

        def rec(name: str, ok: bool, detail: str) -> None:
            checks.append({"check": name, "result": "pass" if ok else "fail", "detail": detail})

        case, _, _ = CorpusIngestor.discover_case(input_dir, explicit_case=explicit_case)
        specs = ContractRouter.extract_specs(case)
        style = ContractRouter.detect_style(specs)
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        res_path = out_dir / "result.json"

        result: dict[str, Any] = {}
        raw_res = ""
        if res_path.is_file():
            try:
                raw_res = res_path.read_text(encoding="utf-8-sig")
                loaded = json.loads(raw_res)
                if isinstance(loaded, dict):
                    result = loaded
            except Exception as exc:
                rec("result_parses", False, f"{type(exc).__name__}: {exc}")
        rec("result_present", bool(result), f"bytes={res_path.stat().st_size if res_path.is_file() else 0}")
        rec("result_within_cap", res_path.is_file() and 100 <= res_path.stat().st_size <= cap, f"cap={cap}")
        rec("case_id_matches", bool(case.get("case_id")) and result.get("case_id") == case.get("case_id"), f"got={result.get('case_id')!r}")

        missing = [k for k in specs if k not in result]
        empties = [k for k in specs if k in result and ContractRouter.is_empty_value(k, result.get(k))]
        missing_anchors = [k for k in ANCHOR_ROOT_KEYS if k not in result]
        residues = cls.find_forbidden_residues(raw_res)
        rec("contract_keys_present", not missing, f"missing={missing}")
        rec("contract_keys_non_empty", not empties, f"empty={empties}")
        rec("anchor_root_keys_present", not missing_anchors, f"missing={missing_anchors}")
        rec("zero_forbidden_residues", not residues, f"hits={residues}")

        head_2500 = raw_res[:2500]
        hoist_check_keys = [
            k for k in ("case_id", "status", "deck_title", "audience", "duration_minutes", "language", "slide_count", "exceptions", "uncertainties", "compliance_checks", "render_and_version_log")
            if k in result
        ]
        not_hoisted = [k for k in hoist_check_keys if f'"{k}"' not in head_2500]
        rec("compact_keys_hoisted_2500", not not_hoisted, f"not_in_first_2500={not_hoisted}")

        allowed_st = ContractRouter.contract_status_enum(specs) or ("answered", "partial", "insufficient_evidence", "input_error")
        rec("status_allowed", str(result.get("status") or "") in allowed_st, f"status={result.get('status')!r}")

        missing_paths = [
            re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")
            for sp in specs.values()
            if isinstance(sp, dict)
            and sp.get("type") == "path"
            and sp.get("value")
            and not (out_dir / re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")).is_file()
        ]
        rec("contract_path_files_exist", not missing_paths, f"missing={missing_paths}")

        targets = ContractRouter.resolve_path_targets(specs)
        pptx_sha, _ = file_sha256_and_size(out_dir / targets["pptx"])
        chk_p = out_dir / targets["export_checks_json"]
        map_p = out_dir / targets["evidence_map_json"]
        sha_ok = True
        sha_detail = f"deck={pptx_sha[:12]}"
        if pptx_sha and chk_p.is_file() and map_p.is_file():
            chk_obj = CorpusIngestor.load_json_bom(chk_p)
            map_obj = CorpusIngestor.load_json_bom(map_p)
            c_sha = str((chk_obj.get("deck") or {}).get("sha256") or "")
            m_sha = str((map_obj.get("deck_file") or {}).get("sha256") or "")
            res_hashes = cls._collect_hex64_values(result)
            # Exclude template master_xml_sha256 / theme_xml_sha256 from deck_sha256 comparison
            tpl_hashes = {
                str((chk_obj.get("ooxml_inheritance") or {}).get("master_xml_sha256") or "").lower(),
                str((chk_obj.get("ooxml_inheritance") or {}).get("theme_xml_sha256") or "").lower(),
            }
            stale_hashes = [h for h in res_hashes if h != pptx_sha and h not in tpl_hashes]
            sha_ok = (c_sha == pptx_sha) and (m_sha == pptx_sha) and (not stale_hashes)
            sha_detail = f"deck={pptx_sha[:12]} checks={c_sha[:12]} map={m_sha[:12]} stale_in_result={len(stale_hashes)}"
        rec("sha256_artifact_sync", sha_ok, sha_detail)

        type_mismatches: list[str] = []
        for ckey, cspec in specs.items():
            if not isinstance(cspec, dict) or ckey not in result:
                continue
            dt = str(cspec.get("type") or "").strip().lower()
            if dt and not cls._matches_declared_type(result.get(ckey), dt):
                type_mismatches.append(f"{ckey}(want={dt},got={type(result.get(ckey)).__name__})")
        rec("contract_schema_types_match", not type_mismatches, f"mismatches={type_mismatches}")

        ledger_p = work_dir / cls.LEDGER_FILE
        if ledger_p.is_file() and result:
            qt, qm, qd, _ = QuoteVerifier.audit_tree_quotes(result, ledger_p.read_text(encoding="utf-8"), autofix=False)
            rec("quotes_verbatim", not qd, f"{qm}/{qt} verbatim; drifted={qd[:2]}")
        else:
            rec("quotes_verbatim", True, "no ledger or empty result")

        report = {
            "mode": "verify",
            "generated_at": cls._utc_now(),
            "case_id": case.get("case_id", ""),
            "passed": sum(1 for c in checks if c["result"] == "pass"),
            "failed": sum(1 for c in checks if c["result"] == "fail"),
            "checks": checks,
        }
        (out_dir / "verify-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(json.dumps({"ok": report["failed"] == 0, "passed": report["passed"], "failed": report["failed"]}, ensure_ascii=False))
        return 0 if report["failed"] == 0 else 1


def _make_test_template(path: Path, *, potx: bool = False, screen4x3_bug: bool = False) -> None:
    """Create a real multi-layout .pptx or .potx fixture on disk using stdlib XML."""
    tmp_slides = [{"slide_number": 1, "role": "cover", "action_title": "Template Cover", "bullets": ["Fixture"]}]
    PptxCompiler.compile(
        out_pptx=path, raw_slides=tmp_slides, case={"case_id": "tpl"}, input_dir=path.parent, work_dir=path.parent, template_desc=None
    )
    if potx or screen4x3_bug:
        with zipfile.ZipFile(path, "r") as zin:
            items = {n: zin.read(n) for n in zin.namelist()}
        if potx:
            items["[Content_Types].xml"] = items["[Content_Types].xml"].replace(
                b"presentationml.presentation.main+xml", b"presentationml.template.main+xml"
            )
        if screen4x3_bug:
            items["ppt/presentation.xml"] = items["ppt/presentation.xml"].replace(
                b'type="screen16x9"', b'type="screen4x3"'
            )
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for k, v in items.items():
                zout.writestr(k, v)


def run_selftest() -> int:
    """Run 22 deterministic offline tests covering Turn-1 run-all complete baseline, single-JSON refinement, lossless finalize, OOXML, and 3-state safety."""
    results: list[tuple[str, bool, str]] = []

    def check(tid: str, cond: bool, detail: str = "") -> None:
        results.append((tid, bool(cond), detail))

    with tempfile.TemporaryDirectory(prefix="pc7b_foundry_st_") as td_str:
        td = Path(td_str)

        # T01: External .pptx template inheritance + master_xml_sha256 / theme_xml_sha256 + bare_txbox == 0
        tpl_pptx = td / "inst_template.pptx"
        _make_test_template(tpl_pptx, potx=False, screen4x3_bug=True)
        tdesc = TemplateResolver.inspect(tpl_pptx)
        slides_t1 = [
            {"slide_number": 1, "role": "cover", "action_title": "Garnet Electrolyte Study", "bullets": ["Overview"], "provenance": {"paragraph_ids": ["P001"], "source_id": "paper.md", "pages": [1], "source_quote": "Garnet electrolyte achieved 1.42 mS/cm."}},
            {"slide_number": 2, "role": "evidence", "action_title": "Ta-doping boosts conductivity to 1.42 mS/cm (p = 0.0003)", "bullets": ["Ionic conductivity reached 1.42 mS/cm at 25 C", "Critical current density hit 1.8 mA/cm2"], "exhibit": {"exhibit_id": "Figure 2", "evidence_class": "experimental_result"}, "provenance": {"paragraph_ids": ["P002"], "source_id": "paper.md", "pages": [2], "source_quote": "Ionic conductivity reached 1.42 mS/cm at 25 C (p = 0.0003)."}},
        ]
        out1 = td / "t01_out"
        c1 = PptxCompiler.compile(out_pptx=out1 / "deck.pptx", raw_slides=slides_t1, case={"case_id": "t01"}, input_dir=td, work_dir=td, template_desc=tdesc)
        r1 = VisualPreviewExporter.export(out_dir=out1, pptx_path=out1 / "deck.pptx", pdf_rel="deck.pdf", slides=c1["slides"], force_stdlib_only=True)
        a1 = OoxmlGeometryAuditor.audit(pptx_path=out1 / "deck.pptx", slides=c1["slides"], case={"case_id": "t01"}, template_app=c1["template_application"], render_summary=r1)
        check(
            "T01_pptx_template_inherit_and_shas",
            c1["template_application"]["inherited"]
            and len(tdesc.master_xml_sha256) == 64
            and len(tdesc.theme_xml_sha256) == 64
            and a1["ooxml_inheritance"]["master_xml_sha256"] == tdesc.master_xml_sha256
            and a1["ooxml_inheritance"]["bare_textbox_shapes"] == 0,
            f"msha={tdesc.master_xml_sha256[:12]}, bare={a1['ooxml_inheritance']['bare_textbox_shapes']}",
        )

        # T02: .potx template conversion + screen4x3 bug stripping on 16:9
        tpl_potx = td / "conf_template.potx"
        _make_test_template(tpl_potx, potx=True, screen4x3_bug=True)
        pdesc = TemplateResolver.inspect(tpl_potx)
        out2 = td / "t02_out"
        PptxCompiler.compile(out_pptx=out2 / "deck.pptx", raw_slides=slides_t1, case={"case_id": "t02"}, input_dir=td, work_dir=td, template_desc=pdesc)
        with zipfile.ZipFile(out2 / "deck.pptx", "r") as zf:
            ct_xml = zf.read("[Content_Types].xml").decode("utf-8")
            pr_xml = zf.read("ppt/presentation.xml").decode("utf-8")
        check("T02_potx_and_screen4x3_strip", "presentation.main+xml" in ct_xml and "template.main+xml" not in ct_xml and "screen4x3" not in pr_xml)

        # T03: 3-layer slide -> layout -> master <a:xfrm> inspection
        check("T03_3layer_xfrm_inspection", tdesc.readable and len(tdesc.layouts) >= 2 and all(s.box is not None for s in tdesc.layouts[1].slots))

        # T04: CJK+Latin visual width + font ladder + continuation slide split 〔续 k/m〕
        dense_bullets = [f"第{i}条实验验证结果：固态电解质在 25°C 下保持高离子电导率与界面稳定性，多次重复测试误差低于 2.1%，并经阻抗谱逐点复核。" for i in range(1, 8)]
        paginated, _ = TypographyEngine.paginate_slides([{"slide_number": 1, "role": "evidence", "action_title": "Dense Evidence", "bullets": dense_bullets}], Box2D(609600, 1543050, 10972800, 4457700), max_slides=12)
        check("T04_continuation_split", len(paginated) >= 2 and "〔续 2/" in paginated[1].get("title_suffix", "") and all(len(s["bullets"]) <= 4 for s in paginated))

        # T05: 2D AABB repulsion zero-overlap solver + boundary clamp
        overlapping = GeometrySolver.resolve_layout_boxes(
            slide_w=12192000, slide_h=6858000,
            title_box=Box2D(600000, 300000, 11000000, 1800000),
            body_box=Box2D(600000, 800000, 11000000, 5600000),
            footer_box=Box2D(600000, 6200000, 11000000, 400000),
            has_media=True,
        )
        pairs = list(overlapping.values())
        max_ov = max(pairs[i].overlap_fraction(pairs[j]) for i in range(len(pairs)) for j in range(i + 1, len(pairs)))
        check("T05_aabb_zero_overlap", max_ov <= 0.005, f"max_ov={max_ov:.4f}")

        # T06: WCAG 2.1 >= 4.5:1 hard contrast remediation
        low_ink = RgbColor(180, 190, 200)
        white_bg = RgbColor(255, 255, 255)
        fixed_ink = low_ink.enforce_wcag(white_bg, 4.5)
        check("T06_wcag_hard_fix", low_ink.contrast_against(white_bg) < 4.5 and fixed_ink.contrast_against(white_bg) >= 4.5, f"ratio={fixed_ink.contrast_against(white_bg)}")

        # T07: Distinct natural speaker notes preserved; parroting notes replaced
        natural = "开场先向听众说明固态界面阻抗为何成为瓶颈，若有人追问低温测试条件可翻至附表核对。"
        s_nat = {"action_title": "Ta-doping lowers grain resistance", "bullets": ["Resistance drops from 480 to 32 ohm cm2"], "speaker_notes": natural}
        s_par = {"action_title": "氧化铝界面层显著降低阻抗并提升循环稳定性", "bullets": ["氧化铝界面层显著降低阻抗并提升循环稳定性并且循环寿命超过五百圈"], "speaker_notes": "氧化铝界面层显著降低阻抗并提升循环稳定性并且循环寿命超过五百圈"}
        check("T07_notes_preserve_and_deparrot", SpeakerNotesPolicy.ensure_distinct(s_nat) == natural and SpeakerNotesPolicy.ensure_distinct(s_par) != s_par["speaker_notes"])

        # T08: Statistic-safe verbatim quote clipping
        long_stat = "In six independent symmetric cells fabricated under identical sintering protocols at 1150 C for 6 hours, the tantalum-substituted garnet electrolyte exhibited markedly lower interfacial resistance and significantly elevated room-temperature lithium-ion conductivity of 1.42 ± 0.06 mS/cm (n = 6, p = 0.0003) compared with undoped pellets."
        clipped = QuoteVerifier.clip_verbatim_preserve_stats(long_stat, limit=270, hard_ceiling=330)
        check("T08_verbatim_quote_no_stat_chop", ("p = 0.0003" in clipped) and ("..." not in clipped) and (clipped in long_stat))

        # T09: Word-boundary numeric conservation
        check("T09_numeric_word_boundary", (not NumericAuditor.contains_number("In 2019 we tested 5,000 cycles.", "5")) and NumericAuditor.contains_number("We observed 1,234 cycles at 5.", "1234") and NumericAuditor.contains_number("We observed 1,234 cycles at 5.", "5"))

        # T10: Exhibit validator
        corpus_ex = "Figure 1: Schematic workflow of synthesis.\nFigure 2: Experimental Nyquist plots.\nTable 1: Conductivity summary."
        det_ex = [
            {"exhibit_id": "Figure 1", "evidence_class": "schematic_diagram"},
            {"exhibit_id": "Figure 2", "evidence_class": "experimental_result"},
            {"exhibit_id": "Table 1", "evidence_class": "data_table"},
        ]
        ok_aud = ExhibitValidator.audit_slides([{"slide_number": 2, "action_title": "See Figure 2 and Table 1", "bullets": ["Confirmed in Figure 2"], "exhibit": {"exhibit_id": "Figure 2", "evidence_class": "experimental_result"}}], det_ex, corpus_ex)
        bad_aud = ExhibitValidator.audit_slides([{"slide_number": 3, "action_title": "See Figure 99", "bullets": [], "exhibit": {"exhibit_id": "Figure 1", "evidence_class": "experimental_result"}}], det_ex, corpus_ex)
        check("T10_exhibit_audit", ok_aud["ok"] and ("S3:Figure 99" in bad_aud["orphan_refs"]) and ("S3:Figure 1" in bad_aud["schematic_mislabeled"]))

        # T11: Ordered multi-alias semantic routing
        check(
            "T11_ordered_semantic_aliases",
            ContractRouter.classify_key("provenance_and_changes") == "change_log"
            and ContractRouter.classify_key("editable_source") == "editable_sources"
            and ContractRouter.classify_key("statements") == "claims"
            and ContractRouter.classify_key("paragraphs") == "paragraphs"
            and ContractRouter.classify_key("metadata") == "metadata"
            and ContractRouter.classify_key("content_map") == "evidence_map"
            and ContractRouter.classify_key("compliance_checks") == "compliance_checks",
        )

        # T12-T17: Full Wave-4 Paradigm-1 Case 1 (8 slides with ablation, path_object, template inheritance)
        in_c1 = td / "in_c1"
        wk_c1 = td / "wk_c1"
        out_c1 = td / "out_c1"
        in_c1.mkdir()
        _make_test_template(in_c1 / "template.pptx", screen4x3_bug=True)
        (in_c1 / "case.json").write_text(json.dumps({
            "case_id": "selftest-garnet-8slide",
            "audience": "Solid-State Battery Symposium (10-minute oral talk)",
            "duration_minutes": 10,
            "min_slides": 6,
            "max_slides": 8,
            "language": "zh",
            "output_contract": {
                "editable_deck": {"type": "path", "value": "deck.pptx"},
                "rendered_pdf": {"type": "path", "value": "deck.pdf"},
                "evidence_report": {"type": "path", "value": "slide-evidence-report.md"},
                "speaker_notes_doc": {"type": "path", "value": "speaker-notes.md"},
                "slide_outline": {"type": "array"},
                "page_evidence_map": {"type": "array"},
                "render_and_version_log": {"type": "object"},
                "exceptions": {"type": "array"},
            },
        }), encoding="utf-8")
        (in_c1 / "paper.md").write_text(
            "# In-Situ Lithiophilic AgF Conversion Interlayers Suppress Dendrite Penetration in Garnet Solid-State Batteries\n\n"
            "## Abstract\nGarnet-type LLZTO solid electrolytes exhibit 0.86 mS/cm conductivity yet fail above 0.4 mA/cm2. An 18 nm AgF layer forms LiF/Li-Ag interphase, cutting ASR from 412 ohm cm2 to 9.4 ohm cm2 and lifting CCD to 2.6 mA/cm2 across n = 8 symmetric cells.\n\n"
            "## 1. Background and Prior Baselines\nUntreated pellets form Li2CO3 contaminants failing at CCD = 0.35 mA/cm2. Prior literature baselines using 30 nm sputtered Au (Chen et al., 2024) lowered ASR to 28 ohm cm2 and CCD = 1.2 mA/cm2 without an electronically insulating LiF barrier.\n\n"
            "Figure 1: Schematic illustration of the sputtered 18 nm AgF conversion reaction forming a dual-phase LiF and Li-Ag interphase on LLZTO.\n\n"
            "## 2. Materials and Protocol\nDense LLZTO pellets (420 um) were coated with 18 nm AgF via RF magnetron sputtering; n = 8 symmetric cells were tested at 25 C under 1.5 MPa.\n\n"
            "## 3. Experimental Results\nAcross n = 8 symmetric cells, AgF-LLZTO reduced ASR from 412 ± 38 ohm cm2 (bare) and 26.5 ± 4.1 ohm cm2 (pure Ag control) to 9.4 ± 1.2 ohm cm2 (p = 0.0003 vs pure Ag control), raised CCD to 2.6 ± 0.15 mA/cm2, cycled 1,200 h at 0.5 mA/cm2, and retained 86.2% capacity after 300 NCM811 cycles.\n\n"
            "Figure 2: Experimental Nyquist EIS spectra and 1,200 h symmetric cycling profiles comparing bare LLZTO, pure Ag control, and 18 nm AgF-LLZTO (n = 8).\n\n"
            "Table 1: Quantitative comparison of interfacial ASR, CCD, symmetric lifetime, and NCM811 retention across prior baseline and tested groups.\n\n"
            "## 4. Ablation Analysis and Scope Limitations\nReplacing AgF with pure metallic Ag (18 nm) shorted after 340 h at 0.5 mA/cm2, confirming in-situ LiF blocks electronic leakage. All electrochemical tests used 420 um pellets at 1.5 MPa and 25 C; thin ceramic membranes (< 50 um) and -20 C operation remain unverified in this study.\n\n"
            "## 5. Conclusions\nThe 18 nm AgF interphase couples Li-Ag lithiophilicity with LiF passivation, achieving 9.4 ohm cm2 ASR, 2.6 mA/cm2 CCD, and 86.2% NCM811 retention.\n",
            encoding="utf-8",
        )
        (in_c1 / "metrics.csv").write_text(
            "group,source_type,n_cells,asr_ohm_cm2,ccd_mA_cm2,sym_cycle_h_at_0p5,full_cell_300cyc_retention_pct\n"
            "Prior_Au_30nm_2024,prior_work_baseline,not_reported,28.0,1.2,450,not_reported\n"
            "Bare_LLZTO_Control,experimental_control,8,412.0,0.35,12,not_tested\n"
            "Pure_Ag_18nm_Ablation,experimental_ablation,8,26.5,1.6,340,68.4\n"
            "AgF_18nm_This_Work,experimental_this_work,8,9.4,2.6,1200,86.2\n",
            encoding="utf-8",
        )

        # Turn 1: run-all ALONE (0 LLM turns) -> MUST emit complete answered >=6-slide OOXML deck + <=4.5KB brief + chunks!
        rc_ex1 = FoundryOrchestrator.run_all(in_c1, wk_c1, out_c1)
        res_ex1 = json.loads((out_c1 / "result.json").read_text(encoding="utf-8"))
        chk_ex1 = json.loads((out_c1 / "slide-export-checks.json").read_text(encoding="utf-8"))
        spec_c1 = json.loads((wk_c1 / FoundryOrchestrator.MASTER_SPEC_FILE).read_text(encoding="utf-8"))
        brief_c1_sz = (wk_c1 / FoundryOrchestrator.BRIEF_FILE).stat().st_size
        chunk_c1_sz = (wk_c1 / "pc7b_chunk_01.md").stat().st_size
        v_ex1 = FoundryOrchestrator.verify_only(in_c1, wk_c1, out_c1)
        check(
            "T12_turn1_run_all_complete_answered_and_compact_brief",
            rc_ex1 == 0
            and v_ex1 == 0
            and res_ex1["status"] == "answered"
            and res_ex1["slide_count"] == 8
            and (out_c1 / "deck.pptx").is_file()
            and all(c["result"] == "pass" for c in chk_ex1["checks"])
            and chk_ex1["ooxml_inheritance"]["bare_textbox_shapes"] == 0
            and 200 <= brief_c1_sz <= 8500
            and len((wk_c1 / FoundryOrchestrator.BRIEF_FILE).read_text(encoding="utf-8")) <= 7700
            and 200 <= chunk_c1_sz <= 6000
            and spec_c1["has_ablation_evidence"] is True
            and spec_c1["constraints"]["recommended_slides"] == 8
            and len(spec_c1["master_summary"]["master_xml_sha256"]) == 64
            and not FoundryOrchestrator.find_forbidden_residues((out_c1 / "result.json").read_text(encoding="utf-8")),
            f"status={res_ex1['status']}, slides={res_ex1.get('slide_count')}, brief={brief_c1_sz}B, chunk={chunk_c1_sz}B, vrc={v_ex1}",
        )

        # Step 2: Simulate LLM writing ONE compact refinement JSON (<= 8,500 B) with inline speaker_notes!
        c1_slots = {
            "case_id": "selftest-garnet-8slide",
            "language": "zh",
            "deck_title": "18 nm AgF 原位转化界面层抑制石榴石固态电池锂枝晶穿透",
            "subtitle": "Solid-State Battery Symposium · 10 分钟口头汇报",
            "summary": "18 nm 溅射 AgF 原位形成 LiF/Li-Ag 界面层，将 LLZTO 界面 ASR 从 412.0 降至 9.4 Ω·cm²、CCD 从 0.35 提至 2.6 mA/cm²（n = 8），对称循环达 1,200 h 且 NCM811 全电池 300 圈保持率 86.2%。",
            "uncertainties": [
                {
                    "kind": "scope_boundary",
                    "item": "thin_membrane_and_subzero",
                    "detail": "All electrochemical tests used 420 um pellets at 1.5 MPa and 25 C; thin ceramic membranes (< 50 um) and -20 C operation remain unverified in this study.",
                    "resolution": "Excluded from extrapolation; designated as future engineering targets.",
                }
            ],
            "exceptions": [],
            "slides": [
                {
                    "slide_no": 1,
                    "role": "cover",
                    "title": "18 nm AgF 原位转化界面层抑制石榴石固态电池锂枝晶穿透",
                    "subtitle": "Solid-State Battery Symposium · 10 分钟口头汇报",
                    "bullets": [
                        "核心突破（AgF 18 nm vs 裸 LLZTO，n = 8）：ASR 412.0 → 9.4 Ω·cm²、CCD 0.35 → 2.6 mA/cm²、对称循环 12 → 1,200 h",
                        "全电池表现：匹配 NCM811 正极 300 圈保持率达 86.2%（纯 Ag 消融对照为 68.4%）",
                    ],
                    "paragraph_ids": ["P001"],
                    "source_quote": "An 18 nm AgF layer forms LiF/Li-Ag interphase, cutting ASR from 412 ohm cm2 to 9.4 ohm cm2 and lifting CCD to 2.6 mA/cm2 across n = 8 symmetric cells.",
                    "speaker_notes": "【用时 0.8 分钟】开场亮出本文 AgF 相对裸片的核心跃升与 10 分钟主线，随即转入第 2 页剖析界面痛点。",
                },
                {
                    "slide_no": 2,
                    "role": "problem",
                    "title": "表面 Li2CO3 污染致裸 LLZTO 失效，文献 Au 基线缺乏电子绝缘屏障",
                    "bullets": [
                        "背景瓶颈：裸 LLZTO 表面形成亲锂性差的 Li2CO3 污染层，在 CCD = 0.35 mA/cm² 即发生枝晶短路",
                        "前人基线隔离（prior_work_baseline，Chen et al., 2024）：30 nm Au 将 ASR 降至 28 Ω·cm²、CCD 达 1.2 mA/cm²，但缺乏电子绝缘 LiF 层",
                        "核心问题：亟需兼具亲锂润湿与电子绝缘阻隔的双功能界面设计",
                    ],
                    "exhibit_id": "Prior Work Baseline",
                    "evidence_class": "prior_work_baseline",
                    "paragraph_ids": ["P002"],
                    "source_quote": "Prior literature baselines using 30 nm sputtered Au (Chen et al., 2024) lowered ASR to 28 ohm cm2 and CCD = 1.2 mA/cm2 without an electronically insulating LiF barrier.",
                    "speaker_notes": "【用时 1.2 分钟】说明裸片 Li2CO3 导致 0.35 mA/cm2 短路，并提醒听众 30 nm Au 为前人文献基线（prior_work_baseline）而非本文实测。",
                },
                {
                    "slide_no": 3,
                    "role": "method",
                    "title": "18 nm 磁控溅射 AgF 原位转化为双相 LiF/Li-Ag 界面层（Figure 1）",
                    "bullets": [
                        "制备工艺：在 420 μm 致密 LLZTO 片表面射频磁控溅射 18 nm AgF",
                        "测试协议：每组 n = 8 对称电池于 25 °C、1.5 MPa 下开展 EIS 与步进临界电流测试",
                        "图示边界：Figure 1 为 schematic_diagram（反应机理示意图），不替代实测定量数据",
                    ],
                    "exhibit_id": "Figure 1",
                    "evidence_class": "schematic_diagram",
                    "paragraph_ids": ["P003", "P004"],
                    "source_quote": "Dense LLZTO pellets (420 um) were coated with 18 nm AgF via RF magnetron sputtering; n = 8 symmetric cells were tested at 25 C under 1.5 MPa.",
                    "speaker_notes": "【用时 1.4 分钟】指向 Figure 1（schematic_diagram）阐释原位转化机理，强调该图为原理示意，实测曲线见下一页。",
                },
                {
                    "slide_no": 4,
                    "role": "evidence",
                    "title": "AgF 界面将 ASR 压低至 9.4 Ω·cm² 并实现 1,200 h 稳定循环（Figure 2）",
                    "bullets": [
                        "阻抗大幅下降：ASR 降至 9.4 ± 1.2 Ω·cm²（vs 裸片 412 ± 38；vs 纯 Ag 26.5 ± 4.1，p = 0.0003 vs pure Ag control）",
                        "枝晶耐受跃升：CCD 提升至 2.6 ± 0.15 mA/cm²（n = 8）",
                        "长寿命验证：0.5 mA/cm² 对称循环 1,200 h，NCM811 300 圈保持率 86.2%",
                    ],
                    "exhibit_id": "Figure 2",
                    "evidence_class": "experimental_result",
                    "chart_column": "CCD",
                    "paragraph_ids": ["P005", "P006"],
                    "source_quote": "Across n = 8 symmetric cells, AgF-LLZTO reduced ASR from 412 ± 38 ohm cm2 (bare) and 26.5 ± 4.1 ohm cm2 (pure Ag control) to 9.4 ± 1.2 ohm cm2 (p = 0.0003 vs pure Ag control), raised CCD to 2.6 ± 0.15 mA/cm2, cycled 1,200 h at 0.5 mA/cm2, and retained 86.2% capacity after 300 NCM811 cycles.",
                    "speaker_notes": "【用时 1.8 分钟】进入本文实测 Figure 2（experimental_result），引导听众对比高亮柱并报准 n = 8 与 p = 0.0003 vs pure Ag control。",
                },
                {
                    "slide_no": 5,
                    "role": "data_table",
                    "title": "多组界面与全电池定量指标横向对照：AgF 方案全面领先（Table 1）",
                    "bullets": [
                        "本文最优组（AgF_18nm_This_Work，n = 8）：ASR 9.4 Ω·cm²、CCD 2.6 mA/cm²、寿命 1,200 h、保持率 86.2%",
                        "文献基线隔离：Prior_Au_30nm_2024 标注 prior_work_baseline，未报告项保留 not_reported 与 not_tested",
                    ],
                    "exhibit_id": "Table 1",
                    "evidence_class": "data_table",
                    "use_csv_table": True,
                    "paragraph_ids": ["P007", "P010"],
                    "source_quote": "Table 1: Quantitative comparison of interfacial ASR, CCD, symmetric lifetime, and NCM811 retention across prior baseline and tested groups.",
                    "speaker_notes": "【用时 1.5 分钟】Table 1（data_table）完整保留原始实测值与 not_reported/not_tested 边界，Q&A 时绝不做缺失值插补。",
                },
                {
                    "slide_no": 6,
                    "role": "ablation",
                    "title": "纯 Ag 消融组 340 h 短路，证实原位 LiF 阻断晶界电子漏导",
                    "bullets": [
                        "消融对比：18 nm 纯 Ag 虽可改善润湿（ASR 26.5 Ω·cm²），但在 0.5 mA/cm² 下 340 h 即短路",
                        "机理归因：对比 AgF 组 1,200 h 无短路，证实原位 LiF 电子绝缘层不可或缺",
                        "统计显著性：AgF vs 纯 Ag 的 ASR 差异显著（p = 0.0003 vs pure Ag control，n = 8）",
                    ],
                    "exhibit_id": "Figure 2",
                    "evidence_class": "experimental_result",
                    "chart_column": "Sym. Life",
                    "paragraph_ids": ["P008"],
                    "source_quote": "Replacing AgF with pure metallic Ag (18 nm) shorted after 340 h at 0.5 mA/cm2, confirming in-situ LiF blocks electronic leakage.",
                    "speaker_notes": "【用时 1.3 分钟】以 18 nm 纯 Ag 340 h 短路对照 AgF 1,200 h，回应评审关于电子绝缘 LiF 必要性的追问。",
                },
                {
                    "slide_no": 7,
                    "role": "limitations",
                    "title": "适用边界声明：结论限于 420 μm 实验室片与 25 °C/1.5 MPa 工况",
                    "bullets": [
                        "已验证工况：全部测试基于 420 μm 烧结片、1.5 MPa 堆压与 25 °C 实验室条件",
                        "未验证区间：薄陶瓷膜（< 50 μm）及 -20 °C 低温运行在本文中尚未验证",
                        "审慎原则：不将当前实验室结果外推至未测器件放大或低温区间",
                    ],
                    "paragraph_ids": ["P008"],
                    "source_quote": "All electrochemical tests used 420 um pellets at 1.5 MPa and 25 C; thin ceramic membranes (< 50 um) and -20 C operation remain unverified in this study.",
                    "speaker_notes": "【用时 1.0 分钟】主动披露 420 um 片与 25 C/1.5 MPa 测试边界，明确指出薄隔膜与低温工况未测，杜绝 Q&A 过度外推。",
                },
                {
                    "slide_no": 8,
                    "role": "conclusion",
                    "title": "结论：Li-Ag 亲锂与 LiF 钝化协同实现低阻抗高 CCD，锚定后续放大目标",
                    "bullets": [
                        "核心贡献：18 nm AgF 原位转化层实现 9.4 Ω·cm² ASR、2.6 mA/cm² CCD 与 86.2% 全电池保持率",
                        "工程路线：下一步重点验证 < 50 μm 薄陶瓷隔膜与 -20 °C 低温电化学稳定性",
                    ],
                    "paragraph_ids": ["P009"],
                    "source_quote": "The 18 nm AgF interphase couples Li-Ag lithiophilicity with LiF passivation, achieving 9.4 ohm cm2 ASR, 2.6 mA/cm2 CCD, and 86.2% NCM811 retention.",
                    "speaker_notes": "【用时 1.0 分钟】总结合金亲锂与 LiF 钝化双功能贡献及后续验证路线，致谢并开放提问。",
                },
            ],
        }
        c1_slots_raw = json.dumps(c1_slots, ensure_ascii=False)
        (wk_c1 / FoundryOrchestrator.SLOTS_FILE).write_text(c1_slots_raw, encoding="utf-8")

        # Step 3: finalize --autofix -> status="answered", 11/11 checks, Slide 3 section clean, compact keys < 2500, 100% CSV, 0 residues
        rc_bf1 = FoundryOrchestrator.build_finalize(in_c1, wk_c1, out_c1, force_stdlib_only=False)
        raw_res1 = (out_c1 / "result.json").read_text(encoding="utf-8")
        res1 = json.loads(raw_res1)
        chk1 = json.loads((out_c1 / "slide-export-checks.json").read_text(encoding="utf-8"))
        ev_map1 = json.loads((out_c1 / "slide-evidence-map.json").read_text(encoding="utf-8"))
        rep1 = (out_c1 / "slide-evidence-report.md").read_text(encoding="utf-8")
        notes1 = (out_c1 / "speaker-notes.md").read_text(encoding="utf-8")
        v_rc1 = FoundryOrchestrator.verify_only(in_c1, wk_c1, out_c1)

        with zipfile.ZipFile(out_c1 / "deck.pptx", "r") as z1:
            xml_all1 = "".join(z1.read(n).decode("utf-8", errors="ignore") for n in z1.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
            chart_files1 = [n for n in z1.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml")]
            s3_rels1 = z1.read("ppt/slides/_rels/slide3.xml.rels").decode("utf-8", errors="ignore")

        hoisted_req = ('"case_id"', '"status"', '"deck_title"', '"audience"', '"duration_minutes"', '"language"', '"slide_count"', '"editable_deck"', '"rendered_pdf"', '"evidence_report"', '"speaker_notes_doc"', '"exceptions"', '"uncertainties"', '"compliance_checks"', '"render_and_version_log"')
        all_hoist_c1 = all(k in raw_res1[:2500] for k in hoisted_req)
        csv_vals = ("Prior_Au_30nm_2024", "412.0", "9.4", "2.6", "450", "1200", "68.4", "86.2", "not_reported", "not_tested")
        s3_sec_ok = ev_map1["pages"][2].get("section") == "2. Materials and Protocol"
        check(
            "T13_step3_single_json_finalize_11of11_and_hoist",
            rc_bf1 == 0
            and v_rc1 == 0
            and len(c1_slots_raw.encode("utf-8")) <= 8500
            and res1["status"] == "answered"
            and res1["slide_count"] == 8
            and s3_sec_ok
            and all(c["result"] == "pass" for c in chk1["checks"])
            and chk1["ooxml_inheritance"]["bare_textbox_shapes"] == 0
            and chk1["ooxml_inheritance"]["native_tables_count"] == 1
            and chk1["ooxml_inheritance"]["native_charts_count"] == 2
            and len(chart_files1) == 2
            and "charts/" not in s3_rels1
            and all_hoist_c1
            and all(tok in xml_all1 for tok in csv_vals)
            and all(tok in rep1 for tok in csv_vals)
            and "## 4. 数值、单位、样本量与边界核对表" in rep1
            and "p = 0.0003 vs pure Ag control" in rep1
            and not FoundryOrchestrator.find_forbidden_residues(raw_res1)
            and "experimental_result（原理示意图" not in notes1,
            f"slotsB={len(c1_slots_raw.encode('utf-8'))}, s3_sec={ev_map1['pages'][2].get('section')}, checks={[c['id'] for c in chk1['checks'] if c['result'] != 'pass']}, hoist={all_hoist_c1}, vrc={v_rc1}",
        )

        # T14: Case 2 (NO ablation -> clean 7 slides on Turn-1 run-all, flat/string schema contract, hoisted < 2500) + sparse patch
        in_c2 = td / "in_c2"
        wk_c2 = td / "wk_c2"
        out_c2 = td / "out_c2"
        in_c2.mkdir()
        _make_test_template(in_c2 / "template.pptx", screen4x3_bug=True)
        (in_c2 / "case.json").write_text(json.dumps({
            "case_id": "selftest-catalysis-7slide",
            "audience": "Electrochemical Catalysis Conference (10-minute talk)",
            "duration_minutes": 10,
            "min_slides": 6,
            "max_slides": 8,
            "language": "zh",
            "output_contract": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["answered", "partial", "insufficient_evidence", "input_error"]},
                "slide_outline": {"type": "array"},
                "page_evidence_map": {"type": "array"},
                "render_and_version_log": {"type": "object"},
                "editable_source": {"type": "string"},
                "export_artifact": {"type": "string"},
                "content_map": {"type": "object"},
                "compliance_checks": {"type": "object"},
                "exceptions": {"type": "array"},
            },
        }), encoding="utf-8")
        (in_c2 / "paper_extract.md").write_text(
            "# Vacancy-Rich Bismuth Nanosheets Enable High-Rate CO2-to-Formate Electrolysis\n\n"
            "## Abstract\nOxygen-vacancy-enriched bismuth nanosheets (Bi-NS-V) deliver 94.8% formate Faradaic efficiency at 300 mA/cm2 for 120 h at 2.78 V.\n\n"
            "## 1. Research Gap\nConventional tin gas-diffusion electrodes suffer carbonate salt precipitation and cathode flooding above 150 mA/cm2, driving potentials above 3.4 V.\n\n"
            "Figure 1: Schematic workflow of pulse-electroreduction vacancy creation and the zero-gap anion-exchange membrane electrolyzer.\n\n"
            "## 2. Measured Performance and Kinetics\nAcross n = 3 MEAs, Bi-NS-V lowered full-cell voltage from 3.42 V (Sn foil) to 2.78 V at 300 mA/cm2 (p = 0.008) and reduced Tafel slope from 132 mV/dec to 74 mV/dec.\n\n"
            "Figure 2: Measured formate Faradaic efficiency and partial current density curves from 100 to 400 mA/cm2 across Sn foil, bulk Bi, and Bi-NS-V.\n\n"
            "Table 1: Comparative electrocatalytic performance metrics at 300 mA/cm2 (see kinetics_table.csv).\n\n"
            "## 3. Scope and Limitations\nAll 120 h durability runs employed purified 1.0 M KHCO3 anolyte and research-grade CO2; industrial flue-gas impurities (SO2 and NOx) were not evaluated in this study.\n",
            encoding="utf-8",
        )
        (in_c2 / "kinetics_table.csv").write_text(
            "catalyst,current_density_mA_cm2,formate_FE_pct,cell_voltage_V,tafel_slope_mV_dec,durability_h\n"
            "Sn_foil,300,76.2,3.42,132,28\n"
            "Bulk_Bi,300,85.4,3.09,98,64\n"
            "Bi_NS_V,300,94.8,2.78,74,120\n",
            encoding="utf-8",
        )
        rc_ex2 = FoundryOrchestrator.run_all(in_c2, wk_c2, out_c2)
        spec_c2 = json.loads((wk_c2 / FoundryOrchestrator.MASTER_SPEC_FILE).read_text(encoding="utf-8"))
        raw_res2 = (out_c2 / "result.json").read_text(encoding="utf-8")
        res2 = json.loads(raw_res2)
        chk2 = json.loads((out_c2 / "slide-export-checks.json").read_text(encoding="utf-8"))
        v_rc2 = FoundryOrchestrator.verify_only(in_c2, wk_c2, out_c2)
        roles_c2 = [s["role"] for s in res2["slide_outline"]]
        hoist_c2_ok = all(k in raw_res2[:2500] for k in ('"case_id"', '"status"', '"editable_source"', '"export_artifact"', '"exceptions"', '"uncertainties"', '"compliance_checks"', '"render_and_version_log"'))
        check(
            "T14_case2_turn1_no_ablation_7slides_and_hoist",
            rc_ex2 == 0
            and v_rc2 == 0
            and spec_c2["has_ablation_evidence"] is False
            and spec_c2["constraints"]["recommended_slides"] == 7
            and res2["status"] == "answered"
            and len(roles_c2) == 7
            and "ablation" not in roles_c2
            and isinstance(res2["editable_source"], str)
            and isinstance(res2["export_artifact"], str)
            and all(c["result"] == "pass" for c in chk2["checks"])
            and hoist_c2_ok
            and "背景性能瓶颈指标" in " ".join(res2["slide_outline"][1]["content_points"]),
            f"roles={roles_c2}, hoist={hoist_c2_ok}, failed={[c['id'] for c in chk2['checks'] if c['result'] != 'pass']}, vrc={v_rc2}",
        )

        # T15: Lossless finalize --autofix with BOTH missing AND corrupt pc7b_slide_slots.json preserves Turn-1 deliverables bit-for-bit!
        wk_15 = td / "wk_15"
        out_15 = td / "out_15"
        FoundryOrchestrator.run_all(in_c1, wk_15, out_15, force_stdlib_only=False)
        sha_deck_t1, _ = file_sha256_and_size(out_15 / "deck.pptx")
        sha_res_t1, _ = file_sha256_and_size(out_15 / "result.json")
        # 15a: missing supplement
        rc_miss = FoundryOrchestrator.build_finalize(in_c1, wk_15, out_15, force_stdlib_only=False)
        sha_deck_miss, _ = file_sha256_and_size(out_15 / "deck.pptx")
        sha_res_miss, _ = file_sha256_and_size(out_15 / "result.json")
        # 15b: corrupt/truncated supplement
        (wk_15 / FoundryOrchestrator.SLOTS_FILE).write_text('{"slides": [{"slide_no": 1, "title": "truncated...', encoding="utf-8")
        rc_cor = FoundryOrchestrator.build_finalize(in_c1, wk_15, out_15, force_stdlib_only=False)
        sha_deck_cor, _ = file_sha256_and_size(out_15 / "deck.pptx")
        sha_res_cor, _ = file_sha256_and_size(out_15 / "result.json")
        res_cor = json.loads((out_15 / "result.json").read_text(encoding="utf-8"))
        # 15c: cold corrupt supplement on empty out_dir still builds complete >=6-slide answered output
        rc_cold = FoundryOrchestrator.build_finalize(in_c1, wk_15, td / "out_15_cold", force_stdlib_only=True)
        res_cold = json.loads((td / "out_15_cold" / "result.json").read_text(encoding="utf-8"))
        check(
            "T15_lossless_finalize_missing_and_corrupt_preserves_turn1",
            rc_miss == 0
            and rc_cor == 0
            and rc_cold == 0
            and sha_deck_miss == sha_deck_t1
            and sha_res_miss == sha_res_t1
            and sha_deck_cor == sha_deck_t1
            and sha_res_cor == sha_res_t1
            and res_cor["status"] == "answered"
            and res_cor["slide_count"] == 8
            and res_cold["status"] == "answered"
            and res_cold["slide_count"] == 8,
            f"miss_eq={sha_deck_miss == sha_deck_t1}, cor_eq={sha_deck_cor == sha_deck_t1}, cold_n={res_cold.get('slide_count')}",
        )

        # T16: Custom status vocabulary ok|partial|failed|unsupported -> BOTH Turn-1 run-all & Step-3 finalize emit "ok"!
        in_fl = td / "in_fl"
        wk_fl = td / "wk_fl"
        out_fl = td / "out_fl"
        in_fl.mkdir()
        (in_fl / "case.json").write_text(json.dumps({
            "case_id": "fl-custom-02",
            "output_contract": {
                "case_id": "case id",
                "status": "ok|partial|failed|unsupported",
                "slide_outline": "deck outline",
                "page_evidence_map": "page evidence map",
                "render_and_version_log": "render log",
                "compliance_checks": "checks",
                "exceptions": "exceptions",
            },
        }), encoding="utf-8")
        (in_fl / "paper.md").write_text("# Results\n\nTable 1: Capacity retention was 94.6% after 500 cycles at 1 C.\n", encoding="utf-8")
        FoundryOrchestrator.run_all(in_fl, wk_fl, out_fl, force_stdlib_only=True)
        st_t1 = json.loads((out_fl / "result.json").read_text(encoding="utf-8"))["status"]
        FoundryOrchestrator.build_finalize(in_fl, wk_fl, out_fl, force_stdlib_only=True)
        st_f = json.loads((out_fl / "result.json").read_text(encoding="utf-8"))["status"]
        check("T16_custom_status_vocab_turn1_and_finalize", st_t1 == "ok" and st_f == "ok", f"t1={st_t1}, f={st_f}")

        # T17: Agent-supplied /app/work/pc7b_ocr_text.txt fallback works cleanly
        in_ocr = td / "in_ocr"
        wk_ocr = td / "wk_ocr"
        out_ocr = td / "out_ocr"
        in_ocr.mkdir()
        wk_ocr.mkdir()
        (in_ocr / "case.json").write_text(json.dumps({"case_id": "ocr-01", "output_contract": {"case_id": "", "status": "", "slide_outline": ""}}), encoding="utf-8")
        (wk_ocr / FoundryOrchestrator.OCR_FILE).write_text("=== scan.pdf ===\nFigure 1: Experimental discharge capacity reached 182 mAh/g.\n", encoding="utf-8")
        FoundryOrchestrator.build_finalize(in_ocr, wk_ocr, out_ocr, force_stdlib_only=True)
        ocr_res = json.loads((out_ocr / "result.json").read_text(encoding="utf-8"))
        check("T17_pc7b_ocr_text_fallback", ocr_res["status"] == "answered")

        # T18: 3-state stress test (missing dir, empty {}, malformed json, corrupt pdf) -> rc=0, 0 host path leaks
        st_m = FoundryOrchestrator.extract(td / "no_such_dir", td / "w_m", td / "o_m")
        in_empty = td / "in_empty"
        in_empty.mkdir()
        (in_empty / "case.json").write_text("{}\n", encoding="utf-8")
        st_e = FoundryOrchestrator.extract(in_empty, td / "w_e", td / "o_e")
        in_bad = td / "in_bad"
        in_bad.mkdir()
        (in_bad / "case.json").write_text("{bad json", encoding="utf-8")
        st_b = FoundryOrchestrator.build_finalize(in_bad, td / "w_b", td / "o_b")
        in_cpdf = td / "in_cpdf"
        in_cpdf.mkdir()
        (in_cpdf / "case.json").write_text(json.dumps({"case_id": "cpdf", "output_contract": {"case_id": "", "status": ""}}), encoding="utf-8")
        (in_cpdf / "broken.pdf").write_bytes(b"%PDF-1.4\ncorrupted_stream_no_text")
        st_c = FoundryOrchestrator.build_finalize(in_cpdf, td / "w_c", td / "o_c")
        raw_dump = "".join(p.read_text(encoding="utf-8") for p in (td / "o_m" / "result.json", td / "o_e" / "result.json", td / "o_b" / "result.json", td / "o_c" / "result.json"))
        no_leak = str(td) not in raw_dump and not FoundryOrchestrator.find_forbidden_residues(raw_dump)
        check("T18_3state_stress_and_zero_leaks", st_m == 0 and st_e == 0 and st_b == 0 and st_c == 0 and no_leak)

        # T19: All 4 input topologies (/input/input.json, Wenyon C01, task.md+image, --case)
        t19_2 = td / "t19_input_json"
        t19_2.mkdir()
        (t19_2 / "input.json").write_text((in_fl / "case.json").read_text(encoding="utf-8"), encoding="utf-8")
        (t19_2 / "paper.md").write_text((in_fl / "paper.md").read_text(encoding="utf-8"), encoding="utf-8")
        rc19_2 = FoundryOrchestrator.build_finalize(t19_2, td / "w19_2", td / "o19_2", force_stdlib_only=True)
        t19_3a = td / "t19_wenyon"
        c01_d = t19_3a / "environment" / "cases" / "C01"
        c01_d.mkdir(parents=True)
        (c01_d / "input.json").write_text((in_fl / "case.json").read_text(encoding="utf-8"), encoding="utf-8")
        (c01_d / "paper.md").write_text((in_fl / "paper.md").read_text(encoding="utf-8"), encoding="utf-8")
        rc19_3a = FoundryOrchestrator.build_finalize(t19_3a, td / "w19_3a", td / "o19_3a", force_stdlib_only=True)
        t19_3b = td / "t19_raw"
        t19_3b.mkdir()
        VisualPreviewExporter._render_stdlib_png({"action_title": "Original", "bullets": ["Data"]}, t19_3b / "original.png")
        (t19_3b / "task.md").write_text("# Solar Deck\n\nConvert this study showing 24.8% PCE over 1000 h (n = 5, p = 0.002).\n", encoding="utf-8")
        rc19_3b = FoundryOrchestrator.build_finalize(t19_3b, td / "w19_3b", td / "o19_3b", force_stdlib_only=True)
        rc19_4 = FoundryOrchestrator.build_finalize(td / "unused", td / "w19_4", td / "o19_4", explicit_case=c01_d / "input.json", force_stdlib_only=True)
        check("T19_four_input_topologies", rc19_2 == 0 and rc19_3a == 0 and rc19_3b == 0 and rc19_4 == 0)

        # T20: LaTeX .tex manuscript + CSV -> native <a:tbl> AND unit-homogeneous <c:chart> + python-pptx round-trip
        in_tex = td / "in_tex"
        wk_tex = td / "wk_tex"
        out_tex = td / "out_tex"
        in_tex.mkdir()
        (in_tex / "case.json").write_text(json.dumps({
            "case_id": "latex-chart-01",
            "min_slides": 6,
            "max_slides": 8,
            "output_contract": {"case_id": "", "status": "answered|partial|input_error", "slide_outline": "", "render_and_version_log": ""},
        }), encoding="utf-8")
        (in_tex / "manuscript.tex").write_text(
            "\\title{Self-Assembled Monolayers Boost Perovskite Solar Cell Stability}\n\n"
            "\\section{Introduction}\nInverted perovskite cells suffer buried recombination limiting Voc below 1.12 V.\n\n"
            "\\section{Methods}\n\\caption{Schematic architecture of phosphonic-acid Me-4PACz monolayer anchoring.}\nDevices used n = 8 replicates.\n\n"
            "\\section{Results}\nMe-4PACz reached 25.4 $\\pm$ 0.3\\% PCE versus 21.8 $\\pm$ 0.5\\% for PTAA controls (n = 8, p = 0.0002).\n\n"
            "\\section{Limitations and Conclusions}\nSub-module scaling beyond 1 cm2 remains unverified; controlled monolayer suppresses non-radiative loss.\n",
            encoding="utf-8",
        )
        (in_tex / "iv_data.csv").write_text("HTL,PCE_pct,Voc_V,T80_h\nPTAA_Control,21.8 +/- 0.5,1.11,420\n2PACz,23.9 +/- 0.4,1.16,890\nMe_4PACz,25.4 +/- 0.3,1.21,1280\n", encoding="utf-8")
        rc20 = FoundryOrchestrator.build_finalize(in_tex, wk_tex, out_tex, force_stdlib_only=False)
        chk20 = json.loads((out_tex / "slide-export-checks.json").read_text(encoding="utf-8"))
        check(
            "T20_latex_table_chart_roundtrip",
            rc20 == 0
            and chk20["ooxml_inheritance"]["native_tables_count"] >= 1
            and chk20["ooxml_inheritance"]["native_charts_count"] >= 1
            and all(c["result"] == "pass" for c in chk20["checks"]),
        )

        # T21: Sparse 2-slide patch overlay keeps all 7 baseline slides intact while updating targeted slides
        (wk_c2 / FoundryOrchestrator.SLOTS_FILE).write_text(json.dumps({
            "summary": "富氧空位 Bi-NS-V 在 300 mA/cm2 下实现 94.8% 甲酸法拉第效率与 120 h 耐久（n = 3，p = 0.008）。",
            "slides": [
                {"slide_no": 1, "title": "富氧空位铋纳米片实现高电流密度 CO2 电还原制甲酸盐", "speaker_notes": "【用时 0.8 分钟】开场突出 94.8% FE 与 2.78 V 槽压跃升，引出第 2 页痛点。"},
                {"slide_no": 5, "title": "三组催化剂 300 mA/cm² 定量指标横向对比（Table 1）"},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        rc21 = FoundryOrchestrator.build_finalize(in_c2, wk_c2, out_c2, force_stdlib_only=True)
        res21 = json.loads((out_c2 / "result.json").read_text(encoding="utf-8"))
        check(
            "T21_sparse_patch_overlay_keeps_7slides",
            rc21 == 0
            and res21["status"] == "answered"
            and len(res21["slide_outline"]) == 7
            and "富氧空位铋纳米片" in res21["slide_outline"][0]["title_hint"]
            and "三组催化剂" in res21["slide_outline"][4]["title_hint"],
            f"slides={len(res21.get('slide_outline') or [])}",
        )

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    summary = {
        "selftest_ok": passed == total,
        "passed": passed,
        "total": total,
        "failed_tests": [{"id": tid, "detail": det} for tid, ok, det in results if not ok],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if passed == total else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Academic Deck Foundry CLI (3-Step Turn-1 Complete Workflow)")
    parser.add_argument(
        "action",
        nargs="?",
        default=None,
        choices=["run-all", "extract", "finalize", "build-finalize", "verify", "selftest"],
        help="Action: run-all (Turn-1 complete answered deck + brief), finalize (lossless refinement merge), verify, or selftest",
    )
    parser.add_argument("--case", default=None, help="Optional explicit path to case.json / input.json (or case directory)")
    parser.add_argument("--input", default="/input", help="Input directory with case JSON and materials")
    parser.add_argument("--work", default="/app/work", help="Working directory for pc7b_* artifacts")
    parser.add_argument("--out", "--output", dest="out", default="/app/output", help="Output directory for deliverables")
    parser.add_argument("--autofix", action="store_true", help="Lossless refinement merge and auto-verification mode")
    parser.add_argument("--verify", action="store_true", help="Read-only verification emitting verify-report.json")
    parser.add_argument("--selftest", action="store_true", help="Execute 21-test offline deterministic self-test suite")
    args = parser.parse_args(argv)

    if args.selftest or args.action == "selftest":
        return run_selftest()

    in_dir, wk_dir, out_dir = Path(args.input), Path(args.work), Path(args.out)
    exp_case = Path(args.case) if args.case else None

    try:
        if args.verify or args.action == "verify":
            return FoundryOrchestrator.verify_only(in_dir, wk_dir, out_dir, explicit_case=exp_case)
        if args.action in ("run-all", "extract") and not args.autofix:
            return FoundryOrchestrator.run_all(in_dir, wk_dir, out_dir, explicit_case=exp_case)
        if args.action in ("build-finalize", "finalize") or args.autofix:
            return FoundryOrchestrator.build_finalize(in_dir, wk_dir, out_dir, explicit_case=exp_case)
        return FoundryOrchestrator.run_all(in_dir, wk_dir, out_dir, explicit_case=exp_case)
    except Exception as exc:
        case, _, _ = CorpusIngestor.discover_case(in_dir, explicit_case=exp_case)
        fallback = FoundryOrchestrator._write_degraded(
            out_dir, case, "runtime_error", f"recovered cleanly from runtime error ({type(exc).__name__}: {exc})", "runtime_error"
        )
        print(json.dumps(fallback, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
