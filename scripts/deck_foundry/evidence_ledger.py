"""Quote verification, numeric conservation, exhibit auditing, and dynamic contract routing."""
from __future__ import annotations

import copy
import difflib
import json
import re
from pathlib import Path
from typing import Any

from .models import ContractStyle, EvidenceClass

PATH_CONTRACT_CAP_BYTES = 14500
ENVELOPE_CONTRACT_CAP_BYTES = 18000

ANCHOR_ROOT_KEYS: tuple[str, ...] = (
    "case_id",
    "status",
    "compliance_checks",
    "deck_title",
    "audience",
    "duration_minutes",
    "language",
    "slide_count",
    "status_reason",
    "summary",
    "evidence",
    "uncertainty",
    "uncertainties",
    "change_log",
    "source",
    "sources",
    "metadata",
    "quality",
    "coverage",
)

STATUS_VOCAB_GROUPS: dict[str, tuple[str, ...]] = {
    "answered": ("answered", "success", "ok", "complete", "completed", "done", "passed", "full"),
    "partial": ("partial", "partially_answered", "incomplete", "degraded", "partly"),
    "insufficient_evidence": (
        "insufficient_evidence",
        "insufficient_input",
        "unsupported",
        "no_evidence",
        "not_enough_evidence",
        "unanswerable",
        "missing_input",
    ),
    "input_error": ("input_error", "error", "failed", "failure", "invalid_input", "bad_input"),
}

BLOCKING_KINDS: frozenset[str] = frozenset({
    "input_missing",
    "internal_conflict",
    "runtime_error",
    "no_readable_material",
    "material_not_machine_readable",
    "contract_key_not_produced",
    "self_check",
    "judgement_quote_not_found",
    "judgement_evidence_missing",
    "judgement_unreadable",
    "judgement_malformed",
    "judgement_field_empty",
    "agent_assertion_without_anchor",
    "extraction_failed",
    "artifact_generation_unavailable",
})

SELF_NEGATING_KINDS: frozenset[str] = frozenset({"judgement_pending", "in_progress"})

QUOTE_FIELD_SET: frozenset[str] = frozenset({
    "quote",
    "verbatim_quote",
    "source_quote",
    "evidence_quote",
    "exact_quote",
    "paper_quote",
})

ZERO_HIT_FRAGMENTS: tuple[str, ...] = (
    "exception",
    "uncertain",
    "issue",
    "warning",
    "error",
    "conflict",
    "orphan",
    "anomal",
    "missing",
    "unmatched",
    "unresolved",
    "defect",
    "overflow",
    "violation",
    "problem",
    "gap",
    "flag",
    "risk",
)

SHRINKABLE_PROSE_KEYS: frozenset[str] = frozenset({
    "rationale",
    "explanation",
    "detail",
    "details",
    "description",
    "comment",
    "notes",
    "speaker_notes",
    "summary",
    "transition",
    "adaptation_note",
    "caption_summary",
    "narrative",
    "note",
    "fallback_note",
    "inheritance_note",
    "status_reason",
})

# Specific-first ordered semantic routing rules matching full anchor parity
ORDERED_SEMANTIC_RULES: tuple[tuple[str, str], ...] = (
    ("provenance_and_changes", "change_log"),
    ("editable_source", "editable_sources"),
    ("editable_deck", "editable_sources"),
    ("render_and_version_log", "render_log"),
    ("version_log", "render_log"),
    ("page_evidence_map", "evidence_map"),
    ("slide_evidence_map", "evidence_map"),
    ("content_map", "evidence_map"),
    ("compliance_check", "compliance_checks"),
    ("export_check", "compliance_checks"),
    ("audit", "compliance_checks"),
    ("speaker_note", "speaker_notes"),
    ("exception", "exceptions"),
    ("answer_status", "status"),
    ("unanswered_parts", "unanswered"),
    ("case_identifiers", "case_id"),
    ("status_reason", "status_reason"),
    ("slide_outline", "slide_outline"),
    ("deck_outline", "slide_outline"),
    ("slide_plan", "slide_outline"),
    ("export_artifact", "exports"),
    ("statement", "claims"),
    ("numeric_fact", "numeric_facts"),
    ("key_finding", "key_findings"),
    ("direct_answer", "direct_answer"),
    ("not_reported", "not_reported"),
    ("source_map", "evidence"),
    ("sources", "evidence"),
    ("metadata", "metadata"),
    ("context", "generic"),
    ("catalog", "generic"),
    ("thread", "generic"),
    ("spreadsheet", "tables"),
    ("dataset", "generic"),
    ("paragraph", "paragraphs"),
    ("table", "tables"),
    ("data", "generic"),
    ("status", "status"),
    ("state", "status"),
    ("case_id", "case_id"),
    ("evidence_map", "evidence_map"),
    ("evidence", "evidence"),
    ("pptx", "editable_sources"),
    ("deck", "editable_sources"),
    ("pdf", "exports"),
    ("export", "exports"),
    ("source", "source"),
    ("citation", "references"),
    ("reference", "references"),
    ("bibliograph", "references"),
    ("anchor", "evidence"),
    ("provenance", "evidence"),
    ("locator", "evidence"),
    ("claim", "claims"),
    ("assertion", "claims"),
    ("conclusion", "claims"),
    ("finding", "claims"),
    ("uncertain", "exceptions"),
    ("unanswered", "unanswered"),
    ("limit", "exceptions"),
    ("open_question", "exceptions"),
    ("human_review", "exceptions"),
    ("conflict", "exceptions"),
    ("issue", "exceptions"),
    ("warning", "exceptions"),
    ("answer", "answers"),
    ("qa", "answers"),
    ("question", "questions"),
    ("deliverable", "slide_outline"),
    ("manuscript", "slide_outline"),
    ("draft", "slide_outline"),
    ("outline", "slide_outline"),
    ("report", "report_path"),
    ("slide", "slide_outline"),
    ("ppt", "editable_sources"),
    ("note", "speaker_notes"),
    ("preserved", "preserved"),
    ("retained", "preserved"),
    ("coverage", "coverage"),
    ("scope", "coverage"),
    ("quality", "quality"),
    ("metric", "quality"),
    ("score", "quality"),
    ("change", "change_log"),
    ("modification", "change_log"),
    ("history", "change_log"),
    ("log", "change_log"),
    ("summary", "summary"),
    ("abstract", "summary"),
    ("overview", "summary"),
    ("glossary", "glossary"),
    ("term", "glossary"),
    ("figure", "figures"),
    ("image", "figures"),
    ("caption", "figures"),
    ("graph", "graph"),
)


class QuoteVerifier:
    """Handles statistic-preserving verbatim clipping and corpus alignment."""

    _STAT_TAIL_RX = re.compile(
        r"^(?:[\d.,/%±×xX\-+]+|\s+(?:±|p\s*[<=>]\s*0?\.\d+|n\s*=\s*\d+|"
        r"mS/cm|S/cm|mAh/g|mA/cm2|mAh/cm2|ohm\s*cm2|mV|eV|nm|µm|um|mm|cm2|MPa|GPa|°C|K|Hz|kHz|MHz|h|hr|min|s|%|\d+(?:\.\d+)?))+"
        r"(?:\s*\([^)]{2,48}(?:p\s*[<=>]|n\s*=|±|%|CI|SD|SE)[^)]*\))?",
        re.IGNORECASE,
    )
    _SENT_END_RX = re.compile(r"(?:(?<!\d)\.(?!\d)(?=\s|$)|[!?。！？；;])")
    _DOI_RX = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
    _URL_RX = re.compile(r"https?://[^\s)\"'<>]+")
    _NEG_RX = re.compile(
        r"(?:no\s+|not\s+|never\s+|without\s+|absent|unavailable|未|没有|不含|并未|缺失|无法|并非)[^.\n。；;]{0,44}$",
        re.IGNORECASE,
    )

    @staticmethod
    def normalize(text: str) -> str:
        trans = str.maketrans({
            "\u201c": '"',
            "\u201d": '"',
            "\u2018": "'",
            "\u2019": "'",
            "（": "(",
            "）": ")",
            "：": ":",
            "，": ",",
            "；": ";",
            "\u3000": " ",
        })
        collapsed = re.sub(r"\s+", " ", str(text or "").translate(trans)).strip().lower()
        return re.sub(r"\s*([(),;:])\s*", r"\1", collapsed)

    @classmethod
    def clip_verbatim_preserve_stats(cls, raw_text: str, limit: int = 280, hard_ceiling: int = 340) -> str:
        """Return a contiguous verbatim prefix that NEVER chops mid-number or mid-p-value and NEVER appends ellipsis."""
        cleaned = re.sub(r"\s+", " ", str(raw_text or "")).strip()
        if len(cleaned) <= limit:
            return cleaned

        # Prefer complete sentence boundary near limit without losing trailing statistics
        sent_matches = [m.end() for m in cls._SENT_END_RX.finditer(cleaned) if int(limit * 0.48) <= m.end() <= hard_ceiling]
        if sent_matches:
            best_end = min(sent_matches, key=lambda pos: abs(pos - limit))
            return cleaned[:best_end].strip()

        cut = limit
        # If cut landed inside an unclosed parenthetical statistical clause like "(n = 6, p = 0.0003)", close it cleanly
        open_idx = cleaned[:cut].rfind("(")
        close_idx = cleaned[:cut].rfind(")")
        if open_idx > close_idx:
            next_close = cleaned.find(")", cut, min(len(cleaned), hard_ceiling))
            if next_close != -1:
                return cleaned[: next_close + 1].strip()

        tail = cleaned[cut : min(len(cleaned), hard_ceiling)]
        # Extend past any broken word or statistical token (e.g., "p = 0.0003", "± 0.8%", "n = 6", or trailing " (n = 6, p = 0.0003)")
        stat_m = cls._STAT_TAIL_RX.match(tail)
        if stat_m:
            cut += stat_m.end()
            while cut < min(len(cleaned), hard_ceiling) and cleaned[cut] in " )]}.,;%":
                cut += 1
                if cleaned[cut - 1] in ")].;":
                    break
        else:
            # If cut landed in the middle of an ASCII word/number, extend to the end of that token if within ceiling
            if cut < len(cleaned) and re.match(r"[A-Za-z0-9./%°±\-]", cleaned[cut]) and re.match(r"[A-Za-z0-9./%°±\-]", cleaned[cut - 1]):
                word_end = cut
                while word_end < min(len(cleaned), hard_ceiling) and not cleaned[word_end].isspace():
                    word_end += 1
                if word_end <= hard_ceiling:
                    cut = word_end
                else:
                    prefix = cleaned[:cut]
                    sp = prefix.rfind(" ")
                    if sp > int(limit * 0.50):
                        cut = sp
            else:
                prefix = cleaned[:cut]
                sp = prefix.rfind(" ")
                if sp > int(limit * 0.55) and not re.search(r"[\u4e00-\u9fff]$", prefix):
                    cut = sp

        # If a parenthetical statistical clause immediately follows cut (e.g. " (n = 6, p = 0.0003)"), absorb it intact
        rem = cleaned[cut : min(len(cleaned), hard_ceiling)]
        paren_stat = re.match(r"^\s*\([^)]{2,48}(?:p\s*[<=>]|n\s*=|±|%|CI|SD|SE)[^)]*\)", rem, re.IGNORECASE)
        if paren_stat:
            cut += paren_stat.end()

        out = cleaned[:cut].strip()
        # Close or trim any dangling unclosed parenthesis so we NEVER end with "...(bare" or "...(1.1"
        if out.count("(") > out.count(")"):
            last_open = out.rfind("(")
            next_close = cleaned.find(")", cut, min(len(cleaned), hard_ceiling + 28))
            if next_close != -1:
                out = cleaned[: next_close + 1].strip()
            elif last_open > int(limit * 0.45):
                out = out[:last_open].strip()
        if out.count("（") > out.count("）"):
            last_open_zh = out.rfind("（")
            next_close_zh = cleaned.find("）", cut, min(len(cleaned), hard_ceiling + 28))
            if next_close_zh != -1:
                out = cleaned[: next_close_zh + 1].strip()
            elif last_open_zh > int(limit * 0.45):
                out = out[:last_open_zh].strip()
        # Strip dangling trailing connectors/arrows without losing preceding numbers (never mid-word)
        out = re.sub(r"(?:\s+(?:to|from|at|of|and|or|with|in|for|by|vs\.?|versus|across|under|over)|[→\-–—:：,;，；、]+)\s*$", "", out, flags=re.I).strip()
        return out or cleaned[:cut].strip()

    @classmethod
    def snap_to_corpus(cls, quote: str, corpus_raw: str, corpus_norm: str, threshold: float = 0.88) -> tuple[bool, str | None, float]:
        nq = cls.normalize(quote)
        if len(nq) < 6 or nq in corpus_norm:
            return True, None, 1.0
        best_ratio = 0.0
        best_match: str | None = None
        q_len = len(quote)
        for line in corpus_raw.splitlines():
            body = re.sub(r"^\[[^\]]+\]\s*", "", line).strip()
            if len(body) < max(6, q_len // 2):
                continue
            nb = cls.normalize(body)
            if nq in nb:
                return True, None, 1.0
            if len(body) <= q_len + 24:
                score = difflib.SequenceMatcher(None, nq, nb).ratio()
                if score > best_ratio:
                    best_ratio, best_match = score, body
            else:
                stride = max(1, q_len // 5)
                for offset in range(0, max(1, len(body) - q_len + 1), stride):
                    window = body[offset : offset + q_len + 8].strip()
                    score = difflib.SequenceMatcher(None, nq, cls.normalize(window)).ratio()
                    if score > best_ratio:
                        best_ratio, best_match = score, window
        if best_ratio >= threshold and best_match:
            return True, best_match, best_ratio
        return False, None, best_ratio

    @classmethod
    def audit_tree_quotes(cls, root_obj: Any, corpus_raw: str, autofix: bool = True) -> tuple[int, int, list[str], bool]:
        corpus_norm = cls.normalize(corpus_raw)
        total = 0
        matched = 0
        drifted: list[str] = []
        mutated = False

        def walk(node: Any) -> None:
            nonlocal total, matched, mutated
            match node:
                case dict():
                    for key, val in node.items():
                        if key.lower() in QUOTE_FIELD_SET:
                            if isinstance(val, str) and val.strip():
                                total += 1
                                ok, snapped, ratio = cls.snap_to_corpus(val, corpus_raw, corpus_norm)
                                if ok:
                                    matched += 1
                                    if autofix and snapped and snapped != val:
                                        node[key] = snapped
                                        mutated = True
                                else:
                                    drifted.append(f"{key}(sim={ratio:.2f}): {val[:64]}")
                            elif isinstance(val, list):
                                for idx, elem in enumerate(val):
                                    if isinstance(elem, str) and elem.strip():
                                        total += 1
                                        ok, snapped, ratio = cls.snap_to_corpus(elem, corpus_raw, corpus_norm)
                                        if ok:
                                            matched += 1
                                            if autofix and snapped and snapped != elem:
                                                val[idx] = snapped
                                                mutated = True
                                        else:
                                            drifted.append(f"{key}[{idx}](sim={ratio:.2f}): {elem[:64]}")
                                    else:
                                        walk(elem)
                        else:
                            walk(val)
                case list():
                    for item in node:
                        walk(item)

        walk(root_obj)
        return total, matched, drifted, mutated

    @classmethod
    def detect_fabricated_links(cls, payload: dict[str, Any], corpus_raw: str) -> list[str]:
        issues: list[str] = []
        src_dois = {d.lower() for d in cls._DOI_RX.findall(corpus_raw)}
        src_urls = {u.lower().rstrip(".,;)") for u in cls._URL_RX.findall(corpus_raw)}
        serialized = json.dumps(payload, ensure_ascii=False)
        for m in cls._DOI_RX.finditer(serialized):
            doi = m.group(0).lower()
            lead = serialized[max(0, m.start() - 48) : m.start()]
            if doi not in src_dois and not cls._NEG_RX.search(lead):
                issues.append(f"ungrounded_doi:{doi}")
        for m in cls._URL_RX.finditer(serialized):
            url = m.group(0).lower().rstrip(".,;)")
            lead = serialized[max(0, m.start() - 48) : m.start()]
            if url not in src_urls and not cls._NEG_RX.search(lead) and "example.org" not in url and "localhost" not in url:
                issues.append(f"ungrounded_url:{url}")
        return issues[:4]


class NumericAuditor:
    """Word-boundary numeric and statistical conservation verifier."""

    _NUM_TOKEN_RX = re.compile(r"\d+(?:[.,]\d+)?")
    _IDENT_STRIP_RX = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-/]*")
    _QUANT_UNIT_RX = re.compile(
        r"\b\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?\s*(?:%|mA/cm2|mAh/g|mAh/cm2|mS/cm|S/cm|Ω·?cm2|ohm\s*cm2|"
        r"nm|µm|um|mm|cm2|cm|V|mV|eV|keV|h|hr|min|s|ms|MPa|GPa|kPa|°C|℃|K|mg/cm2|mg|g|kg|Hz|kHz|MHz|GHz)\b"
        r"|\bn\s*=\s*\d+\b|\bp\s*[<=>]\s*0?\.\d+",
        re.IGNORECASE,
    )

    @staticmethod
    def contains_number(haystack: str, token: str) -> bool:
        if not token or not haystack:
            return False
        pat = re.compile(r"(?<![\d.])" + re.escape(token) + r"(?![.,]?\d)")
        if pat.search(haystack):
            return True
        sq_hay = re.sub(r"[,\s]", "", haystack)
        sq_tok = re.sub(r"[,\s]", "", token)
        if not sq_tok:
            return False
        return bool(re.compile(r"(?<![\d.])" + re.escape(sq_tok) + r"(?![.,]?\d)").search(sq_hay))

    @classmethod
    def extract_bare_numbers(cls, text: str) -> list[str]:
        cleaned = cls._IDENT_STRIP_RX.sub(" ", str(text or ""))
        return cls._NUM_TOKEN_RX.findall(cleaned)

    @classmethod
    def extract_quantities(cls, text: str) -> list[str]:
        seen: list[str] = []
        for hit in cls._QUANT_UNIT_RX.findall(str(text or "")):
            tok = re.sub(r"\s+", " ", hit).strip()
            if tok and tok not in seen:
                seen.append(tok)
        return seen

    @classmethod
    def verify_claim_numbers(cls, claims: list[dict[str, Any]]) -> tuple[int, list[str]]:
        checked = 0
        missing: list[str] = []
        for item in claims:
            if not isinstance(item, dict):
                continue
            quotes = " ".join(
                str(ev.get("quote") or "") for ev in (item.get("evidence") or []) if isinstance(ev, dict)
            )
            if not quotes.strip():
                continue
            for num in cls.extract_bare_numbers(str(item.get("text") or "")):
                checked += 1
                if not cls.contains_number(quotes, num):
                    missing.append(f"{item.get('claim_id', '?')}:{num}")
        return checked, missing


class ExhibitValidator:
    """Validates 4-class exhibit identity without false-flagging valid inline Figure/Table mentions."""

    _REF_RX = re.compile(
        r"\b(?:Figure|Fig\.?|Table|Tab\.?)\s*([Ss]?\d+[A-Za-z]?)(?!\.\d)"
        r"|(?<![微视地热草框流构柱折散原子总代列图报])(?:图|表)\s*([Ss]?\d+[A-Za-z]?)(?!\.\d|\s*(?:%|A\b|Å|nm|mm|cm|ms|s\b|eV|V\b|kPa|mg|个|组|项|种|次|倍|年|月|周|天))",
        re.IGNORECASE,
    )
    _SCHEMATIC_CUES = (
        "schematic",
        "illustration",
        "workflow",
        "framework",
        "architecture",
        "overview",
        "diagram",
        "mechanism",
        "pipeline",
        "示意",
        "框架",
        "流程",
        "机理",
    )
    _BASELINE_CUES = ("prior work", "literature", "baseline", "previous", "et al.", "前人", "文献", "基线")

    @classmethod
    def canonical_tokens(cls, text: str) -> list[str]:
        tokens: list[str] = []
        for m in cls._REF_RX.finditer(str(text or "")):
            raw = m.group(0)
            num = (m.group(1) or m.group(2) or "").strip()
            prefix = "Table" if raw.lower().startswith(("tab", "表")) else "Figure"
            canonical = f"{prefix} {num}"
            if canonical not in tokens:
                tokens.append(canonical)
        return tokens

    @classmethod
    def classify(cls, exhibit_id: str, caption: str) -> EvidenceClass:
        low_id = exhibit_id.lower()
        low_cap = caption.lower()
        if low_id.startswith(("tab", "表")):
            return EvidenceClass.DATA_TABLE
        if any(cue in low_cap for cue in cls._SCHEMATIC_CUES):
            return EvidenceClass.SCHEMATIC
        if any(cue in low_cap for cue in cls._BASELINE_CUES) and "this work" not in low_cap and "compar" not in low_cap:
            return EvidenceClass.PRIOR_BASELINE
        return EvidenceClass.EXPERIMENTAL

    @classmethod
    def audit_slides(
        cls,
        slides: list[dict[str, Any]],
        detected_exhibits: list[dict[str, Any]],
        corpus_raw: str,
    ) -> dict[str, Any]:
        # Build complete corpus-level valid exhibit set so legitimate inline mentions are NEVER false-flagged!
        known_ids: set[str] = set()
        class_lookup: dict[str, str] = {}
        for ex in detected_exhibits:
            eid = str(ex.get("exhibit_id") or "").strip()
            if not eid:
                continue
            known_ids.add(eid.lower())
            for tok in cls.canonical_tokens(eid):
                known_ids.add(tok.lower())
                class_lookup[tok.lower()] = str(ex.get("evidence_class") or "")
        for tok in cls.canonical_tokens(corpus_raw):
            known_ids.add(tok.lower())

        orphan_refs: list[str] = []
        schematic_as_exp: list[str] = []
        for sl in slides:
            sno = sl.get("slide_number")
            ex = sl.get("exhibit") if isinstance(sl.get("exhibit"), dict) else {}
            pv = sl.get("provenance") if isinstance(sl.get("provenance"), dict) else {}
            joined = "\n".join([
                str(sl.get("action_title") or ""),
                " ".join(str(b) for b in (sl.get("bullets") or [])),
                str(ex.get("exhibit_id") or ""),
                " ".join(str(c) for c in (pv.get("cited_exhibits") or [])),
            ])
            for tok in cls.canonical_tokens(joined):
                if known_ids and tok.lower() not in known_ids:
                    orphan_refs.append(f"S{sno}:{tok}")
            ex_id = str(ex.get("exhibit_id") or "").strip()
            ex_cls = str(ex.get("evidence_class") or "").strip().lower()
            for tok in cls.canonical_tokens(ex_id):
                truth = class_lookup.get(tok.lower(), "")
                if truth == EvidenceClass.SCHEMATIC.value and ex_cls == EvidenceClass.EXPERIMENTAL.value:
                    schematic_as_exp.append(f"S{sno}:{tok}")

        return {
            "known_exhibits_count": len(known_ids),
            "orphan_refs": orphan_refs,
            "schematic_mislabeled": schematic_as_exp,
            "ok": not orphan_refs and not schematic_as_exp,
        }


class ContractRouter:
    """Normalizes runtime output_contract specs, routes semantic keys, and enforces lossless byte caps."""

    _HOST_PATH_RX = re.compile(r"(?:[A-Za-z]:\\[^\s\"']+|/(?:Users|home)/[^\s\"']+)")

    @staticmethod
    def extract_specs(case: dict[str, Any]) -> dict[str, Any]:
        raw = case.get("output_contract") if isinstance(case, dict) else None
        match raw:
            case dict():
                return {str(k): v for k, v in raw.items()}
            case list():
                parsed: dict[str, Any] = {}
                for elem in raw:
                    if isinstance(elem, str) and elem.strip():
                        parsed[elem.strip()] = ""
                    elif isinstance(elem, dict):
                        key = elem.get("name") or elem.get("key") or elem.get("field")
                        if key:
                            parsed[str(key)] = elem
                return parsed
            case _:
                return {}

    @staticmethod
    def detect_style(specs: dict[str, Any]) -> ContractStyle:
        if any(isinstance(v, dict) and v.get("type") == "path" for v in specs.values()):
            return ContractStyle.PATH_OBJECT
        if specs and all(isinstance(v, str) for v in specs.values()):
            return ContractStyle.FLAT_DESCRIPTOR
        return ContractStyle.ENVELOPE

    @staticmethod
    def classify_key(key: str) -> str:
        low = str(key or "").strip().lower()
        for needle, semantic in ORDERED_SEMANTIC_RULES:
            if needle in low:
                return semantic
        return "generic"

    @staticmethod
    def is_zero_hit_key(key: str) -> bool:
        low = str(key or "").lower()
        return any(frag in low for frag in ZERO_HIT_FRAGMENTS)

    @classmethod
    def is_empty_value(cls, key: str, value: Any) -> bool:
        match value:
            case None:
                return True
            case str():
                return not value.strip()
            case list():
                return False if (len(value) == 0 and cls.is_zero_hit_key(key)) else len(value) == 0
            case dict():
                if len(value) == 0:
                    return True
                return "value" in value and value.get("value") is None and ("note" in value or "hint" in value)
            case _:
                return False

    @staticmethod
    def contract_status_enum(specs: dict[str, Any]) -> tuple[str, ...]:
        raw = specs.get("status")
        if isinstance(raw, dict):
            for field_name in ("enum", "allowed", "values", "options"):
                vals = raw.get(field_name)
                if isinstance(vals, list) and vals:
                    return tuple(str(x).strip() for x in vals if str(x).strip())
        elif isinstance(raw, str) and "|" in raw:
            known = {tok for group in STATUS_VOCAB_GROUPS.values() for tok in group}
            segments = [s.strip().strip("`\"'()（）[]【】<>《》.。") for s in raw.split("|") if s.strip()]
            tokens: list[str] = []
            for seg in segments:
                head = seg.split()[0].lower() if seg.split() else ""
                if head not in known:
                    return ()
                if head not in tokens:
                    tokens.append(head)
            if len(tokens) >= 2 and len(tokens) == len(segments):
                return tuple(tokens)
        return ()

    @classmethod
    def map_status(
        cls,
        specs: dict[str, Any],
        *,
        has_case: bool,
        has_material: bool,
        has_blocking_issue: bool,
    ) -> str:
        if not has_case:
            canonical = "input_error"
        elif not has_material:
            canonical = "insufficient_evidence"
        elif has_blocking_issue:
            canonical = "partial"
        else:
            canonical = "answered"

        allowed = cls.contract_status_enum(specs)
        if allowed:
            lower_idx = {a.lower(): a for a in allowed}
            for candidate in STATUS_VOCAB_GROUPS.get(canonical, (canonical,)):
                if candidate in lower_idx:
                    return lower_idx[candidate]
            return allowed[0]
        return canonical

    @staticmethod
    def resolve_path_targets(specs: dict[str, Any]) -> dict[str, str]:
        targets = {
            "pptx": "deck.pptx",
            "pdf": "deck.pdf",
            "evidence_report": "slide-evidence-report.md",
            "speaker_notes": "speaker-notes.md",
            "evidence_map_json": "slide-evidence-map.json",
            "export_checks_json": "slide-export-checks.json",
        }
        for key, spec in specs.items():
            if not (isinstance(spec, dict) and spec.get("type") == "path"):
                continue
            rel = re.sub(r"^/?app/output/", "", str(spec.get("value") or "").strip()).lstrip("/")
            if not rel:
                continue
            lk, lv = key.lower(), rel.lower()
            if lv.endswith(".pptx") or ("deck" in lk and not lv.endswith(".pdf")):
                targets["pptx"] = rel
            elif lv.endswith(".pdf") or "pdf" in lk:
                targets["pdf"] = rel
            elif "note" in lk or "note" in lv:
                targets["speaker_notes"] = rel
            elif lv.endswith(".md") or "report" in lk:
                targets["evidence_report"] = rel
            elif lv.endswith(".json") and ("map" in lk or "evidence" in lk):
                targets["evidence_map_json"] = rel
            elif lv.endswith(".json") and ("check" in lk or "audit" in lk or "compliance" in lk):
                targets["export_checks_json"] = rel
        return targets

    @classmethod
    def sanitize_host_paths(cls, obj: Any) -> Any:
        match obj:
            case str():
                if obj.startswith(("/input", "/app/work", "/app/output", "/skills/")):
                    return obj
                return cls._HOST_PATH_RX.sub("<redacted_path>", obj)
            case list():
                return [cls.sanitize_host_paths(x) for x in obj]
            case dict():
                return {k: cls.sanitize_host_paths(v) for k, v in obj.items()}
            case _:
                return obj

    @classmethod
    def serialize_compact(
        cls,
        payload: dict[str, Any],
        specs: dict[str, Any],
        style: ContractStyle,
    ) -> dict[str, Any]:
        """Enforce <=14,500 B for path_object contracts and <=18,000 B for envelope/flat WITHOUT mid-word chopping."""
        data = cls.sanitize_host_paths(copy.deepcopy(payload))
        cap = PATH_CONTRACT_CAP_BYTES if style == ContractStyle.PATH_OBJECT else ENVELOPE_CONTRACT_CAP_BYTES
        contract_keys = list(specs.keys())

        # Reorder keys in strict size-ascending tiers so ALL scalar, path, string, exception,
        # uncertainty, compliance_checks, AND render_and_version_log keys start well inside chars 0..2,000!
        heavy_container_keys = {"slide_outline", "page_evidence_map", "evidence", "content_map", "render_and_version_log"}
        scalar_or_path_contract_keys = [
            k for k in contract_keys
            if k not in heavy_container_keys
            and (
                isinstance(data.get(k), (str, int, float, bool))
                or (isinstance(data.get(k), dict) and data[k].get("type") == "path")
                or (isinstance(data.get(k), list) and len(data[k]) == 0)
            )
        ]
        other_small_contract_keys = [
            k for k in contract_keys
            if k not in heavy_container_keys
            and k not in scalar_or_path_contract_keys
            and len(json.dumps(data.get(k), ensure_ascii=False, default=str)) <= 380
        ]
        large_contract_keys = [
            k for k in contract_keys
            if k not in scalar_or_path_contract_keys and k not in other_small_contract_keys
        ]

        ordered: dict[str, Any] = {}
        priority_order = [
            # Tier 1: Core scalars (~320 B)
            "case_id",
            "status",
            "deck_title",
            "audience",
            "duration_minutes",
            "language",
            "slide_count",
            "summary",
            "status_reason",
            # Tier 2: Path & string contract deliverables (~240 B)
            "editable_deck",
            "rendered_pdf",
            "evidence_report",
            "speaker_notes_doc",
            "editable_source",
            "export_artifact",
            "deck_path",
            "deck_pptx",
            "pdf_path",
            "deck_pdf",
            "mapping_report",
            "slide_evidence_map",
            *scalar_or_path_contract_keys,
            # Tier 3: Compact audit & exception keys (~500 B -> offset well under 1,600 B!)
            "exceptions",
            "unmatched_issues",
            "uncertainties",
            "compliance_checks",
            *other_small_contract_keys,
            # Tier 4: Render/version log (key starts around offset ~1,200..1,600 B, safely < 2,500!)
            "render_and_version_log",
            # Tier 5: Larger structured narrative/map containers & companion anchors
            "content_map",
            "slide_outline",
            "page_evidence_map",
            *large_contract_keys,
            *ANCHOR_ROOT_KEYS,
        ]
        for k in priority_order:
            if k in data and k not in ordered:
                ordered[k] = data[k]
        for k, v in data.items():
            if k not in ordered:
                ordered[k] = v
        data = ordered

        def compact_len(obj: dict[str, Any]) -> int:
            return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")) + 1

        if compact_len(data) <= cap:
            return data

        protected_roots = set(contract_keys) | set(ANCHOR_ROOT_KEYS)
        has_contract_evmap = any(cls.classify_key(ck) == "evidence_map" for ck in contract_keys)

        # Stage 1: drop redundant auxiliary diagnostic subfields FIRST (zero prose chopping!)
        if isinstance(data.get("compliance_checks"), dict):
            data["compliance_checks"].pop("checks", None)
        for k, v in data.items():
            if cls.classify_key(k) in ("render_log", "change_log") and isinstance(v, dict):
                if isinstance(v.get("pdf_export"), dict):
                    v["pdf_export"].pop("attempts", None)
        if compact_len(data) <= cap:
            return data

        # Stage 2: aggressively deduplicate companion `evidence` and `uncertainty` lists BEFORE EVER touching page_evidence_map.quote!
        if has_contract_evmap and "evidence" not in contract_keys and isinstance(data.get("evidence"), list):
            if len(data["evidence"]) > 1:
                data["evidence"] = data["evidence"][:1]
        if "uncertainty" not in contract_keys and isinstance(data.get("uncertainty"), list) and isinstance(data.get("uncertainties"), list):
            if len(data["uncertainty"]) > 1:
                data["uncertainty"] = data["uncertainty"][:1]
        if compact_len(data) <= cap:
            return data

        # Stage 3: drop secondary non-essential subfields inside evidence_map/evidence entries
        for k, v in data.items():
            if cls.classify_key(k) in ("evidence_map", "evidence") and isinstance(v, list):
                for entry in v:
                    if isinstance(entry, dict):
                        for drop_k in ("caption_summary", "title_suffix", "source_paragraph_ids", "location", "kind"):
                            entry.pop(drop_k, None)
        if compact_len(data) <= cap:
            return data

        # Stage 4: drop non-protected extra top-level keys if any
        for k in list(data.keys()):
            if k not in protected_roots and compact_len(data) > cap:
                data.pop(k, None)
        if compact_len(data) <= cap:
            return data

        # Stage 5: trim quotes ONLY at COMPLETE sentence boundaries (NEVER mid-sentence, NEVER touch summary/status_reason/bullets!)
        def trim_quote_to_complete_sentence(q_str: str, target_len: int) -> str:
            if len(q_str) <= target_len:
                return q_str
            # Find real complete sentence ends (avoiding decimals and et al./Fig./Tab.)
            ends: list[int] = []
            for m in re.finditer(r"(?:(?<!\d)\.(?!\d)|[!?。！？])(?=\s|$)", q_str):
                if q_str[m.start()] == "." and re.search(r"\b(?:et\s+al|Fig|Eq|Tab|vs|e\.g|i\.e|approx)$", q_str[: m.start()], re.I):
                    continue
                ends.append(m.end())
            fitting = [pos for pos in ends if 40 <= pos <= target_len + 40]
            if fitting:
                return q_str[: fitting[-1]].strip()
            if ends and ends[0] <= target_len + 140:
                return q_str[: ends[0]].strip()
            return QuoteVerifier.clip_verbatim_preserve_stats(q_str, limit=target_len, hard_ceiling=target_len + 48)

        def clip_evidence_quotes(qlim: int) -> None:
            for k, v in data.items():
                if cls.classify_key(k) not in ("evidence_map", "evidence"):
                    continue
                if isinstance(v, list):
                    for entry in v:
                        if isinstance(entry, dict):
                            for qk in ("quote", "source_quote", "verbatim_quote"):
                                if isinstance(entry.get(qk), str) and len(entry[qk]) > qlim:
                                    entry[qk] = trim_quote_to_complete_sentence(entry[qk], qlim)

        for qlim in (260, 200, 150):
            if compact_len(data) <= cap:
                return data
            clip_evidence_quotes(qlim)

        # Stage 6: trim secondary verbose notes/rationale strictly at sentence/word boundaries (NEVER status_reason/summary/bullets)
        def trim_secondary_notes(node: Any, max_len: int) -> None:
            match node:
                case dict():
                    for k, v in list(node.items()):
                        if k.lower() in QUOTE_FIELD_SET or k in ("bullets", "content_points", "status_reason", "summary") or (k == "value" and node.get("type") == "path"):
                            continue
                        if isinstance(v, str) and k.lower() in SHRINKABLE_PROSE_KEYS and len(v) > max_len:
                            node[k] = QuoteVerifier.clip_verbatim_preserve_stats(v, limit=max_len, hard_ceiling=max_len + 24)
                        else:
                            trim_secondary_notes(v, max_len)
                case list():
                    for item in node:
                        trim_secondary_notes(item, max_len)

        for limit_chars in (140, 100):
            if compact_len(data) <= cap:
                return data
            trim_secondary_notes(data, limit_chars)

        if compact_len(data) > cap and has_contract_evmap and "evidence" not in contract_keys and isinstance(data.get("evidence"), list) and len(data["evidence"]) > 1:
            data["evidence"] = data["evidence"][:1]

        return data

    @staticmethod
    def write_result_json(path: Path, data: dict[str, Any], cap: int) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Always write minified UTF-8 JSON for maximum information density within Harbor contract caps
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)
        return path.stat().st_size
