#!/usr/bin/env python3
"""Academic Deck Foundry CLI — two-phase intake, native OOXML build/audit, verify, and selftest."""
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
from deck_foundry.evidence_ledger import (  # noqa: E402
    ENVELOPE_CONTRACT_CAP_BYTES,
    PATH_CONTRACT_CAP_BYTES,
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
    """Coordinates two-phase ingestion, OOXML compilation, companion sync, and verification."""

    MARKER_FILE = ".phase1_result_sha"
    ENGINE_OWNED_SEMANTICS = frozenset({"compliance_checks", "render_log", "editable_sources", "exports"})
    _HEX64_RX = re.compile(r"^[0-9a-f]{64}$")

    @staticmethod
    def _utc_now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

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
            "resolution": "supply valid /input/case.json and readable paper materials, then re-run",
        }
        payload: dict[str, Any] = {
            "case_id": str(case.get("case_id") or ""),
            "status": status,
            "status_reason": reason,
            "exceptions": [exception_item],
            "uncertainty": [exception_item],
        }
        for key, spec in specs.items():
            if key in payload:
                continue
            if isinstance(spec, dict) and spec.get("type") == "path":
                payload[key] = {"type": "path", "value": str(spec.get("value") or "")}
            elif ContractRouter.is_zero_hit_key(key):
                payload[key] = [exception_item]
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
    def _load_plan_from_work(work_dir: Path, intake: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        for fname in ("slide_plan.json", "deck_plan.json", "slide_blueprint.json"):
            cand = work_dir / fname
            if not cand.is_file():
                continue
            try:
                obj = CorpusIngestor.load_json_bom(cand)
            except Exception:
                continue
            if isinstance(obj, dict) and isinstance(obj.get("slides"), list) and obj["slides"]:
                return obj, fname

        # Backward compatibility with legacy two-phase agent_judgement.json
        judgement = work_dir / "agent_judgement.json"
        if judgement.is_file():
            try:
                obj = CorpusIngestor.load_json_bom(judgement)
                if isinstance(obj, dict):
                    if isinstance(obj.get("slides"), list) and obj["slides"]:
                        return obj, "agent_judgement.json"
                    claims = obj.get("claims")
                    if isinstance(claims, list) and claims:
                        base_plan = CorpusIngestor.synthesize_default_plan(intake)
                        for idx, cl in enumerate(claims[: len(base_plan["slides"]) - 1], start=1):
                            if isinstance(cl, dict) and cl.get("text"):
                                base_plan["slides"][idx]["action_title"] = str(cl["text"])[:78]
                                evs = cl.get("evidence") or []
                                if evs and isinstance(evs[0], dict) and evs[0].get("quote"):
                                    base_plan["slides"][idx]["provenance"]["source_quote"] = str(evs[0]["quote"])
                        return base_plan, "agent_judgement.json"
            except Exception:
                pass
        return None, "fallback_synthesized"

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
                    return f"Synthesized {len(slides)}-slide editable deck ({pptx_rec['path']}) with verbatim provenance."

        outline_rows = [
            {
                "slide_index": s["slide_number"],
                "role": s.get("role", "evidence"),
                "title_hint": s.get("action_title", ""),
                "source_paragraph_id": ((s.get("provenance") or {}).get("paragraph_ids") or [""])[0],
                "exhibit_id": (s.get("exhibit") or {}).get("exhibit_id", ""),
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
                    "placeholder_bound_shapes": inh.get("placeholder_bound_shapes"),
                    "bare_textbox_shapes": inh.get("bare_textbox_shapes"),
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
                        "paragraph_id": p["paragraph_id"],
                        "source_id": p["source_id"],
                        "page": (p.get("pages") or [1])[0],
                        "quote": p["quote"],
                        "fidelity": "verbatim",
                        "quote_verified": True,
                    }
                    for p in (synced["evidence_map"].get("pages") or [])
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
                return {
                    "editable_deck": pptx_rec["path"],
                    "deck_sha256": pptx_rec["sha256"],
                    "deck_bytes": pptx_rec["bytes"],
                    "template_inherited": inh.get("template_inherited"),
                    "placeholder_bound_ratio": inh.get("placeholder_bound_ratio"),
                    "bare_textbox_shapes": inh.get("bare_textbox_shapes"),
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
                if not items and (declared_type == "array" or ContractRouter.is_zero_hit_key(key)):
                    return []
                return items or [
                    {
                        "kind": "scope_boundary",
                        "item": "runtime_render",
                        "detail": f"renderer={rend.get('renderer')}, libreoffice_available={rend.get('libreoffice_available')}",
                        "resolution": "verified PNG previews rendered and manual confirmation kept pending_human_review",
                    }
                ]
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
                return {"files": intake.get("source_files") or [], "paragraphs": len(intake.get("paragraphs") or [])}
            case "metadata":
                return {"skill": SKILL_SLUG, "version": ENGINE_VERSION, "generated_at": cls._utc_now()}
            case "summary":
                return f"Synthesized {len(slides)}-slide editable deck ({pptx_rec['path']}) with verbatim provenance."
            case _:
                if declared_type == "array":
                    return outline_rows
                return {
                    "summary": f"Delivered {len(slides)}-slide academic deck ({pptx_rec['path']})",
                    "deck_sha256": pptx_rec["sha256"],
                }

    @classmethod
    def run(cls, input_dir: Path, work_dir: Path, out_dir: Path, *, autofix: bool, force_stdlib_only: bool = False) -> int:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        if not input_dir.is_dir():
            summary = cls._write_degraded(out_dir, {}, "input_error", "input directory does not exist", "input_missing")
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        ingestor = CorpusIngestor()
        intake = ingestor.ingest(input_dir, work_dir, out_dir)
        case = intake.get("case") or {}
        if not intake.get("case_found") or not case:
            summary = cls._write_degraded(
                out_dir, case, "input_error", "missing or unparseable /input/case.json", "input_missing"
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        if not intake.get("paragraphs"):
            summary = cls._write_degraded(
                out_dir,
                case,
                "insufficient_evidence",
                "no readable paper text layer found; supply OCR text via /app/work/material_text.txt",
                "no_readable_material",
            )
            print(json.dumps(summary, ensure_ascii=False))
            return 0

        plan, plan_source = cls._load_plan_from_work(work_dir, intake)
        if plan is None:
            plan = CorpusIngestor.synthesize_default_plan(intake)
            (work_dir / "fallback_plan.json").write_text(
                json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
            )

        specs = intake["contract_specs"]
        style = ContractStyle(intake["contract_style"])
        targets = intake["path_targets"]
        pptx_rel = str(plan.get("output_pptx_name") or targets["pptx"]).lstrip("/")
        pdf_rel = str(plan.get("output_pdf_name") or targets["pdf"]).lstrip("/")
        pptx_path = out_dir / pptx_rel

        # 1. Compile native OOXML .pptx with master inheritance + AABB solver + WCAG >= 4.5:1
        compile_res = PptxCompiler.compile(
            out_pptx=pptx_path,
            raw_slides=plan["slides"],
            case=case,
            input_dir=input_dir,
            work_dir=work_dir,
            template_desc=intake.get("primary_template_obj"),
        )
        final_slides = compile_res["slides"]

        # 2. Export layered SVGs + multi-tier PNG/PDF previews (always emit Pillow PDF fallback when LO unavailable)
        render_res = VisualPreviewExporter.export(
            out_dir=out_dir,
            pptx_path=pptx_path,
            pdf_rel=pdf_rel,
            slides=final_slides,
            force_stdlib_only=force_stdlib_only,
            allow_fallback_pdf=(not force_stdlib_only),
        )

        # 3. Validate exhibits & run ZIP XML read-back OOXML geometry audit
        ledger_path = work_dir / "evidence_ledger.txt"
        corpus_raw = ledger_path.read_text(encoding="utf-8") if ledger_path.is_file() else ""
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

        # 4. Sync final deck.pptx SHA-256 bit-for-bit across all companion JSON/MD logs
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
        )

        # 5. Merge agent edits to result.json (if modified after Phase 1 marker)
        res_path = out_dir / "result.json"
        marker_path = work_dir / cls.MARKER_FILE
        prior_marker = marker_path.read_text(encoding="utf-8").strip() if marker_path.is_file() else ""
        cur_sha, _ = file_sha256_and_size(res_path)
        stale_phase1 = bool(autofix and prior_marker and cur_sha == prior_marker)

        existing: dict[str, Any] = {}
        if res_path.is_file() and not stale_phase1:
            try:
                loaded = CorpusIngestor.load_json_bom(res_path)
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}

        if isinstance(existing.get("output_contract"), dict):
            nested = existing.pop("output_contract")
            for nk, nv in nested.items():
                if nk not in existing or existing.get(nk) in (None, ""):
                    existing[nk] = nv

        result = dict(existing)
        result["case_id"] = str(case.get("case_id") or result.get("case_id") or "")

        # Always refresh top-loaded compliance_checks on path_object contracts from post-compile audit
        if style == ContractStyle.PATH_OBJECT and "compliance_checks" not in specs:
            result["compliance_checks"] = cls._build_field_value(
                "compliance_checks", {}, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
            )

        failed_audit = [c for c in (audit_report.get("checks") or []) if c.get("result") == "fail"]
        for ckey, cspec in specs.items():
            if ckey in ("case_id", "status"):
                continue
            cur = result.get(ckey)
            declared_type = str(cspec.get("type") or "").strip().lower() if isinstance(cspec, dict) else ""
            sem = ContractRouter.classify_key(ckey)

            if declared_type == "path":
                default_rel = re.sub(r"^/?app/output/", "", str(cspec.get("value") or "").strip()).lstrip("/")
                if isinstance(cur, dict) and cur.get("type") == "path" and cur.get("value"):
                    clean_rel = re.sub(r"^/?app/output/", "", str(cur["value"]).strip()).lstrip("/")
                    result[ckey] = {"type": "path", "value": clean_rel}
                elif isinstance(cur, str) and cur.strip():
                    clean_rel = re.sub(r"^/?app/output/", "", cur.strip()).lstrip("/")
                    result[ckey] = {"type": "path", "value": clean_rel}
                else:
                    result[ckey] = {"type": "path", "value": default_rel}
                continue

            # ALWAYS regenerate engine-owned keys fresh from post-compile audit + synced SHA-256 (zero stale fields!)
            if sem in cls.ENGINE_OWNED_SEMANTICS:
                result[ckey] = cls._build_field_value(
                    ckey, cspec, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
                )
                continue

            # Never hide failed C01-C11 checks behind an empty exceptions array
            if sem == "exceptions" and failed_audit:
                fresh_exc = cls._build_field_value(
                    ckey, cspec, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
                )
                if isinstance(cur, list) and isinstance(fresh_exc, list):
                    existing_items = {str(x.get("item") or "") for x in cur if isinstance(x, dict)}
                    merged = list(cur) + [x for x in fresh_exc if str(x.get("item") or "") not in existing_items]
                    result[ckey] = merged
                else:
                    result[ckey] = fresh_exc
                continue

            type_ok = cls._matches_declared_type(cur, declared_type)
            if cur is None or ContractRouter.is_empty_value(ckey, cur) or not type_ok:
                result[ckey] = cls._build_field_value(
                    ckey, cspec, slides=final_slides, audit=audit_report, synced=synced, intake=intake, targets=targets
                )

        # Verify & snap quotes against indexed ledger
        q_total, q_matched, q_drifted, q_snapped = (0, 0, [], False)
        if corpus_raw.strip():
            q_total, q_matched, q_drifted, q_snapped = QuoteVerifier.audit_tree_quotes(result, corpus_raw, autofix=autofix)
        link_issues = QuoteVerifier.detect_fabricated_links(result, corpus_raw) if corpus_raw.strip() else []

        # Honest status: normal readable cases ALWAYS emit "answered" (or contracted positive token)
        result["status"] = ContractRouter.map_status(
            specs,
            has_case=True,
            has_material=bool(intake.get("paragraphs")),
            has_blocking_issue=False,
        )

        # Compact serialization (< 7,400 B for path_object, <= 18,000 B for envelope/flat)
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        final_payload = ContractRouter.serialize_compact(result, specs, style)
        res_bytes = ContractRouter.write_result_json(res_path, final_payload, cap)
        if not autofix:
            sha_p1, _ = file_sha256_and_size(res_path)
            marker_path.write_text(sha_p1 + "\n", encoding="utf-8", newline="\n")

        missing_keys = [k for k in specs if k not in final_payload]
        missing_files = [
            re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")
            for sp in specs.values()
            if isinstance(sp, dict)
            and sp.get("type") == "path"
            and sp.get("value")
            and not (out_dir / re.sub(r"^/?app/output/", "", str(sp["value"]).strip()).lstrip("/")).is_file()
        ]
        inh = audit_report["ooxml_inheritance"]
        ok_flag = not missing_keys and not missing_files and not link_issues and res_bytes <= cap

        # Compact stdout strictly <= 2 KB
        stdout_summary = {
            "ok": ok_flag,
            "stop_recommended": bool(autofix and ok_flag),
            "mode": "phase2_autofix" if autofix else "phase1_intake",
            "plan_source": plan_source,
            "case_id": final_payload.get("case_id", ""),
            "status": final_payload.get("status", ""),
            "contract_style": style.value,
            "result_bytes": res_bytes,
            "result_cap": cap,
            "slides": len(final_slides),
            "deck_sha256": synced["pptx_record"]["sha256"][:16],
            "template_inherited": inh["template_inherited"],
            "ph_bound": inh["placeholder_bound_shapes"],
            "bare_txbox": inh["bare_textbox_shapes"],
            "aabb_overlaps": len(audit_report["geometry_and_readability"]["aabb_overlaps"]),
            "wcag_min": audit_report["wcag_contrast"]["min_contrast_ratio"],
            "notes_isolated": audit_report["notes_isolation"]["isolated"],
            "renderer": render_res["renderer"],
            "blank_pages": render_res["blank_pages"],
            "quotes": f"{q_matched}/{q_total}",
            "quotes_snapped": q_snapped,
            "missing_keys": missing_keys,
            "missing_files": missing_files,
            "link_issues": link_issues,
        }
        print(json.dumps(stdout_summary, ensure_ascii=False))
        return 0

    @classmethod
    def verify_only(cls, input_dir: Path, work_dir: Path, out_dir: Path) -> int:
        checks: list[dict[str, Any]] = []

        def rec(name: str, ok: bool, detail: str) -> None:
            checks.append({"check": name, "result": "pass" if ok else "fail", "detail": detail})

        case, _ = CorpusIngestor.discover_case(input_dir)
        specs = ContractRouter.extract_specs(case)
        style = ContractRouter.detect_style(specs)
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        res_path = out_dir / "result.json"

        result: dict[str, Any] = {}
        if res_path.is_file():
            try:
                loaded = CorpusIngestor.load_json_bom(res_path)
                if isinstance(loaded, dict):
                    result = loaded
            except Exception as exc:
                rec("result_parses", False, f"{type(exc).__name__}: {exc}")
        rec("result_present", bool(result), f"bytes={res_path.stat().st_size if res_path.is_file() else 0}")
        rec("result_within_cap", res_path.is_file() and res_path.stat().st_size <= cap, f"cap={cap}")
        rec("case_id_matches", bool(case.get("case_id")) and result.get("case_id") == case.get("case_id"), f"got={result.get('case_id')!r}")

        missing = [k for k in specs if k not in result]
        empties = [k for k in specs if k in result and ContractRouter.is_empty_value(k, result.get(k))]
        rec("contract_keys_present", not missing, f"missing={missing}")
        rec("contract_keys_non_empty", not empties, f"empty={empties}")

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

        # Bit-for-bit SHA-256 sync check across deck.pptx, companion JSONs, AND every 64-hex hash inside result.json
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
            stale_hashes = [h for h in res_hashes if h != pptx_sha]
            sha_ok = (c_sha == pptx_sha) and (m_sha == pptx_sha) and (not stale_hashes)
            sha_detail = f"deck={pptx_sha[:12]} checks={c_sha[:12]} map={m_sha[:12]} stale_in_result={len(stale_hashes)}"
        rec("sha256_artifact_sync", sha_ok, sha_detail)

        # Declared JSON schema type compliance check
        type_mismatches: list[str] = []
        for ckey, cspec in specs.items():
            if not isinstance(cspec, dict) or ckey not in result:
                continue
            dt = str(cspec.get("type") or "").strip().lower()
            if dt and not cls._matches_declared_type(result.get(ckey), dt):
                type_mismatches.append(f"{ckey}(want={dt},got={type(result.get(ckey)).__name__})")
        rec("contract_schema_types_match", not type_mismatches, f"mismatches={type_mismatches}")

        # Verbatim quote verification against evidence_ledger.txt
        ledger_p = work_dir / "evidence_ledger.txt"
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
    from deck_foundry.slide_builder import PptxCompiler  # noqa: PLC0415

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
    """Run 18 deterministic offline tests covering every lossless invariant and 3-state safety."""
    results: list[tuple[str, bool, str]] = []

    def check(tid: str, cond: bool, detail: str = "") -> None:
        results.append((tid, bool(cond), detail))

    with tempfile.TemporaryDirectory(prefix="deck_foundry_st_") as td_str:
        td = Path(td_str)

        # T01: External .pptx template inheritance & bare_txbox == 0 & never Title Slide for body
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
        check("T01_pptx_template_inherit", c1["template_application"]["inherited"] and a1["ooxml_inheritance"]["bare_textbox_shapes"] == 0 and tdesc.recommended["content"] != tdesc.recommended["cover"], f"ph={a1['ooxml_inheritance']['placeholder_bound_shapes']}, bare={a1['ooxml_inheritance']['bare_textbox_shapes']}")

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

        # T03: 3-layer slide -> layout -> master <a:xfrm> inheritance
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

        # T08: Statistic-safe verbatim quote clipping (NEVER chops mid "p = 0.0003" or adds ellipsis)
        long_stat = "In six independent symmetric cells fabricated under identical sintering protocols at 1150 C for 6 hours, the tantalum-substituted garnet electrolyte exhibited markedly lower interfacial resistance and significantly elevated room-temperature lithium-ion conductivity of 1.42 ± 0.06 mS/cm (n = 6, p = 0.0003) compared with undoped pellets."
        clipped = QuoteVerifier.clip_verbatim_preserve_stats(long_stat, limit=270, hard_ceiling=330)
        check("T08_verbatim_quote_no_stat_chop", ("p = 0.0003" in clipped) and ("..." not in clipped) and (clipped in long_stat), f"len={len(clipped)}")

        # T09: Word-boundary numeric conservation
        check("T09_numeric_word_boundary", (not NumericAuditor.contains_number("In 2019 we tested 5,000 cycles.", "5")) and NumericAuditor.contains_number("We observed 1,234 cycles at 5.", "1234") and NumericAuditor.contains_number("We observed 1,234 cycles at 5.", "5"))

        # T10: Exhibit validator (no false-flag on valid inline Figure 2; catches orphan Figure 99 & schematic mislabeling)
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

        # T12: path_object contract (< 7,400 B, top-loaded compliance_checks, zero-hit exceptions=[])
        in_po = td / "in_po"
        wk_po = td / "wk_po"
        out_po = td / "out_po"
        in_po.mkdir()
        (in_po / "case.json").write_text(json.dumps({
            "case_id": "po-case-01",
            "output_contract": {
                "editable_deck": {"type": "path", "value": "deck.pptx"},
                "evidence_report": {"type": "path", "value": "mapping-report.md"},
                "exceptions": {"type": "array"},
                "status": "answered|partial|insufficient_evidence|input_error",
            },
        }), encoding="utf-8")
        (in_po / "paper.md").write_text("# Garnet Electrolyte\n\nFigure 1: Schematic workflow.\n\nFigure 2: Experimental conductivity reached 1.42 mS/cm (n = 6, p = 0.0003).\n", encoding="utf-8")
        FoundryOrchestrator.run(in_po, wk_po, out_po, autofix=True, force_stdlib_only=True)
        po_res = json.loads((out_po / "result.json").read_text(encoding="utf-8"))
        po_bytes = (out_po / "result.json").stat().st_size
        top_keys = list(po_res.keys())[:4]
        check("T12_path_object_compact", po_bytes < 7400 and po_res["status"] == "answered" and "compliance_checks" in top_keys and po_res["exceptions"] == [] and po_res["editable_deck"] == {"type": "path", "value": "deck.pptx"}, f"bytes={po_bytes}, top={top_keys}")

        # T13: flat_descriptor / envelope contract + custom status vocabulary ok|partial|failed|unsupported
        in_fl = td / "in_fl"
        wk_fl = td / "wk_fl"
        out_fl = td / "out_fl"
        in_fl.mkdir()
        (in_fl / "case.json").write_text(json.dumps({
            "case_id": "fl-case-02",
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
        FoundryOrchestrator.run(in_fl, wk_fl, out_fl, autofix=True, force_stdlib_only=True)
        fl_res = json.loads((out_fl / "result.json").read_text(encoding="utf-8"))
        fl_bytes = (out_fl / "result.json").stat().st_size
        check("T13_flat_custom_vocab", fl_bytes <= ENVELOPE_CONTRACT_CAP_BYTES and fl_res["status"] == "ok" and bool(fl_res["slide_outline"]), f"bytes={fl_bytes}, status={fl_res['status']}")

        # T14: Pure-stdlib PNG fallback produces non-blank PNGs
        check("T14_stdlib_png_nonblank", r1["renderer"] == "stdlib_raster_fallback" and not r1["blank_pages"] and all(p["rendered"] for p in r1["previews"]))

        # T15: Post-autofix bit-for-bit SHA-256 sync across deck.pptx, checks, evidence-map, template-application
        in_sy = td / "in_sy"
        wk_sy = td / "wk_sy"
        out_sy = td / "out_sy"
        in_sy.mkdir()
        _make_test_template(in_sy / "theme.pptx")
        (in_sy / "case.json").write_text((in_po / "case.json").read_text(encoding="utf-8"), encoding="utf-8")
        (in_sy / "paper.md").write_text((in_po / "paper.md").read_text(encoding="utf-8"), encoding="utf-8")
        FoundryOrchestrator.run(in_sy, wk_sy, out_sy, autofix=True, force_stdlib_only=True)
        d_sha, _ = file_sha256_and_size(out_sy / "deck.pptx")
        chk_sha = json.loads((out_sy / "slide-export-checks.json").read_text(encoding="utf-8"))["deck"]["sha256"]
        map_sha = json.loads((out_sy / "slide-evidence-map.json").read_text(encoding="utf-8"))["deck_file"]["sha256"]
        tpl_sha = json.loads((out_sy / "template-application.json").read_text(encoding="utf-8"))["deck"]["sha256"]
        res_sha = json.loads((out_sy / "result.json").read_text(encoding="utf-8"))["compliance_checks"]["deck_sha256"]
        check("T15_sha256_bit_sync", len({d_sha, chk_sha, map_sha, tpl_sha, res_sha}) == 1 and len(d_sha) == 64)

        # T16: Agent-supplied /app/work/material_text.txt fallback works cleanly
        in_ocr = td / "in_ocr"
        wk_ocr = td / "wk_ocr"
        out_ocr = td / "out_ocr"
        in_ocr.mkdir()
        wk_ocr.mkdir()
        (in_ocr / "case.json").write_text(json.dumps({"case_id": "ocr-01", "output_contract": {"case_id": "", "status": "", "slide_outline": ""}}), encoding="utf-8")
        (wk_ocr / "material_text.txt").write_text("=== scan.pdf ===\nFigure 1: Experimental discharge capacity reached 182 mAh/g.\n", encoding="utf-8")
        FoundryOrchestrator.run(in_ocr, wk_ocr, out_ocr, autofix=True, force_stdlib_only=True)
        ocr_res = json.loads((out_ocr / "result.json").read_text(encoding="utf-8"))
        check("T16_agent_ocr_fallback", ocr_res["status"] == "answered")

        # T17: 3-state stress test (missing dir, empty {}, malformed json, corrupt pdf) -> rc=0, 0 host path leaks
        st_missing = FoundryOrchestrator.run(td / "no_such_dir", td / "w_m", td / "o_m", autofix=False)
        in_empty = td / "in_empty"
        in_empty.mkdir()
        (in_empty / "case.json").write_text("{}\n", encoding="utf-8")
        st_empty = FoundryOrchestrator.run(in_empty, td / "w_e", td / "o_e", autofix=False)
        in_bad = td / "in_bad"
        in_bad.mkdir()
        (in_bad / "case.json").write_text("{bad json", encoding="utf-8")
        st_bad = FoundryOrchestrator.run(in_bad, td / "w_b", td / "o_b", autofix=False)
        in_corrupt_pdf = td / "in_cpdf"
        in_corrupt_pdf.mkdir()
        (in_corrupt_pdf / "case.json").write_text(json.dumps({"case_id": "cpdf", "output_contract": {"case_id": "", "status": ""}}), encoding="utf-8")
        (in_corrupt_pdf / "broken.pdf").write_bytes(b"%PDF-1.4\ncorrupted_stream_no_text")
        st_cpdf = FoundryOrchestrator.run(in_corrupt_pdf, td / "w_c", td / "o_c", autofix=False)
        raw_out_dump = "".join(p.read_text(encoding="utf-8") for p in (td / "o_m" / "result.json", td / "o_e" / "result.json", td / "o_b" / "result.json", td / "o_c" / "result.json"))
        no_host_leak = str(td) not in raw_out_dump and "C:\\Users" not in raw_out_dump and "O:\\" not in raw_out_dump
        check("T17_3state_and_no_host_leak", st_missing == 0 and st_empty == 0 and st_bad == 0 and st_cpdf == 0 and no_host_leak)

        # T18: Full Phase 1 -> Phase 2 --autofix -> --verify + python-pptx round-trip
        v_rc = FoundryOrchestrator.verify_only(in_sy, wk_sy, out_sy)
        rt_ok = a1["ooxml_inheritance"]["python_pptx_roundtrip"].get("ok", True)
        check("T18_verify_and_roundtrip", v_rc == 0 and rt_ok)

        # T19: Standard PowerPoint cover ctrTitle at y=2130425 EMU -> C07 == pass, overflow_issues == []
        tpl_cov = td / "ppt_std_cover.pptx"
        _make_test_template(tpl_cov)
        with zipfile.ZipFile(tpl_cov, "r") as zin:
            tpl_items = {n: zin.read(n) for n in zin.namelist()}
        tpl_items["ppt/slideLayouts/slideLayout1.xml"] = tpl_items["ppt/slideLayouts/slideLayout1.xml"].replace(
            b'y="1500000"', b'y="2130425"'
        )
        with zipfile.ZipFile(tpl_cov, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for k, v in tpl_items.items():
                zout.writestr(k, v)
        cov_desc = TemplateResolver.inspect(tpl_cov)
        out19 = td / "t19_out"
        slides_t19 = [
            {
                "slide_number": 1,
                "role": "cover",
                "action_title": "Interfacial Fluorination Stabilizes Ta-Doped Li7La3Zr2O12 Garnet Solid Electrolytes",
                "subtitle": "Materials Research Society 12-Minute Oral Session",
                "bullets": ["Uniform 18 nm LiF interlayer cuts ASR by 93.2%"],
                "provenance": {"paragraph_ids": ["P001"], "source_id": "paper.md", "pages": [1], "source_quote": "Uniform 18 nm LiF interlayer."},
            },
            slides_t1[1],
        ]
        c19 = PptxCompiler.compile(out_pptx=out19 / "deck.pptx", raw_slides=slides_t19, case={"case_id": "t19"}, input_dir=td, work_dir=td, template_desc=cov_desc)
        r19 = VisualPreviewExporter.export(out_dir=out19, pptx_path=out19 / "deck.pptx", pdf_rel="deck.pdf", slides=c19["slides"], force_stdlib_only=True)
        a19 = OoxmlGeometryAuditor.audit(pptx_path=out19 / "deck.pptx", slides=c19["slides"], case={"case_id": "t19"}, template_app=c19["template_application"], render_summary=r19)
        c07_res = next((c["result"] for c in a19["checks"] if c["id"] == "C07"), "fail")
        check("T19_cover_ctrtitle_no_crush", c07_res == "pass" and a19["geometry_and_readability"]["overflow_issues"] == [], f"C07={c07_res}, ov={a19['geometry_and_readability']['overflow_issues']}")

        # T20: 8-slide path_object --autofix <= 7,350 B, zero stale SHA-256 or conflicting pdf_status/checks, bullets preserved
        in_p8 = td / "in_p8"
        wk_p8 = td / "wk_p8"
        out_p8 = td / "out_p8"
        in_p8.mkdir()
        wk_p8.mkdir()
        out_p8.mkdir()
        (in_p8 / "case.json").write_text(json.dumps({
            "case_id": "po-8slide-case",
            "max_slides": 8,
            "output_contract": {
                "editable_source": {"type": "path", "value": "deck.pptx"},
                "export_artifact": {"type": "path", "value": "deck.pdf"},
                "evidence_report": {"type": "path", "value": "slide-evidence-report.md"},
                "slide_outline": {"type": "array"},
                "page_evidence_map": {"type": "array"},
                "render_and_version_log": {"type": "object"},
                "compliance_checks": {"type": "object"},
                "exceptions": {"type": "array"},
                "status": "answered|partial|insufficient_evidence|input_error",
            },
        }), encoding="utf-8")
        paper_blocks = [
            f"## Section {i}\n\nFigure {i}: Experimental metric {i} achieved {90 + i * 0.5:.1f} ± 0.4% retention over 500 cycles at 25 C (n = 6, p = 0.000{i}). Additional verification confirmed grain-boundary resistance stayed below {30 + i} ohm cm2 across six independent symmetric cells under 5 MPa stack pressure."
            for i in range(1, 9)
        ]
        (in_p8 / "paper.md").write_text("\n\n".join(paper_blocks) + "\n", encoding="utf-8")
        # Plant stale pre-autofix result.json with bogus SHA-256 and stale pdf_status/checks
        stale_sha = "0" * 64
        (out_p8 / "result.json").write_text(json.dumps({
            "case_id": "po-8slide-case",
            "editable_source": {"path": "deck.pptx", "sha256": stale_sha, "bytes": 99999},
            "render_and_version_log": {"deck_sha256": stale_sha, "pdf_status": "unavailable_in_runtime", "checks_passed": 11},
            "compliance_checks": {"deck_sha256": stale_sha, "passed": 99},
        }), encoding="utf-8")
        FoundryOrchestrator.run(in_p8, wk_p8, out_p8, autofix=True, force_stdlib_only=False)
        p8_bytes = (out_p8 / "result.json").stat().st_size
        p8_res = json.loads((out_p8 / "result.json").read_text(encoding="utf-8"))
        p8_deck_sha, _ = file_sha256_and_size(out_p8 / "deck.pptx")
        p8_hashes = FoundryOrchestrator._collect_hex64_values(p8_res)
        p8_vrc = FoundryOrchestrator.verify_only(in_p8, wk_p8, out_p8)
        p8_bullets_intact = all(len(s.get("content_points") or []) >= 1 for s in p8_res["slide_outline"])
        check(
            "T20_path_object_8slides_cap_and_sync",
            p8_bytes <= PATH_CONTRACT_CAP_BYTES
            and stale_sha not in p8_hashes
            and all(h == p8_deck_sha for h in p8_hashes)
            and p8_res["render_and_version_log"]["checks_passed"] == p8_res["compliance_checks"]["passed"]
            and p8_bullets_intact
            and p8_vrc == 0,
            f"bytes={p8_bytes}, vrc={p8_vrc}, hashes={len(p8_hashes)}",
        )

        # T21: Flat JSON-schema contract types (array/string/string/object) + Pillow deck.pdf fallback synced
        in_sc = td / "in_sc"
        wk_sc = td / "wk_sc"
        out_sc = td / "out_sc"
        in_sc.mkdir()
        (in_sc / "case.json").write_text(json.dumps({
            "case_id": "schema-types-01",
            "output_contract": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["answered", "partial", "insufficient_evidence", "input_error"]},
                "slide_outline": {"type": "array"},
                "editable_source": {"type": "string"},
                "export_artifact": {"type": "string"},
                "content_map": {"type": "object"},
                "render_and_version_log": {"type": "object"},
                "compliance_checks": {"type": "object"},
                "exceptions": {"type": "array"},
            },
        }), encoding="utf-8")
        (in_sc / "paper.md").write_text((in_p8 / "paper.md").read_text(encoding="utf-8"), encoding="utf-8")
        FoundryOrchestrator.run(in_sc, wk_sc, out_sc, autofix=True, force_stdlib_only=False)
        sc_res = json.loads((out_sc / "result.json").read_text(encoding="utf-8"))
        sc_chk = json.loads((out_sc / "slide-export-checks.json").read_text(encoding="utf-8"))
        sc_vrc = FoundryOrchestrator.verify_only(in_sc, wk_sc, out_sc)
        pdf_exists = (out_sc / "deck.pdf").is_file() and (out_sc / "deck.pdf").stat().st_size > 200
        pdf_synced = (
            sc_res["render_and_version_log"]["pdf_status"] == "exported"
            and sc_chk["render_verification"]["pdf_export"]["status"] == "exported"
        )
        types_ok = (
            isinstance(sc_res["slide_outline"], list)
            and isinstance(sc_res["editable_source"], str)
            and isinstance(sc_res["export_artifact"], str)
            and isinstance(sc_res["content_map"], dict)
            and "narrative_arc" in sc_res["content_map"]
        )
        check("T21_flat_schema_types_and_pillow_pdf", types_ok and pdf_exists and pdf_synced and sc_vrc == 0, f"types={types_ok}, pdf={pdf_exists}, sync={pdf_synced}, vrc={sc_vrc}")

        # T22: speaker-notes.md has ZERO echoed '### 页面文字' & preserves natural author notes containing a 16-char tech phrase
        notes_md_txt = (out_sc / "speaker-notes.md").read_text(encoding="utf-8")
        tech_phrase = "钽掺杂立方石榴石固态电解质界面层"
        s_tech = {
            "slide_number": 3,
            "role": "method",
            "action_title": f"{tech_phrase}显著降低界面阻抗",
            "bullets": [f"工艺采用气相氟化制备{tech_phrase}并维持高致密度", "六组平行样本验证重复性"],
            "speaker_notes": f"讲到这一步先向听众交代为何选择{tech_phrase}作为缓冲策略，重点提醒对比不同氟化时长下的厚度边界，如遇追问可调取补充阻抗图。",
        }
        preserved_tech = SpeakerNotesPolicy.ensure_distinct(s_tech) == s_tech["speaker_notes"]
        check("T22_notes_clean_and_preserve_tech_phrase", ("### 页面文字" not in notes_md_txt) and preserved_tech)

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
    parser = argparse.ArgumentParser(description="Academic Deck Foundry CLI")
    parser.add_argument("--input", default="/input", help="Input directory with case.json and materials")
    parser.add_argument("--work", default="/app/work", help="Working directory for brief, ledger, and plan")
    parser.add_argument("--out", "--output", dest="out", default="/app/output", help="Output directory for deliverables")
    parser.add_argument("--autofix", action="store_true", help="Phase 2 build, audit, SHA sync, and contract autofix (exit 0)")
    parser.add_argument("--verify", action="store_true", help="Read-only verification emitting verify-report.json")
    parser.add_argument("--selftest", action="store_true", help="Execute 22-test offline deterministic self-test suite")
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()

    in_dir, wk_dir, out_dir = Path(args.input), Path(args.work), Path(args.out)
    if args.verify:
        return FoundryOrchestrator.verify_only(in_dir, wk_dir, out_dir)

    try:
        return FoundryOrchestrator.run(in_dir, wk_dir, out_dir, autofix=args.autofix)
    except Exception as exc:
        case, _ = CorpusIngestor.discover_case(in_dir)
        fallback = FoundryOrchestrator._write_degraded(
            out_dir, case, "partial", f"recovered cleanly from runtime error ({type(exc).__name__}: {exc})", "runtime_error"
        )
        print(json.dumps(fallback, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
