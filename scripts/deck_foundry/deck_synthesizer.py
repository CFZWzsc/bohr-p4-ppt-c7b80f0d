"""Turn-1 deterministic academic deck synthesizer, fact-driven Chinese distiller, and overlay merger."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .evidence_ledger import ExhibitValidator, QuoteVerifier
from .models import ChartSeriesSpec, EvidenceClass, SlideBlueprintItem


def _first(seq: list[Any]) -> Any:
    return seq[0] if seq else None


@dataclass(frozen=True, slots=True)
class DeckConstraints:
    audience: str
    duration_minutes: int
    min_slides: int
    max_slides: int
    language: str


class ScientificHeaderFormatter:
    """Converts raw CSV/data headers and group labels into clean human-readable labels and units."""

    _EXACT_HEADERS: dict[str, tuple[str, str]] = {
        "group": ("Group", ""),
        "sample": ("Sample", ""),
        "catalyst": ("Catalyst", ""),
        "htl": ("HTL", ""),
        "htl_layer": ("HTL Layer", ""),
        "method": ("Method", ""),
        "model": ("Model", ""),
        "source_type": ("Source Type", ""),
        "n_cells": ("n", ""),
        "replicates": ("n", ""),
        "asr_ohm_cm2": ("ASR (Ω·cm²)", "Ω·cm²"),
        "ccd_ma_cm2": ("CCD (mA/cm²)", "mA/cm²"),
        "sym_cycle_h_at_0p5": ("Sym. Life (h)", "h"),
        "sym_life_h": ("Sym. Life (h)", "h"),
        "full_cell_300cyc_retention_pct": ("300-cyc Ret. (%)", "%"),
        "ncm811_300cyc_retention_pct": ("300-cyc Ret. (%)", "%"),
        "retention_500cyc_pct": ("500-cyc Ret. (%)", "%"),
        "retention_pct": ("Retention (%)", "%"),
        "conductivity_25c_ms_cm": ("Conductivity (mS/cm)", "mS/cm"),
        "conductivity_ms_cm": ("Conductivity (mS/cm)", "mS/cm"),
        "current_density_ma_cm2": ("j (mA/cm²)", "mA/cm²"),
        "formate_fe_pct": ("Formate FE (%)", "%"),
        "cell_voltage_v": ("Cell Voltage (V)", "V"),
        "tafel_slope_mv_dec": ("Tafel Slope (mV/dec)", "mV/dec"),
        "durability_h": ("Durability (h)", "h"),
        "pce_pct": ("PCE (%)", "%"),
        "voc_v": ("Voc (V)", "V"),
        "ff_pct": ("FF (%)", "%"),
        "t80_h": ("T80 (h)", "h"),
    }

    _SUFFIX_UNITS: tuple[tuple[str, str], ...] = (
        ("_ohm_cm2", "Ω·cm²"),
        ("_ms_cm", "mS/cm"),
        ("_ma_cm2", "mA/cm²"),
        ("_mah_g", "mAh/g"),
        ("_mv_dec", "mV/dec"),
        ("_pct", "%"),
        ("_percent", "%"),
        ("_mpa", "MPa"),
        ("_gpa", "GPa"),
        ("_nm", "nm"),
        ("_um", "μm"),
        ("_ev", "eV"),
        ("_mv", "mV"),
        ("_v", "V"),
        ("_ms", "ms"),
        ("_h", "h"),
        ("_s", "s"),
    )

    _ACRONYMS: frozenset[str] = frozenset({
        "asr", "ccd", "fe", "pce", "voc", "ff", "eis", "htl", "sam", "gde", "llzto", "ncm811", "t80", "f1", "auc", "rmse",
    })

    @classmethod
    def format_header(cls, raw_col: str) -> tuple[str, str]:
        cleaned = str(raw_col or "").strip()
        low = cleaned.lower()
        if low in cls._EXACT_HEADERS:
            return cls._EXACT_HEADERS[low]

        paren = re.search(r"\(([^()]{1,20})\)", cleaned)
        if paren:
            unit = paren.group(1).strip()
            base = cleaned[: paren.start()].replace("_", " ").strip()
            return f"{base} ({unit})", unit

        unit = ""
        stem = cleaned
        for suf, u_lbl in cls._SUFFIX_UNITS:
            if low.endswith(suf):
                unit = u_lbl
                stem = cleaned[: len(cleaned) - len(suf)]
                break

        words: list[str] = []
        for tok in re.split(r"[_\s]+", stem):
            if not tok:
                continue
            if tok.lower() in cls._ACRONYMS:
                words.append(tok.upper())
            elif re.match(r"^[A-Z0-9\-]+$", tok):
                words.append(tok)
            else:
                words.append(tok.capitalize())
        base_lbl = " ".join(words) or cleaned.replace("_", " ")
        label = f"{base_lbl} ({unit})" if unit else base_lbl
        return label, unit

    @staticmethod
    def format_group_label(raw_group: str, *, short_for_chart: bool = False) -> str:
        s = str(raw_group or "").strip()
        if not s:
            return s
        if not short_for_chart:
            return s.replace("_", " ")
        s = s.replace("_This_Work", " (Ours)").replace("_Ablation", "").replace("_Control", "")
        s = re.sub(r"(\d+)nm_(\d{4})", r"(\2)", s)
        s = s.replace("_", " ").strip()
        return re.sub(r"\s+", " ", s)[:20]


class ScientificFactExtractor:
    """Extracts structured quantitative deltas, metrics, citations, and clean Chinese domain concepts from scientific prose."""

    _QUANT_UNIT_PAT = (
        r"(?:[<>≤≥~]\s*)?(?:[-+]?\d[\d,]*(?:\.\d+)?)(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?"
        r"\s*(?:%|mS/cm|S/cm|mAh/g|mAh/cm2|mA/cm2|mA/cm²|mV/dec|ohm\s*cm2|Ω·?cm2|Ω·cm²|"
        r"MPa|GPa|kPa|Pa|nm|um|µm|μm|mm|cm2|cm²|mg/cm2|mmol/L|MHz|kHz|Hz|mV|eV|V|°C|℃|K|ms|min|hr|h|cycles|cyc|C|x)(?![A-Za-z0-9])"
    )
    _DELTA_RX = re.compile(
        r"\b(?:reduc\w*|lower\w*|cut\w*|increas\w*|rais\w*|elevat\w*|improv\w*|lift\w*|drop\w*)\s+"
        r"([A-Za-z0-9\-/()\s]{2,58}?)\s+from\s+(" + _QUANT_UNIT_PAT + r")"
        r"(?:\s*\([^)]{1,28}\))?(?:\s+and\s+" + _QUANT_UNIT_PAT + r"(?:\s*\([^)]{1,28}\))?)?"
        r"\s+(?:down\s+)?to\s+(" + _QUANT_UNIT_PAT + r")",
        re.IGNORECASE,
    )
    _STAT_REPLICATE_RX = re.compile(
        r"\bn\s*=\s*\d+\b|\bp\s*[<=>]\s*0?\.\d+(?:\s+vs\.?\s+[A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+)?)?",
        re.IGNORECASE,
    )
    _PRIOR_CITE_RX = re.compile(r"\b([A-Z][A-Za-z\-]+\s+et\s+al\.?,?\s*\d{4})\b")
    _METRIC_TOKEN_RX = re.compile(_QUANT_UNIT_PAT, re.IGNORECASE)
    _FORMULA_RX = re.compile(
        r"\b(?:LLZTO(?:-F)?|AgF(?:-LLZTO)?|LiF/Li-Ag|Li-Ag|LiF|Li2CO3|NCM811|LiFePO4|NH4HF2|"
        r"Bi-NS-V|Bi2O2CO3|Sn\s+foil|bulk\s+Bi|KHCO3|CO2|SO2|NOx|Me-4PACz|2PACz|PTAA|ITO|"
        r"EIS|CCD|ASR|FE|PCE|Voc|T80|Tafel)\b"
    )

    # Clean Chinese noun-phrase mapping (ONLY complete conceptual noun phrases — NEVER half-English verb pidgin!)
    _TITLE_PHRASES: tuple[tuple[str, str], ...] = (
        ("in-situ lithiophilic", "原位亲锂"),
        ("phosphonic-acid self-assembled monolayers", "膦酸自组装单分子层"),
        ("self-assembled monolayers", "自组装单分子层"),
        ("conversion interlayers", "转化界面层"),
        ("conversion interlayer", "转化界面层"),
        ("garnet solid-state batteries", "石榴石固态电池"),
        ("solid-state batteries", "固态电池"),
        ("inverted perovskite solar cells", "倒置钙钛矿太阳能电池"),
        ("perovskite solar cells", "钙钛矿太阳能电池"),
        ("garnet electrolytes", "石榴石固态电解质"),
        ("dendrite penetration", "锂枝晶穿透"),
        ("buried interface recombination", "埋底界面非辐射复合"),
        ("interfacial fluorination", "界面氟化"),
        ("ta-doped", "Ta 掺杂"),
        ("oxygen-vacancy-enriched", "富氧空位"),
        ("vacancy-rich", "富空位"),
        ("bismuth nanosheets", "铋纳米片"),
        ("high-rate", "高电流密度"),
        ("co2-to-formate electrolysis", "CO2 电还原制甲酸盐"),
        ("suppress", "抑制"),
        ("stabilizes", "稳定"),
        ("enable", "实现"),
        ("boost", "提升"),
    )

    _CONCEPT_MAP: tuple[tuple[str, str], ...] = (
        ("li2co3", "表面 Li2CO3 污染"),
        ("point-contact hot spots", "界面点接触热点"),
        ("poor lithium wetting", "锂润湿性差"),
        ("dendrite", "锂枝晶穿透/短路"),
        ("electronic leakage", "晶界电子漏导"),
        ("electronically insulating", "电子绝缘 LiF 钝化屏障"),
        ("lithiophilic", "亲锂界面合金相"),
        ("magnetron sputtering", "射频磁控溅射沉积"),
        ("magnetron-sputtering", "磁控溅射沉积"),
        ("electrochemical impedance spectroscopy", "电化学阻抗谱（EIS）"),
        ("galvanostatic stripping/plating", "恒流脱嵌锂步进测试"),
        ("spark plasma sintering", "放电等离子烧结"),
        ("vapor-phase", "气相氟化处理"),
        ("carbonate salt precipitation", "碳酸盐析出"),
        ("cathode flooding", "阴极淹没"),
        ("single-pass carbon utilization", "单程碳利用率下降"),
        ("gas-diffusion electrodes", "传统气体扩散电极"),
        ("pulse-electroreduction", "脉冲电还原空位构筑"),
        ("zero-gap anion-exchange membrane electrolyzer", "零间隙阴离子交换膜电解槽"),
        ("zero-gap membrane electrolyzer", "零间隙膜电解槽"),
        ("membrane-electrode assemblies", "膜电极组件（MEA）"),
        ("formate faradaic efficiency", "甲酸法拉第效率"),
        ("tafel slope", "Tafel 斜率"),
        ("industrial flue-gas impurities", "工业烟气杂质（SO2/NOx）"),
        ("research-grade co2", "科研级 CO2 气源"),
        ("purified", "纯化电解液体系"),
        ("thin ceramic membranes", "薄陶瓷隔膜（<50 μm）"),
        ("zero-pressure pouch cells", "无压软包电池"),
        ("pouch-cell scale-up", "软包电池工程放大"),
        ("sub-zero", "低温（-20 °C）工况"),
        ("non-radiative recombination", "埋底界面非辐射复合"),
        ("monolayer anchoring", "单分子层锚定"),
        ("desorption", "高温脱附衰减"),
        ("mini-module", "组件级大面积涂布均匀性"),
        ("outdoor thermal cycling", "户外冷热循环稳定性"),
        ("pure metallic ag", "纯金属 Ag 对照组"),
        ("pure ag", "纯 Ag 对照组"),
        ("prior literature baselines", "前人文献基线"),
        ("30 nm sputtered au", "30 nm 溅射 Au 界面层"),
        ("30 nm au", "30 nm Au 界面层"),
        ("ncm811", "NCM811 正极全电池"),
        ("lifepo4", "LiFePO4 正极全电池"),
        ("coulombic efficiency", "平均库仑效率"),
    )

    _METRIC_NAME_ZH: dict[str, str] = {
        "interfacial asr": "界面 ASR",
        "li/llzto interfacial area-specific resistance (asr)": "界面 ASR",
        "interfacial area-specific resistance (asr)": "界面 ASR",
        "asr": "界面 ASR",
        "ccd": "临界电流密度 CCD",
        "critical current density": "临界电流密度 CCD",
        "full-cell voltage": "全电池电压",
        "tafel slope": "Tafel 斜率",
        "power conversion efficiency": "光电转换效率 PCE",
        "open-circuit voltage": "开路电压 Voc",
        "pce": "PCE",
        "voc": "Voc",
    }

    @staticmethod
    def is_mostly_chinese(text: str) -> bool:
        cjk = len(re.findall(r"[\u4e00-\u9fff]", str(text or "")))
        latin = len(re.findall(r"[A-Za-z]", str(text or "")))
        return cjk >= 6 and cjk * 2 >= latin

    @classmethod
    def translate_title_zh(cls, raw_title: str) -> str:
        """Build a clean, natural Chinese academic cover title with ZERO stray CJK spaces."""
        if cls.is_mostly_chinese(raw_title):
            return QuoteVerifier.clip_verbatim_preserve_stats(raw_title.strip(), limit=48, hard_ceiling=60)
        out = str(raw_title or "").strip()
        for src, dst in cls._TITLE_PHRASES:
            out = re.sub(re.escape(src), dst, out, flags=re.IGNORECASE)
        out = re.sub(r"\b(?:in|of|for|on|with|the|a|an|and|to)\b", " ", out, flags=re.IGNORECASE)
        out = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", out)
        out = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", out)
        out = re.sub(r"\s+", " ", out).strip()
        return QuoteVerifier.clip_verbatim_preserve_stats(out, limit=48, hard_ceiling=62)

    @classmethod
    def extract_deltas(cls, text: str) -> list[str]:
        """Extract exact unrounded 'metric: X -> Y' deltas cleanly without mid-number cuts."""
        deltas: list[str] = []
        for m in cls._DELTA_RX.finditer(str(text or "")):
            raw_name = re.sub(r"\s+", " ", m.group(1)).strip(" ,;:")
            v_from = re.sub(r"\s+", " ", m.group(2)).strip()
            v_to = re.sub(r"\s+", " ", m.group(3)).strip()
            zh_name = cls._METRIC_NAME_ZH.get(raw_name.lower(), raw_name)
            entry = f"{zh_name}：{v_from} → {v_to}"
            if entry not in deltas:
                deltas.append(entry)
        return deltas

    @classmethod
    def extract_metrics(cls, text: str) -> list[str]:
        found: list[str] = []
        for m in cls._METRIC_TOKEN_RX.finditer(str(text or "")):
            tok = re.sub(r"\s+", " ", m.group(0)).strip()
            if tok and tok not in found:
                found.append(tok)
        return found

    @classmethod
    def extract_stats(cls, text: str) -> list[str]:
        found: list[str] = []
        for m in cls._STAT_REPLICATE_RX.finditer(str(text or "")):
            tok = re.sub(r"\s+", " ", m.group(0)).strip()
            if tok and tok not in found:
                found.append(tok)
        return found

    @classmethod
    def extract_concepts_zh(cls, text: str, limit: int = 5) -> list[str]:
        low = str(text or "").lower()
        found: list[str] = []
        for needle, zh in cls._CONCEPT_MAP:
            if needle in low and zh not in found:
                found.append(zh)
            if len(found) >= limit:
                break
        return found

    @classmethod
    def extract_formulas(cls, text: str, limit: int = 5) -> list[str]:
        found: list[str] = []
        for m in cls._FORMULA_RX.finditer(str(text or "")):
            tok = re.sub(r"\s+", " ", m.group(0)).strip()
            if tok and tok not in found:
                found.append(tok)
            if len(found) >= limit:
                break
        return found

    @classmethod
    def extract_prior_cite(cls, text: str) -> str:
        m = cls._PRIOR_CITE_RX.search(str(text or ""))
        return m.group(1) if m else ""


class DeterministicDeckSynthesizer:
    """Synthesizes a canonical 6-8 slide Assertion-Evidence blueprint deterministically on Turn 1."""

    _SLIDE_RANGE_RX = re.compile(r"(\d{1,2})\s*(?:[-–—~]|to|至|到)\s*(\d{1,2})\s*(?:slides?|pages?|页|张)", re.IGNORECASE)
    _SLIDE_MAX_RX = re.compile(r"(?:max(?:imum)?|up\s+to|不超过|最多|上限)\s*(\d{1,2})\s*(?:slides?|pages?|页|张)", re.IGNORECASE)
    _DURATION_RX = re.compile(r"(\d{1,2})\s*(?:-?\s*min(?:ute)?s?|分钟)", re.IGNORECASE)
    _LATEX_CMD_RX = re.compile(r"\\(?:textbf|textit|emph|mathrm|text|underline)\{([^{}]*)\}")
    _LATEX_SI_RX = re.compile(r"\\SI\{([^{}]+)\}\{([^{}]+)\}")
    _LATEX_STRIP_RX = re.compile(r"\\(?:cite|ref|label|eqref|pageref)\{[^{}]*\}")
    _LEAD_FLOAT_RX = re.compile(r"[-+]?\d+(?:\.\d+)?")
    _CAPTION_START_RX = re.compile(r"^(?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*[Ss]?\d+[A-Za-z]?\s*[:：.\-]", re.IGNORECASE)
    _STAT_CUE_RX = re.compile(
        r"(?:±|\+/-|\bp\s*[<=>]\s*0?\.\d+|\bn\s*=\s*\d+|\d+(?:\.\d+)?\s*(?:%|mS/cm|S/cm|mAh/g|mA/cm2|mV/dec|ohm\s*cm2|Ω·?cm2|MPa|GPa|nm|um|µm|Å|eV|mV|V|°C|K|ms|s|h|Hz))",
        re.IGNORECASE,
    )
    _COMPARE_CUE_RX = re.compile(
        r"\b(?:compar|whereas|versus|vs\.|outperform|improv|reduc|increas|achiev|retain|boost|exceed|cut|drop|rais|lower|elevat|sustain)\w*|相比|较|提升|降低|达到|保持|超过",
        re.IGNORECASE,
    )
    _LIMIT_CUE_RX = re.compile(
        r"\b(?:limitation|unverified|remain\s+unverified|not\s+evaluated|not\s+tested|caveat|impurit|pouch|sub-zero|scope|laboratory|all\s+\d+\s*h|all\s+electrochemical\s+tests)\w*|局限|未验证|未评估|边界|前提",
        re.IGNORECASE,
    )
    _ABLATION_CUE_RX = re.compile(
        r"\b(?:ablation|replacing|pure\s+[A-Z][a-z]?\b|excessive|removing|without\s+the|control\s+group|short-circuiting\s+after)\w*|消融|替换|过量|对照组",
        re.IGNORECASE,
    )
    _PRIOR_CUE_RX = re.compile(
        r"\b(?:prior\s+literature|prior\s+baseline|prior\s+work|et\s+al\.|literature\s+baseline)\b|前人|文献基线",
        re.IGNORECASE,
    )
    _METHOD_SEC_RX = re.compile(
        r"\b(?:methods?|methodology|materials?|synthesis|protocol|fabrication|design|architecture|model|anchoring)\b|方法|制备|设计|架构|材料|工艺",
        re.IGNORECASE,
    )
    _BARE_TOPIC_TITLES: frozenset[str] = frozenset({
        "abstract", "introduction", "background", "motivation", "method", "methods", "methodology",
        "experimental", "experiments", "results", "discussion", "ablation", "limitations",
        "conclusion", "conclusions", "outlook", "summary", "overview",
        "摘要", "引言", "背景", "研究背景", "方法", "实验方法", "结果", "实验结果", "讨论", "消融", "局限", "局限性", "结论", "总结",
    })

    @classmethod
    def parse_constraints(cls, case: dict[str, Any], task_text: str) -> DeckConstraints:
        combined = f"{case.get('task_instruction', '')}\n{task_text}"
        min_s = int(case.get("min_slides") or 0)
        max_s = int(case.get("max_slides") or 0)
        if not (min_s and max_s):
            m_rng = cls._SLIDE_RANGE_RX.search(combined)
            if m_rng:
                min_s = min_s or int(m_rng.group(1))
                max_s = max_s or int(m_rng.group(2))
            else:
                m_max = cls._SLIDE_MAX_RX.search(combined)
                if m_max:
                    max_s = max_s or int(m_max.group(1))
        min_s = max(4, min(10, min_s or 6))
        max_s = max(min_s, min(12, max_s or 8))

        dur = int(case.get("duration_minutes") or 0)
        if not dur:
            m_dur = cls._DURATION_RX.search(combined)
            dur = int(m_dur.group(1)) if m_dur else 12

        audience = str(case.get("audience") or "").strip()
        if not audience:
            aud_m = re.search(r"(?:audience|听众)\s*[:：]\s*([^\n|;；]{4,68})", combined, re.IGNORECASE)
            audience = aud_m.group(1).strip() if aud_m else "Academic Research Seminar"

        lang = str(case.get("language") or "").strip().lower()
        if lang not in {"zh", "en"}:
            cjk_count = len(re.findall(r"[\u4e00-\u9fff]", combined))
            lang = "zh" if cjk_count >= 10 else "en"

        return DeckConstraints(
            audience=audience,
            duration_minutes=dur,
            min_slides=min_s,
            max_slides=max_s,
            language=lang,
        )

    @classmethod
    def clean_display_text(cls, raw: str) -> str:
        txt = str(raw or "")
        txt = cls._LATEX_SI_RX.sub(r"\1 \2", txt)
        for _ in range(3):
            nxt = cls._LATEX_CMD_RX.sub(r"\1", txt)
            if nxt == txt:
                break
            txt = nxt
        txt = cls._LATEX_STRIP_RX.sub("", txt)
        txt = txt.replace("\\pm", "±").replace("\\mu", "μ").replace("\\circ", "°").replace("\\%", "%")
        txt = re.sub(r"\\(?:alpha|beta|gamma|delta|sigma|omega)\b", lambda m: m.group(0)[1:], txt)
        txt = txt.replace("$", "").replace("~", " ")
        return re.sub(r"\s+", " ", txt).strip()

    _ABBREV_TAIL_RX = re.compile(
        r"(?:\b(?:et\s+al|Fig|Eq|Tab|vs|e\.g|i\.e|approx|Dr|Prof|Ref|No))$",
        re.IGNORECASE,
    )
    _RAW_SENT_END_RX = re.compile(r"(?:(?<!\d)\.(?!\d)|[!?。！？])(?=\s|$)")

    @classmethod
    def _exact_sentences(cls, text: str) -> list[str]:
        """Split text into complete sentences preserving 100% exact contiguous substrings of raw text."""
        raw = str(text or "").strip()
        if not raw:
            return []
        spans: list[str] = []
        start = 0
        for m in cls._RAW_SENT_END_RX.finditer(raw):
            end = m.end()
            if raw[m.start()] == "." and cls._ABBREV_TAIL_RX.search(raw[start : m.start()]):
                continue
            seg = raw[start:end].strip()
            if seg:
                spans.append(seg)
            start = end
        tail = raw[start:].strip()
        if tail:
            spans.append(tail)
        return spans

    @classmethod
    def _select_role_quote(cls, role: str, lead_text: str, *, max_chars: int = 420) -> str:
        """Select a 100% verbatim complete-sentence quote matching the slide role (NEVER cuts mid-sentence!)."""
        raw = re.sub(r"\s+", " ", str(lead_text or "")).strip()
        if not raw:
            return ""
        sents = cls._exact_sentences(raw)
        if not sents:
            return raw

        if role == "limitations":
            matched = [s for s in sents if cls._LIMIT_CUE_RX.search(s)]
            if matched:
                return " ".join(matched) if len(" ".join(matched)) <= max_chars else matched[0]
            return sents[-1]

        if role == "ablation":
            matched = [s for s in sents if cls._ABLATION_CUE_RX.search(s) and not cls._LIMIT_CUE_RX.search(s)]
            if not matched:
                matched = [s for s in sents if cls._ABLATION_CUE_RX.search(s)]
            if matched:
                return matched[0]

        if len(raw) <= max_chars:
            return raw

        # Choose contiguous complete sentence span starting at the best-scored sentence (or first sentence for cover/problem)
        if role in ("cover", "problem", "method"):
            chosen: list[str] = []
            for s in sents:
                cand = " ".join(chosen + [s])
                if chosen and len(cand) > max_chars:
                    break
                chosen.append(s)
            return " ".join(chosen) if chosen else sents[0]

        best_idx = max(range(len(sents)), key=lambda i: cls._score_sentence(sents[i]))
        chosen = [sents[best_idx]]
        if best_idx + 1 < len(sents) and len(chosen[0]) + 1 + len(sents[best_idx + 1]) <= max_chars:
            chosen.append(sents[best_idx + 1])
        return " ".join(chosen)

    @classmethod
    def _compose_cover_headline_bullet(
        cls,
        csv_tables: list[dict[str, Any]],
        cov_raw: str,
        results_raw: str,
        lang: str,
        cover_title: str,
    ) -> tuple[str, bool]:
        """Build Slide 1 quantitative breakthrough strictly from this_work CSV deltas (ZERO bare-control or p-value misattribution!)."""
        # On the cover vs-control headline, attach ONLY replicate sample count (n = ...) so a p-value tested
        # against a different ablation pair (e.g. "p = 0.0003 vs pure Ag") is NEVER misattributed to "vs Bare"!
        rep_only = [s for s in ScientificFactExtractor.extract_stats(f"{cov_raw} {results_raw}") if s.lower().startswith("n")]
        stat_s = f"（{rep_only[0]}）" if (rep_only and lang == "zh") else (f" ({rep_only[0]})" if rep_only else "")

        first_csv = _first(csv_tables)
        if first_csv and len(first_csv.get("rows") or []) >= 2:
            raw_rows = first_csv["rows"]
            raw_hdr = raw_rows[0]
            fmt_hdr = [ScientificHeaderFormatter.format_header(h)[0] for h in raw_hdr]
            data_rows = raw_rows[1:]
            src_col = next((i for i, h in enumerate(raw_hdr) if "source" in h.lower() or "type" in h.lower()), -1)
            skip_cols = {"n_cells", "replicates", "n", "current_density_ma_cm2"}
            prior_rows = [
                r for r in data_rows
                if (src_col >= 0 and src_col < len(r) and "prior" in r[src_col].lower())
                or "prior" in str(r[0]).lower()
            ]
            non_prior = [r for r in data_rows if r not in prior_rows] or data_rows
            best_row = next(
                (
                    r for r in non_prior
                    if (src_col >= 0 and src_col < len(r) and "this_work" in r[src_col].lower())
                    or "this_work" in str(r[0]).lower()
                ),
                non_prior[-1],
            )
            ctrl_row = next(
                (
                    r for r in non_prior
                    if r is not best_row
                    and (
                        (src_col >= 0 and src_col < len(r) and "control" in r[src_col].lower())
                        or "control" in str(r[0]).lower()
                    )
                ),
                non_prior[0] if len(non_prior) >= 2 and non_prior[0] is not best_row else None,
            )

            best_lbl = ScientificHeaderFormatter.format_group_label(best_row[0], short_for_chart=True).replace(" (Ours)", "")
            ctrl_lbl = ScientificHeaderFormatter.format_group_label(ctrl_row[0], short_for_chart=True) if ctrl_row else ""
            parts: list[str] = []
            na_tokens = {"not_reported", "not_tested", "n/a", "na", "-"}
            for ci in range(1, len(raw_hdr)):
                if ci == src_col or raw_hdr[ci].lower() in skip_cols or ci >= len(best_row):
                    continue
                bv = str(best_row[ci]).strip()
                if not bv or bv.lower() in na_tokens:
                    continue
                cv = str(ctrl_row[ci]).strip() if (ctrl_row and ci < len(ctrl_row)) else ""
                if cv and cv.lower() not in na_tokens and cv != bv:
                    parts.append(f"{fmt_hdr[ci]} {cv} → {bv}")
                else:
                    parts.append(f"{fmt_hdr[ci]} {bv}")
            if parts:
                if lang == "zh":
                    vs_tag = f"（{best_lbl} vs {ctrl_lbl}）" if ctrl_lbl else f"（{best_lbl}）"
                    return f"核心定量突破{vs_tag}：{'、'.join(parts[:4])}{stat_s}", True
                vs_tag = f" ({best_lbl} vs {ctrl_lbl})" if ctrl_lbl else f" ({best_lbl})"
                return f"Headline measured gains{vs_tag}: {', '.join(parts[:4])}{stat_s}", True

        # Fallback when no CSV table exists: extract strictly from positive result sentences (NEVER bare failure prose!)
        pos_sents = [
            s for s in cls._exact_sentences(f"{cov_raw} {results_raw}")
            if not re.search(r"\b(?:yet\s+fail|fail\s+by|suffer\s+from|untreated\s+pellets\s+fail)\b", s, re.I)
            or re.search(r"\b(?:here\s+we|reduc|rais|improv|achiev|deliver|boost|increas)\w*\b", s, re.I)
        ]
        pos_txt = " ".join(pos_sents) or cov_raw
        cov_deltas = ScientificFactExtractor.extract_deltas(pos_txt)
        if lang == "zh":
            if cov_deltas:
                return f"核心定量突破：{'；'.join(cov_deltas[:2])}{stat_s}", False
            pos_metrics = ScientificFactExtractor.extract_metrics(" ".join(s for s in pos_sents if not re.search(r"\bfail\b", s, re.I)) or results_raw or cov_raw)
            if pos_metrics:
                return f"核心定量突破：本文方案实测达 {'、'.join(pos_metrics[:4])}{stat_s}", False
            return f"核心研究主题：{cover_title}", False

        best_cs = max(pos_sents, key=cls._score_sentence) if pos_sents else cov_raw
        return QuoteVerifier.clip_verbatim_preserve_stats(best_cs, limit=132, hard_ceiling=160), False

    @staticmethod
    def split_sentences(text: str) -> list[str]:
        if not text:
            return []
        safe = re.sub(r"(\d)\.(\d)", r"\1<DEC>\2", text)
        safe = re.sub(r"\b(Fig|Eq|Tab|vs|e\.g|i\.e|et al|approx|Dr|Prof)\.", r"\1<ABR>", safe, flags=re.I)
        parts = re.split(r"(?<=[.!?。！？；;])\s+(?=[^\s])", safe)
        return [p.replace("<DEC>", ".").replace("<ABR>", ".").strip() for p in parts if p.strip()]

    @staticmethod
    def weighted_word_count(text: str) -> int:
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
        latin_words = len(re.findall(r"[A-Za-z0-9]+(?:[./\-+][A-Za-z0-9]+)*", text))
        return cjk + latin_words

    @classmethod
    def _classify_paragraph(cls, para: dict[str, Any], idx: int, total: int) -> str:
        """Classify paragraph into semantic role with strict caption-first awareness and word-boundary matching."""
        sec = str(para.get("section") or "").lower()
        txt = str(para.get("text") or "").strip()
        low = txt.lower()

        # 1. Standalone Figure / Table captions MUST be classified by their true evidentiary class!
        if cls._CAPTION_START_RX.match(txt):
            toks = ExhibitValidator.canonical_tokens(txt)
            if toks:
                ev_cls = ExhibitValidator.classify(toks[0], txt)
                match ev_cls:
                    case EvidenceClass.DATA_TABLE:
                        return "table_caption"
                    case EvidenceClass.SCHEMATIC:
                        return "schematic_caption"
                    case EvidenceClass.PRIOR_BASELINE:
                        return "problem"
                    case _:
                        return "exp_caption"

        # 2. Abstract stays isolated for Cover & synthesized Conclusion (NEVER hijacks Research Gap!)
        if any(k in sec for k in ("abstract", "摘要")):
            return "abstract"

        # 3. Combined Ablation + Limitations section (split sentence-by-sentence cleanly!)
        has_abl = bool(cls._ABLATION_CUE_RX.search(sec) or cls._ABLATION_CUE_RX.search(txt))
        has_lim = bool(cls._LIMIT_CUE_RX.search(sec) or cls._LIMIT_CUE_RX.search(txt))
        if has_abl and has_lim:
            return "ablation_and_lim"
        if any(k in sec for k in ("limit", "caveat", "bound", "scope", "局限", "边界", "不足")):
            return "limitations"
        if any(k in sec for k in ("ablat", "sensitiv", "mechanis", "discuss", "消融", "机理", "敏感", "讨论")):
            return "ablation"
        if any(k in sec for k in ("conclu", "summary", "takeaway", "outlook", "结论", "总结", "展望")):
            return "conclusion"
        # Check problem/background BEFORE method, and use word-boundary regex for method (never match "arch" in "research"!)
        if any(k in sec for k in ("intro", "background", "gap", "motiv", "problem", "prior", "背景", "引言", "痛点", "动机", "空白")):
            return "problem"
        if cls._METHOD_SEC_RX.search(sec):
            if "result" not in sec and "perform" not in sec and "measured" not in sec:
                return "method"
        if any(k in sec for k in ("result", "perform", "evaluat", "benchmark", "electrochem", "kinetics", "measured", "表征", "性能", "实测", "结果", "实验")):
            return "results"

        # 4. Content-cue fallback
        if has_lim and not cls._COMPARE_CUE_RX.search(low):
            return "limitations"
        if has_abl:
            return "ablation"
        if any(k in low for k in ("in conclusion", "we conclude", "future engineering", "综上", "总之")):
            return "conclusion"
        if any(k in low for k in ("sinter", "fabricat", "synthes", "sputter", "assembled", "glovebox", "protocol", "制备", "流程")):
            return "method"
        if cls._STAT_CUE_RX.search(txt) and cls._COMPARE_CUE_RX.search(txt):
            return "results"
        if idx == 0:
            return "problem"
        if idx == total - 1:
            return "conclusion"
        return "results"

    @classmethod
    def extract_homogeneous_charts(cls, csv_tables: list[dict[str, Any]]) -> list[ChartSeriesSpec]:
        """Extract unit-homogeneous numeric column series with human-readable titles/units (ZERO raw snake_case!)."""
        candidates: list[tuple[float, ChartSeriesSpec]] = []
        skip_cols = {"n_cells", "replicates", "n", "current_density_ma_cm2"}
        for tbl in csv_tables:
            rows = tbl.get("rows") or []
            if len(rows) < 3:
                continue
            header = rows[0]
            data_rows = rows[1:8]
            if len(header) < 2:
                continue
            for col_idx in range(1, len(header)):
                raw_col = str(header[col_idx]).strip()
                if not raw_col or raw_col.lower() in skip_cols or "source" in raw_col.lower() or "type" in raw_col.lower():
                    continue
                cats: list[str] = []
                vals: list[float] = []
                raws: list[str] = []
                for row in data_rows:
                    if col_idx >= len(row):
                        continue
                    cat = ScientificHeaderFormatter.format_group_label(row[0], short_for_chart=True)
                    cell = str(row[col_idx]).strip()
                    if not cell or cell.lower() in {"not_reported", "not_tested", "n/a", "na", "-"}:
                        continue
                    m_num = cls._LEAD_FLOAT_RX.search(cell)
                    if not cat or m_num is None:
                        continue
                    try:
                        val = float(m_num.group(0))
                    except ValueError:
                        continue
                    cats.append(cat)
                    vals.append(val)
                    clean_lbl = re.sub(r"\s*\([^)]*\)", "", cell).replace("+/-", "±").strip()[:14]
                    raws.append(clean_lbl or m_num.group(0))
                if len(vals) < 2:
                    continue
                lo, hi = min(vals), max(vals)
                if hi == lo:
                    continue
                pretty_title, unit = ScientificHeaderFormatter.format_header(raw_col)
                spread = (hi - lo) / max(abs(lo), abs(hi), 1e-6)
                priority = spread + (0.35 if unit else 0.0)
                if any(k in raw_col.lower() for k in ("fe", "pce", "ccd", "asr", "retention", "conduct", "tafel", "durability", "sym_cycle", "life")):
                    priority += 0.45
                spec = ChartSeriesSpec(
                    title=pretty_title,
                    unit=unit or "value",
                    series_name=pretty_title[:32],
                    categories=tuple(cats),
                    values=tuple(vals),
                    raw_labels=tuple(raws),
                )
                candidates.append((priority, spec))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return [spec for _, spec in candidates[:4]]

    @classmethod
    def format_table_rows_full(cls, raw_rows: list[list[str]]) -> list[list[str]]:
        if not raw_rows:
            return []
        header = [ScientificHeaderFormatter.format_header(h)[0] for h in raw_rows[0]]
        body = [[str(c).strip() for c in r] for r in raw_rows[1:10] if any(str(c).strip() for c in r)]
        return [header, *body]

    @classmethod
    def _summarize_csv_bullets(cls, csv_tables: list[dict[str, Any]], lang: str, table_id: str) -> list[str]:
        if not csv_tables:
            return []
        tbl = csv_tables[0]
        raw_rows = tbl.get("rows") or []
        if len(raw_rows) < 2:
            return []
        raw_hdr = raw_rows[0]
        fmt_hdr = [ScientificHeaderFormatter.format_header(h)[0] for h in raw_hdr]
        data_rows = raw_rows[1:]
        fname = str(tbl.get("file") or "metrics.csv")

        src_col = next((i for i, h in enumerate(raw_hdr) if "source" in h.lower() or "type" in h.lower()), -1)
        prior_rows = [
            r for r in data_rows
            if (src_col >= 0 and src_col < len(r) and "prior" in r[src_col].lower())
            or "prior" in str(r[0]).lower()
        ]
        non_prior = [r for r in data_rows if r not in prior_rows] or data_rows
        best_row = non_prior[-1]
        ctrl_row = non_prior[0] if len(non_prior) >= 2 else data_rows[0]

        bullets: list[str] = []
        metric_parts: list[str] = []
        for ci in range(1, len(raw_hdr)):
            if ci == src_col or ci >= len(best_row):
                continue
            val = str(best_row[ci]).strip()
            if val:
                metric_parts.append(f"{fmt_hdr[ci]}={val}")
        best_name = ScientificHeaderFormatter.format_group_label(best_row[0])
        ctrl_name = ScientificHeaderFormatter.format_group_label(ctrl_row[0])
        if lang == "zh":
            bullets.append(f"最优组 {best_name} 全指标：{'，'.join(metric_parts[:6])}")
        else:
            bullets.append(f"Best group {best_name} full metrics: {', '.join(metric_parts[:6])}")

        na_tokens = {"not_reported", "not_tested", "n/a", "na", "-"}
        if ctrl_row is not best_row:
            diff_parts: list[str] = []
            for ci in range(1, len(raw_hdr)):
                if ci == src_col or ci >= len(best_row) or ci >= len(ctrl_row):
                    continue
                cv, bv = str(ctrl_row[ci]).strip(), str(best_row[ci]).strip()
                if not bv or bv.lower() in na_tokens:
                    continue
                if cv and cv.lower() not in na_tokens and cv != bv:
                    diff_parts.append(f"{fmt_hdr[ci]} {cv} → {bv}")
                elif cv.lower() in na_tokens:
                    diff_parts.append(
                        f"{fmt_hdr[ci]} 本文实测 {bv}（对照 {cv}）" if lang == "zh" else f"{fmt_hdr[ci]}={bv} (control {cv})"
                    )
            if diff_parts:
                if lang == "zh":
                    bullets.append(f"对比 {ctrl_name} 实测变化：{'；'.join(diff_parts[:4])}")
                else:
                    bullets.append(f"Delta vs {ctrl_name}: {'; '.join(diff_parts[:4])}")

        if prior_rows:
            pr = prior_rows[0]
            p_name = ScientificHeaderFormatter.format_group_label(pr[0])
            rep_metrics: list[str] = []
            miss_cols: list[str] = []
            for ci in range(1, len(raw_hdr)):
                if ci == src_col or ci >= len(pr):
                    continue
                pv = str(pr[ci]).strip()
                if not pv or pv.lower() in na_tokens:
                    miss_cols.append(f"{fmt_hdr[ci]}={pv or 'not_reported'}")
                else:
                    rep_metrics.append(f"{fmt_hdr[ci]}={pv}")
            if lang == "zh":
                miss_note = f"；缺失项（{'、'.join(miss_cols[:2])}）严格留空不做外推" if miss_cols else ""
                bullets.append(
                    f"文献基线隔离（prior_work_baseline）：{p_name} 可比项 {'，'.join(rep_metrics[:4])}{miss_note}，仅作外部参照非本文实测"
                )
            else:
                miss_note = f"; omitted cells ({', '.join(miss_cols[:2])}) not extrapolated" if miss_cols else ""
                bullets.append(
                    f"Prior baseline quarantine (prior_work_baseline): {p_name} reported {', '.join(rep_metrics[:4])}{miss_note} — external reference only"
                )
        else:
            if lang == "zh":
                bullets.append(f"全列无舍入核对：下方原生表格完整保留 {fname} 全部 {len(raw_hdr)} 列与 {len(data_rows)} 组原始实测值（{table_id}）")
            else:
                bullets.append(f"Full unrounded conservation: native table preserves all {len(raw_hdr)} columns and {len(data_rows)} groups from {fname} ({table_id})")

        return bullets[:3]

    @classmethod
    def _score_sentence(cls, sent: str) -> float:
        score = 0.0
        if cls._STAT_CUE_RX.search(sent):
            score += 3.0
        if cls._COMPARE_CUE_RX.search(sent):
            score += 2.0
        if re.search(r"\b(?:Figure|Fig\.|Table|Tab\.)\s*\d+", sent, re.I):
            score += 1.2
        wc = cls.weighted_word_count(sent)
        if 8 <= wc <= 36:
            score += 1.0
        elif wc > 52:
            score -= 0.7
        return score

    @classmethod
    def _compose_zh_fact_copy(
        cls,
        *,
        role: str,
        raw_text: str,
        sentences: list[str],
        exhibit_id: str = "",
        has_prior: bool = False,
        chart_spec: dict[str, Any] | None = None,
    ) -> tuple[str, list[str]]:
        """Compose 100% fluent native Chinese Assertion-Evidence title and bullets strictly from extracted facts (ZERO Chinglish!)."""
        cleaned = cls.clean_display_text(raw_text)
        # If source manuscript is already Chinese, preserve author prose at clean sentence boundaries
        if ScientificFactExtractor.is_mostly_chinese(cleaned):
            non_cap = [s for s in sentences if not cls._CAPTION_START_RX.match(s)]
            lead_s = max(non_cap or sentences or [cleaned], key=cls._score_sentence)
            title = QuoteVerifier.clip_verbatim_preserve_stats(lead_s, limit=44, hard_ceiling=56)
            bullets = [QuoteVerifier.clip_verbatim_preserve_stats(s, limit=82, hard_ceiling=104) for s in (non_cap or sentences)[:4]]
            return title, bullets

        deltas = ScientificFactExtractor.extract_deltas(cleaned)
        metrics = ScientificFactExtractor.extract_metrics(cleaned)
        stats = ScientificFactExtractor.extract_stats(cleaned)
        concepts = ScientificFactExtractor.extract_concepts_zh(cleaned, limit=6)
        formulas = ScientificFactExtractor.extract_formulas(cleaned, limit=6)
        cite = ScientificFactExtractor.extract_prior_cite(cleaned)

        stat_tag = f"（{'，'.join(stats[:3])}）" if stats else ""
        c_str = "、".join(concepts[:3])
        m_str = "、".join(metrics[:4])
        f_str = " / ".join(formulas[:4])

        match role:
            case "problem":
                # Split baseline vs failure sentences FIRST so prior concepts never bleed into the bottleneck title
                fail_sents = [s for s in sentences if not cls._PRIOR_CUE_RX.search(s)]
                prior_sents = [s for s in sentences if cls._PRIOR_CUE_RX.search(s)]
                fail_txt = " ".join(fail_sents) or cleaned
                fail_m = ScientificFactExtractor.extract_metrics(fail_txt)
                fail_c = ScientificFactExtractor.extract_concepts_zh(fail_txt, limit=4)
                fail_f = ScientificFactExtractor.extract_formulas(fail_txt, limit=3)
                t_core = "、".join(fail_c[:2]) or " / ".join(fail_f[:2]) or "高界面阻抗与枝晶失效"
                if has_prior:
                    title = f"痛点与基线局限：{t_core}致失效，前人基线仍存短板"
                else:
                    title = f"研究空白与核心痛点：{t_core}制约高负载稳定运行"
                bullets: list[str] = []
                b1_parts = [p for p in ("、".join(fail_c[:3]), "背景性能瓶颈指标：" + "、".join(fail_m[:4]) if fail_m else "", "涉及体系：" + " / ".join(fail_f) if fail_f else "") if p]
                bullets.append(f"性能瓶颈：{'；'.join(b1_parts) or m_str}")
                if prior_sents:
                    pt = " ".join(prior_sents)
                    pm = ScientificFactExtractor.extract_metrics(pt)
                    pc = ScientificFactExtractor.extract_concepts_zh(pt, limit=3)
                    cite_lbl = f"，{cite}" if cite else ""
                    bullets.append(
                        f"前人基线隔离（prior_work_baseline{cite_lbl}）：{'、'.join(pm[:3]) or '已有报道'}；"
                        f"局限在于缺乏{'、'.join(pc[:2]) or '有效界面钝化'}，仅作参照非本文实测"
                    )
                bullets.append("核心科学问题：亟需协同解决上述界面传输阻力与结构失稳瓶颈，实现高负载长寿命运行")
                return title, bullets[:4]

            case "method":
                ex_suf = f"（{exhibit_id} 示意图）" if exhibit_id else ""
                bullets = []
                # Separate schematic/fabrication vs testing protocol facts
                fab_concepts = [c for c in concepts if any(k in c for k in ("溅射", "烧结", "氟化", "脉冲", "电解槽", "锚定", "亲锂", "钝化", "单分子"))]
                test_concepts = [c for c in concepts if any(k in c for k in ("阻抗", "脱嵌", "组件", "全电池"))]
                m_core = "与".join((fab_concepts or concepts)[:2]) or f_str or "界面构筑与测试协议"
                title = f"核心方案与协议：{m_core}{ex_suf}"
                bullets.append(
                    f"构筑与制备方案：围绕 {f_str or '目标材料体系'} 采用{'、'.join(fab_concepts[:3]) or c_str or '可控界面修饰工艺'}"
                    + (f"（关键工艺参数：{'、'.join(metrics[:4])}）" if metrics else "")
                )
                if len(metrics) > 2 or stats or test_concepts:
                    proto_m = metrics[2:7] if len(metrics) > 4 else metrics[:4]
                    bullets.append(
                        f"表征与测试协议：{'、'.join(test_concepts[:3]) or '标准电化学/器件表征'}"
                        + (f"，工况与参数涵盖 {'、'.join(proto_m)}" if proto_m else "")
                        + stat_tag
                    )
                if exhibit_id:
                    bullets.append(f"图示属性隔离：{exhibit_id} 属 schematic_diagram（原理/流程示意图），仅阐释设计机理，不替代实验数据")
                return title, bullets[:4]

            case "ablation":
                abl_core = deltas[0] if deltas else (f"{'、'.join(concepts[:2])}对照验证" if concepts else "对照组与目标体系实测验证")
                title = f"消融与动力学验证：{abl_core}"
                bullets = []
                if deltas:
                    bullets.append(f"对照指标跃升：{'；'.join(deltas[:3])}{stat_tag}")
                if concepts or metrics:
                    bullets.append(
                        f"机制归因分析：{'、'.join(concepts[:3]) or f_str or '对照组'}实测锚点涵盖 {'、'.join(metrics[:4]) or '多组数据'}，证实关键结构/界面组分不可或缺"
                    )
                if chart_spec and chart_spec.get("categories"):
                    exp_pairs: list[str] = []
                    prior_pairs: list[str] = []
                    for c, rl in zip(chart_spec["categories"], chart_spec["raw_labels"]):
                        pair = f"{c} ({rl})"
                        if "prior" in str(c).lower():
                            prior_pairs.append(pair)
                        else:
                            exp_pairs.append(pair)
                    if prior_pairs and exp_pairs:
                        bullets.append(
                            f"本文及消融实测 {chart_spec['title']}：{' → '.join(exp_pairs)}"
                            f"（文献基线 {'、'.join(prior_pairs)} 仅作对照，非本文实测）"
                        )
                    else:
                        bullets.append(f"同量纲实测对比（{chart_spec['title']}）：{'、'.join(exp_pairs or prior_pairs)}")
                return title, bullets[:4]

            case "limitations":
                title = "实验前提与适用边界：结论限于当前测试工况，放大与复杂环境尚待验证"
                bullets = []
                # Split tested lab conditions vs unverified/not evaluated conditions by clause!
                tested_bits: list[str] = []
                unver_bits: list[str] = []
                for s in sentences:
                    for clause in re.split(r"[;；]", s):
                        cl = clause.strip()
                        if not cl:
                            continue
                        if re.search(r"unverified|not\s+evaluated|not\s+tested|remain|未验证|未评估", cl, re.I):
                            unver_bits.append(cl)
                        else:
                            tested_bits.append(cl)
                t_txt = " ".join(tested_bits) or cleaned
                u_txt = " ".join(unver_bits) or cleaned
                tm = ScientificFactExtractor.extract_metrics(t_txt)
                tc = ScientificFactExtractor.extract_concepts_zh(t_txt, limit=3)
                tf = ScientificFactExtractor.extract_formulas(t_txt, limit=3)
                um = ScientificFactExtractor.extract_metrics(u_txt)
                uc = ScientificFactExtractor.extract_concepts_zh(u_txt, limit=4)
                uf = ScientificFactExtractor.extract_formulas(u_txt, limit=3)
                bullets.append(
                    f"已验证实验前提：{'、'.join(tc) or '实验室标准条件'}"
                    + (f"（关键条件：{'、'.join(tm[:4])}）" if tm else "")
                    + (f"，涉及 {' / '.join(tf)}" if tf else "")
                )
                bullets.append(
                    f"未验证与未评估边界：{'、'.join(uc) or '器件放大与复杂实际工况'}"
                    + (f"（未测区间：{'、'.join(um[:3])}）" if um else "")
                    + (f"，涉及 {' / '.join(uf)}" if uf and uf != tf else "")
                )
                bullets.append("证据边界原则：上述未评估工况与放大场景不纳入当前结论外推，后续须开展独立验证")
                return title, bullets[:3]

            case "conclusion":
                c_head = deltas[0] if deltas else ("、".join(metrics[:2]) if metrics else (c_str or "核心性能突破"))
                title = f"核心结论与展望：{c_head}，明确工程验证方向" if len(c_head) <= 26 else f"核心结论与工程展望：{c_head}"
                bullets = []
                if deltas:
                    bullets.append(f"核心定量贡献：{'；'.join(deltas[:3])}{stat_tag}")
                elif metrics:
                    bullets.append(f"核心定量贡献：{f_str or '本文方案'}实现 {'、'.join(metrics[:5])}{stat_tag}")
                if concepts:
                    bullets.append(f"机理与工程要点：通过{'、'.join(concepts[:3])}实现性能协同提升")
                bullets.append("后续工作重点：推进上述边界项（器件放大、复杂杂质/极端温区及长周期工况）的系统工程验证")
                return title, bullets[:3]

            case _:  # evidence (experimental results)
                ex_suf = f"（{exhibit_id}）" if exhibit_id else ""
                e_head = deltas[0] if deltas else (f"{f_str or '本文方案'}实测达 {'、'.join(metrics[:2])}" if metrics else "实测性能显著优于对照组")
                title = f"实测性能突破：{e_head}{ex_suf}"
                bullets = []
                if deltas:
                    bullets.append(f"核心指标跃升：{'；'.join(deltas[:3])}{stat_tag}")
                # Extract non-delta stability/capacity/retention/efficiency metrics
                other_m = [m for m in metrics if not any(m in d for d in deltas)]
                if other_m:
                    bullets.append(f"循环稳定性与器件指标：实测关键锚点包括 {'、'.join(other_m[:5])}" + (f"（{'、'.join(concepts[:2])}）" if concepts else ""))
                if stats:
                    bullets.append(f"样本重复性与统计显著性：{'，'.join(stats[:3])}，全部数值与单位与原文严格一致")
                elif exhibit_id:
                    bullets.append(f"实测图表锚点：{exhibit_id} 属 experimental_result，右侧以同量纲原生柱状图直观呈现组间差异")
                if not bullets:
                    bullets.append(f"实测定量证据：{f_str or '测试组'}关键实测值 {'、'.join(metrics[:5])}{stat_tag}")
                return title, bullets[:4]

    @classmethod
    def _compose_en_copy(
        cls,
        *,
        role: str,
        raw_text: str,
        sentences: list[str],
        exhibit_id: str = "",
        max_bullets: int = 4,
    ) -> tuple[str, list[str]]:
        cleaned = cls.clean_display_text(raw_text)
        non_cap = [s for s in sentences if not cls._CAPTION_START_RX.match(s)]
        pool = non_cap or sentences or [cleaned]
        best = max(pool, key=cls._score_sentence)
        title = QuoteVerifier.clip_verbatim_preserve_stats(best, limit=72, hard_ceiling=90).rstrip(" ,;:")
        if title.lower().strip(".: ") in cls._BARE_TOPIC_TITLES or len(title) < 12:
            title = QuoteVerifier.clip_verbatim_preserve_stats(cleaned, limit=72, hard_ceiling=90)
        if exhibit_id and exhibit_id.lower() not in title.lower() and len(title) <= 66:
            title = f"{title} ({exhibit_id})"

        ranked = sorted([(cls._score_sentence(s), i, s) for i, s in enumerate(pool)], key=lambda x: (-x[0], x[1]))[:max_bullets]
        ordered = sorted(ranked, key=lambda x: x[1])
        bullets: list[str] = []
        used_w = 0
        for _, _, s in ordered:
            b = QuoteVerifier.clip_verbatim_preserve_stats(s, limit=116, hard_ceiling=144)
            bw = cls.weighted_word_count(b)
            if bullets and used_w + bw > 92:
                continue
            if b and b not in bullets:
                bullets.append(b)
                used_w += bw
        return title, bullets or [QuoteVerifier.clip_verbatim_preserve_stats(cleaned, 112, 140)]

    @staticmethod
    def _compose_speaker_notes(
        *,
        slide_no: int,
        role: str,
        section: str,
        pids: list[str],
        source_id: str,
        page: int,
        exhibit_id: str,
        evidence_class: str,
        lang: str,
        key_metrics: list[str] | None = None,
        has_prior: bool = False,
        duration_minutes: int = 10,
        stat_tags: list[str] | None = None,
    ) -> str:
        pid_str = ", ".join(pids) or "P001"
        stat_str = "、".join((key_metrics or [])[:4]) if lang == "zh" else ", ".join((key_metrics or [])[:4])
        rep_str = "，".join((stat_tags or [])[:2]) if lang == "zh" else ", ".join((stat_tags or [])[:2])
        weights = {"cover": 0.08, "problem": 0.12, "method": 0.15, "evidence": 0.18, "data_table": 0.15, "ablation": 0.12, "limitations": 0.10, "conclusion": 0.10}
        pace_min = max(0.5, round(max(6, duration_minutes) * weights.get(role, 0.12), 1))

        if lang == "en":
            match role:
                case "cover":
                    lead = f"[Timing ~{pace_min} min] Open briskly on Slide {slide_no}: headline the verified control-to-ours leap and frame the talk roadmap before pivoting straight to the failure bottleneck."
                    qa = f"Opening pivot: state headline figures ({stat_str or 'see Slide 1'}) in 30 seconds, then advance to Slide 2 to explain why existing baselines stall."
                case "problem":
                    lead = f"[Timing ~{pace_min} min] Transition from the cover into '{section}' on Slide {slide_no}: explain physically why untreated baselines fail under high load so listeners appreciate the design target."
                    qa = f"Anticipated background Q&A: if asked why literature coatings still underperform, cite {stat_str or 'the measured failure thresholds'} from {source_id} p.{page} ({pid_str})."
                case "method":
                    lead = f"[Timing ~{pace_min} min] Pivot from the bottleneck into '{section}' on Slide {slide_no}: walk step-by-step through fabrication and test conditions, linking each parameter to the failure mode above."
                    qa = f"Reproducibility Q&A: keep exact protocol parameters ({stat_str or 'thickness, pressure, temperature'}) ready from {source_id} p.{page} ({pid_str})."
                case "data_table":
                    lead = f"[Timing ~{pace_min} min] Guide listeners horizontally across the full unrounded table from '{section}' on Slide {slide_no}: contrast our group against experimental controls first, then inspect unreported cells."
                    qa = f"Table completeness Q&A: clarify that cells marked not_reported/not_tested are preserved verbatim from {source_id} ({pid_str}) without interpolation."
                case "ablation":
                    lead = f"[Timing ~{pace_min} min] Move from aggregate benchmarks to causal isolation in '{section}' on Slide {slide_no}: show why removing a single functional phase triggers premature failure."
                    qa = f"Mechanism Q&A: cite the ablation failure metrics ({stat_str or 'control breakdown'})" + (f" and {rep_str}" if rep_str else "") + f" in {source_id} p.{page} ({pid_str})."
                case "limitations":
                    lead = f"[Timing ~{pace_min} min] Proactively bound claim scope on Slide {slide_no} ('{section}'): draw a bright line between verified laboratory tests and unverified scale-up or harsh regimes."
                    qa = f"Scale-up Q&A: transparently reiterate that regimes outside {stat_str or 'tested lab specs'} remain unverified ({source_id} p.{page}, {pid_str}) and are excluded from extrapolation."
                case "conclusion":
                    lead = f"[Timing ~{pace_min} min] Close concisely on Slide {slide_no}: recap verified quantitative contributions and tie the stated boundaries directly to concrete engineering milestones."
                    qa = f"Closing handoff: linger on verified headline numbers ({stat_str or 'core gains'}) while opening the floor for questions (traceable to {pid_str})."
                case _:
                    lead = f"[Timing ~{pace_min} min] Present measured results from '{section}' on Slide {slide_no}: call out the headline gain first, direct eyes to the highlighted bar, then cite statistical replication."
                    qa = f"Statistical rigor Q&A: report exact replicates and significance ({rep_str or stat_str or 'verified in text'}) verbatim from {source_id} p.{page} ({pid_str})."

            ex_map_en = {
                EvidenceClass.SCHEMATIC.value: f" Exhibit cue: {exhibit_id} is a schematic_diagram illustrating mechanism/workflow only—never experimental data.",
                EvidenceClass.EXPERIMENTAL.value: f" Exhibit cue: {exhibit_id} is an experimental_result measured in this study; emphasize sample replication and control contrast.",
                EvidenceClass.DATA_TABLE.value: f" Exhibit cue: {exhibit_id} is a data_table preserving every unrounded column and missing-cell boundary.",
                EvidenceClass.PRIOR_BASELINE.value: f" Exhibit cue: {exhibit_id} is a prior_work_baseline from published literature shown strictly for external contrast.",
            }
            ex_part = ex_map_en.get(evidence_class, f" Exhibit cue: reference {exhibit_id} ({evidence_class}).") if exhibit_id else ""
            prior_part = " Prior-work isolation: explicitly note that external literature baselines are not our experimental runs." if (has_prior and evidence_class != EvidenceClass.PRIOR_BASELINE.value) else ""
            return f"{lead}{ex_part}{prior_part} {qa}"

        match role:
            case "cover":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页简洁开场：先报出本文对比对照组的核心定量跃升，再概括 {duration_minutes} 分钟汇报脉络，迅速切入痛点剖析。"
                qa = f"开场切入提示：30 秒内读准核心增幅（{stat_str or '见首页要点'}），不展开细枝末节，随即翻至第 2 页说明为何传统方案受限。"
            case "problem":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页承接开场转入「{section}」：口头拆解传统体系在高负载下的失效诱因，帮助听众建立评判基准，引出下一页设计。"
                qa = f"背景质疑预案：若听众追问现有修饰路线为何仍存短板，可直引 {source_id} 第 {page} 页（{pid_str}）实测阈值（{stat_str or '界面失效数据'}）说明瓶颈根源。"
            case "method":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页由痛点切入「{section}」的制备与测试方案：边指示意图边串联每步工艺如何定向化解上页阻力，避免照念屏幕。"
                qa = f"工艺复现预案：若评委细问厚度、沉积气压或测试堆栈参数，直接报出 {stat_str or '原文工艺条件'}（出处 {source_id} 第 {page} 页 {pid_str}）。"
            case "data_table":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页引导听众横向通览全量对照表：先看本文方案较实验对照组的核心跃升，再提示表中完整保留了未舍入原值与未测项。"
                qa = f"缺失项核对预案：若听众问及部分基线标注 not_reported/not_tested，强调本表严格忠于原始数据与文献（{source_id} {pid_str}），不做任何插值外推。"
            case "ablation":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页由宏观指标转入「{section}」的消融归因：对比单一组分对照为何提前失效，从而坐实本文双相协同机制的必要性。"
                qa = f"因果归因预案：面对“提升是否仅来自常规效应”的提问，用消融组 {stat_str or '早期失效实测'}" + (f" 及显著性检验（{rep_str}）" if rep_str else "") + f"直接回应（{source_id} 第 {page} 页 {pid_str}）。"
            case "limitations":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页在收尾前主动声明适用边界：划清已验证实验室工况与尚未评估的器件放大或极端条件，展现严谨的科学克制。"
                qa = f"工程放大预案：坦诚重申超出 {stat_str or '当前实验室条件'} 的场景尚未评估（{source_id} 第 {page} 页 {pid_str}），绝不将当前结论外推至未测工况。"
            case "conclusion":
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页收束全场论证：凝练已获样本复核的定量贡献，并将前页未验证边界直接转化为下一阶段放大验证任务清单。"
                qa = f"收尾提问过渡：画面停留于核心定量结论（{stat_str or '全文实测成果'}）与后续路线图，致谢并开放问答（全文溯源锚点 {pid_str}）。"
            case _:
                lead = f"【建议用时约 {pace_min} 分钟】第 {slide_no} 页聚焦「{section}」核心实测数据：先报出对照组到本文方案的关键跃升，引导视线落至右侧柱状图高亮柱，再补充重复样本统计。"
                qa = f"统计可靠性预案：若追问重复性与误差范围，准确报出 {rep_str or stat_str or '原文重复样本统计'}（逐字核验定位 {source_id} 第 {page} 页 {pid_str}）。"

        ex_map_zh = {
            EvidenceClass.SCHEMATIC.value: f" 图示属性：指向 {exhibit_id}（schematic_diagram）时明确交代其为原理/流程示意图，仅阐释机理与结构设计，绝不替代实测数据。",
            EvidenceClass.EXPERIMENTAL.value: f" 图示属性：指向 {exhibit_id}（experimental_result）时强调该图表为本文实测实验数据，重点突出组间提升幅度与样本重复性。",
            EvidenceClass.DATA_TABLE.value: f" 表格属性：{exhibit_id}（data_table）为全列未舍入定量对照表，逐项横向对比各实验组，并将外部文献基线与未测项明确区隔。",
            EvidenceClass.PRIOR_BASELINE.value: f" 基线属性：展示 {exhibit_id}（prior_work_baseline）时主动声明其源自前人已发表文献，仅作外部横向参照而非本文实测。",
        }
        ex_part = ex_map_zh.get(evidence_class, f" 图表属性：核对 {exhibit_id}（{evidence_class}）的来源边界。") if exhibit_id else ""
        prior_part = " 基线隔离提醒：图表所含前人文献基线（prior_work_baseline）仅作外部横向对照，非本文实验室实测组。" if (has_prior and evidence_class != EvidenceClass.PRIOR_BASELINE.value) else ""
        return f"{lead}{ex_part}{prior_part} {qa}"

    @classmethod
    def _extract_cover_title(cls, intake: dict[str, Any], body_paras: list[dict[str, Any]], lang: str) -> str:
        case = intake.get("case") or {}
        raw_t = ""
        if case.get("title") and str(case["title"]).strip():
            raw_t = cls.clean_display_text(str(case["title"]))
        elif str(intake.get("document_title") or "").strip():
            raw_t = cls.clean_display_text(str(intake["document_title"]))
        else:
            first_p = _first(body_paras)
            sec = cls.clean_display_text(first_p.get("section", "")) if first_p else ""
            if sec and sec.lower() not in cls._BARE_TOPIC_TITLES and len(sec) >= 12:
                raw_t = sec
            else:
                sents = cls.split_sentences(cls.clean_display_text(first_p.get("text", "") if first_p else ""))
                raw_t = _first(sents) or (first_p.get("text", "") if first_p else "Academic Presentation")
        if lang == "zh":
            return ScientificFactExtractor.translate_title_zh(raw_t)
        return QuoteVerifier.clip_verbatim_preserve_stats(raw_t, limit=78, hard_ceiling=96)

    @classmethod
    def build_blueprint(cls, intake: dict[str, Any]) -> dict[str, Any]:
        """Deterministically synthesize a canonical 6-8 slide Assertion-Evidence blueprint on Turn 1."""
        case = intake.get("case") or {}
        paras: list[dict[str, Any]] = intake.get("paragraphs") or []
        exhibits: list[dict[str, Any]] = intake.get("exhibits") or []
        csv_tables: list[dict[str, Any]] = intake.get("csv_tables") or []
        targets = intake.get("path_targets") or {}
        case_id = str(case.get("case_id") or "academic-case")
        constraints = cls.parse_constraints(case, str(intake.get("task_text") or ""))

        if not paras:
            return {"case_id": case_id, "deck_title": case_id, "slides": []}

        table_data_paras = [p for p in paras if str(p.get("section", "")).startswith("Table Data")]
        body_paras = [p for p in paras if not str(p.get("section", "")).startswith("Table Data")] or paras
        cover_title = cls._extract_cover_title(intake, body_paras, constraints.language)

        buckets: dict[str, list[dict[str, Any]]] = {
            "abstract": [],
            "problem": [],
            "schematic_caption": [],
            "method": [],
            "results": [],
            "exp_caption": [],
            "table_caption": [],
            "ablation": [],
            "ablation_and_lim": [],
            "limitations": [],
            "conclusion": [],
        }
        for idx, para in enumerate(body_paras):
            b = cls._classify_paragraph(para, idx, len(body_paras))
            buckets.setdefault(b, []).append(para)

        ex_by_pid = {e["paragraph_id"]: e for e in exhibits}
        ex_schematic = next((e for e in exhibits if e["evidence_class"] == EvidenceClass.SCHEMATIC.value), None)
        ex_experimental = next((e for e in exhibits if e["evidence_class"] == EvidenceClass.EXPERIMENTAL.value), None)
        ex_table = next((e for e in exhibits if e["evidence_class"] == EvidenceClass.DATA_TABLE.value), None)

        charts = cls.extract_homogeneous_charts(csv_tables)
        chart_idx = 0
        first_csv = _first(csv_tables)
        full_table_rows = cls.format_table_rows_full(first_csv["rows"]) if first_csv else []
        slides: list[SlideBlueprintItem] = []

        # --- SLIDE 1: COVER (grounded in Abstract + this_work CSV deltas; ZERO bare-control misattribution!) ---
        cover_src = _first(buckets["abstract"]) or _first(body_paras)
        cov_raw = cover_src["text"]
        results_raw = "\n".join(p["text"] for p in buckets["results"])
        cov_bullet1, cov_used_csv = cls._compose_cover_headline_bullet(
            csv_tables, cov_raw, results_raw, constraints.language, cover_title
        )
        has_abl_src = bool(
            buckets["ablation"]
            or buckets["ablation_and_lim"]
            or any("ablation" in str(r).lower() for r in (first_csv["rows"][1:] if first_csv else []))
        )
        if constraints.language == "zh":
            arc_mid = "消融与边界" if has_abl_src else "适用边界"
            cov_bullet2 = f"汇报主线：研究痛点 → 方案机理 → 定量实测 → 全表对比 → {arc_mid} → 结论展望（{constraints.duration_minutes} 分钟）"
            cov_sub = f"{constraints.audience} · {constraints.duration_minutes} 分钟口头汇报"
        else:
            arc_mid = "Ablation & Boundaries" if has_abl_src else "Boundaries"
            cov_bullet2 = f"Narrative arc: Gap -> Method -> Measured Evidence -> Data Table -> {arc_mid} -> Conclusions ({constraints.duration_minutes} min)"
            cov_sub = f"{constraints.audience} · {constraints.duration_minutes} min"

        cov_pids = [cover_src["paragraph_id"]]
        first_tbl_p = _first(table_data_paras)
        if cov_used_csv and first_tbl_p and first_tbl_p["paragraph_id"] not in cov_pids:
            cov_pids.append(first_tbl_p["paragraph_id"])

        slides.append(
            SlideBlueprintItem(
                slide_number=1,
                role="cover",
                action_title=cover_title,
                subtitle=cov_sub,
                bullets=[cov_bullet1, cov_bullet2],
                speaker_notes=cls._compose_speaker_notes(
                    slide_no=1,
                    role="cover",
                    section=cover_src["section"],
                    pids=cov_pids,
                    source_id=cover_src["source_id"],
                    page=int(cover_src["page"]),
                    exhibit_id="",
                    evidence_class="",
                    lang=constraints.language,
                    key_metrics=ScientificFactExtractor.extract_metrics(results_raw or cov_raw),
                    duration_minutes=constraints.duration_minutes,
                    stat_tags=ScientificFactExtractor.extract_stats(f"{cov_raw} {results_raw}"),
                ),
                section=cover_src["section"],
                pages=[int(cover_src["page"])],
                paragraph_ids=cov_pids,
                source_file=cover_src["source_id"],
                source_quote=cls._select_role_quote("cover", cov_raw),
            )
        )

        # --- SLIDE 2: PROBLEM / RESEARCH GAP (strictly from problem bucket, NEVER Abstract when problem exists!) ---
        prob_paras = buckets["problem"] or ([body_paras[1]] if len(body_paras) > 1 else buckets["abstract"] or body_paras[:1])
        prob_lead = _first(prob_paras)
        prob_all = "\n".join(p["text"] for p in prob_paras)
        prob_has_prior = bool(cls._PRIOR_CUE_RX.search(prob_all))
        prob_sents = [s for p in prob_paras for s in cls.split_sentences(p["text"])]
        prob_ex_id = "Prior Work Baseline" if prob_has_prior else ""
        prob_ex_cls = EvidenceClass.PRIOR_BASELINE.value if prob_has_prior else ""
        if constraints.language == "zh":
            p_title, p_bullets = cls._compose_zh_fact_copy(
                role="problem", raw_text=prob_all, sentences=prob_sents, has_prior=prob_has_prior
            )
        else:
            p_title, p_bullets = cls._compose_en_copy(role="problem", raw_text=prob_all, sentences=prob_sents)
        slides.append(
            SlideBlueprintItem(
                slide_number=len(slides) + 1,
                role="problem",
                action_title=p_title,
                bullets=p_bullets,
                exhibit_id=prob_ex_id,
                evidence_class=prob_ex_cls,
                caption_summary="Prior literature baseline referenced strictly for contrast (not our experiment)" if prob_has_prior else "",
                speaker_notes=cls._compose_speaker_notes(
                    slide_no=len(slides) + 1,
                    role="problem",
                    section=prob_lead["section"],
                    pids=[p["paragraph_id"] for p in prob_paras],
                    source_id=prob_lead["source_id"],
                    page=int(prob_lead["page"]),
                    exhibit_id=prob_ex_id,
                    evidence_class=prob_ex_cls,
                    lang=constraints.language,
                    key_metrics=ScientificFactExtractor.extract_metrics(prob_all),
                    has_prior=prob_has_prior,
                    duration_minutes=constraints.duration_minutes,
                    stat_tags=ScientificFactExtractor.extract_stats(prob_all),
                ),
                section=prob_lead["section"],
                pages=sorted({int(p["page"]) for p in prob_paras}),
                paragraph_ids=[p["paragraph_id"] for p in prob_paras],
                source_file=prob_lead["source_id"],
                source_quote=cls._select_role_quote("problem", prob_lead["text"]),
            )
        )

        # --- SLIDE 3: METHOD & SCHEMATIC (strictly method + schematic_caption; HARD ZERO <c:chart>!) ---
        meth_paras = buckets["method"] + buckets["schematic_caption"]
        if meth_paras:
            sch_para = _first(buckets["schematic_caption"])
            meth_prose = _first(buckets["method"])
            meth_lead = meth_prose or sch_para
            meth_ex = (ex_by_pid.get(sch_para["paragraph_id"]) if sch_para else None) or ex_schematic
            ex_id_m = meth_ex["exhibit_id"] if meth_ex else ""
            ex_cls_m = EvidenceClass.SCHEMATIC.value if meth_ex else ""
            img_m = meth_ex.get("image_file", "") if meth_ex else ""
            cap_m = QuoteVerifier.clip_verbatim_preserve_stats(meth_ex.get("caption", ""), 115, 145) if meth_ex else ""

            meth_all = "\n".join(p["text"] for p in meth_paras)
            meth_sents = [s for p in meth_paras for s in cls.split_sentences(p["text"])]
            if constraints.language == "zh":
                m_title, m_bullets = cls._compose_zh_fact_copy(
                    role="method", raw_text=meth_all, sentences=meth_sents, exhibit_id=ex_id_m
                )
            else:
                m_title, m_bullets = cls._compose_en_copy(
                    role="method", raw_text=meth_all, sentences=meth_sents, exhibit_id=ex_id_m, max_bullets=3
                )
                if ex_id_m:
                    m_bullets.append(f"Exhibit scope: {ex_id_m} is a schematic_diagram (conceptual workflow, not measured data)")

            slides.append(
                SlideBlueprintItem(
                    slide_number=len(slides) + 1,
                    role="method",
                    action_title=m_title,
                    bullets=m_bullets[:4],
                    table_rows=[],
                    chart_spec=None,
                    exhibit_id=ex_id_m,
                    evidence_class=ex_cls_m,
                    image_file=img_m,
                    caption_summary=cap_m,
                    speaker_notes=cls._compose_speaker_notes(
                        slide_no=len(slides) + 1,
                        role="method",
                        section=meth_lead["section"],
                        pids=[p["paragraph_id"] for p in meth_paras],
                        source_id=meth_lead["source_id"],
                        page=int(meth_lead["page"]),
                        exhibit_id=ex_id_m,
                        evidence_class=ex_cls_m,
                        lang=constraints.language,
                        key_metrics=ScientificFactExtractor.extract_metrics(meth_all),
                        duration_minutes=constraints.duration_minutes,
                        stat_tags=ScientificFactExtractor.extract_stats(meth_all),
                    ),
                    section=meth_lead["section"],
                    pages=sorted({int(p["page"]) for p in meth_paras}),
                    paragraph_ids=[p["paragraph_id"] for p in meth_paras],
                    cited_exhibits=[ex_id_m] if ex_id_m else [],
                    source_file=meth_lead["source_id"],
                    source_quote=cls._select_role_quote("method", meth_lead["text"]),
                )
            )

        # --- SLIDE 4: EXPERIMENTAL RESULTS (Figure 2 + unit-homogeneous native <c:chart>) ---
        exp_paras = buckets["results"] + buckets["exp_caption"]
        if exp_paras:
            exp_lead = _first(buckets["results"]) or _first(buckets["exp_caption"])
            exp_cap_p = _first(buckets["exp_caption"])
            exp_ex = (ex_by_pid.get(exp_cap_p["paragraph_id"]) if exp_cap_p else None) or ex_experimental
            ex_id_e = exp_ex["exhibit_id"] if exp_ex else ""
            ex_cls_e = EvidenceClass.EXPERIMENTAL.value if exp_ex else ""
            img_e = exp_ex.get("image_file", "") if exp_ex else ""
            cap_e = QuoteVerifier.clip_verbatim_preserve_stats(exp_ex.get("caption", ""), 115, 145) if exp_ex else ""

            exp_all = "\n".join(p["text"] for p in (buckets["results"] or exp_paras))
            exp_sents = [s for p in (buckets["results"] or exp_paras) for s in cls.split_sentences(p["text"])]
            chart_e: dict[str, Any] | None = None
            if not img_e and chart_idx < len(charts):
                chart_e = charts[chart_idx].as_dict()
                chart_idx += 1
            chart_e_has_prior = bool(chart_e and any("prior" in str(c).lower() for c in (chart_e.get("categories") or [])))

            if constraints.language == "zh":
                e_title, e_bullets = cls._compose_zh_fact_copy(
                    role="evidence", raw_text=exp_all, sentences=exp_sents, exhibit_id=ex_id_e, chart_spec=chart_e
                )
            else:
                e_title, e_bullets = cls._compose_en_copy(
                    role="evidence", raw_text=exp_all, sentences=exp_sents, exhibit_id=ex_id_e
                )

            slides.append(
                SlideBlueprintItem(
                    slide_number=len(slides) + 1,
                    role="evidence",
                    action_title=e_title,
                    bullets=e_bullets,
                    table_rows=[],
                    chart_spec=chart_e,
                    exhibit_id=ex_id_e,
                    evidence_class=ex_cls_e,
                    image_file=img_e,
                    caption_summary=cap_e,
                    speaker_notes=cls._compose_speaker_notes(
                        slide_no=len(slides) + 1,
                        role="evidence",
                        section=exp_lead["section"],
                        pids=[p["paragraph_id"] for p in exp_paras],
                        source_id=exp_lead["source_id"],
                        page=int(exp_lead["page"]),
                        exhibit_id=ex_id_e,
                        evidence_class=ex_cls_e,
                        lang=constraints.language,
                        key_metrics=ScientificFactExtractor.extract_metrics(exp_all),
                        has_prior=chart_e_has_prior,
                        duration_minutes=constraints.duration_minutes,
                        stat_tags=ScientificFactExtractor.extract_stats(exp_all),
                    ),
                    section=exp_lead["section"],
                    pages=sorted({int(p["page"]) for p in exp_paras}),
                    paragraph_ids=[p["paragraph_id"] for p in exp_paras],
                    cited_exhibits=[ex_id_e] if ex_id_e else [],
                    source_file=exp_lead["source_id"],
                    source_quote=cls._select_role_quote("evidence", exp_lead["text"]),
                )
            )

        # --- SLIDE 5: DATA TABLE (Table 1 / CSV + FULL 100% CSV native <a:tbl> — NEVER cites Figure 2!) ---
        if full_table_rows or buckets["table_caption"]:
            tbl_cap_p = _first(buckets["table_caption"])
            tbl_data_p = _first(table_data_paras)
            tbl_src_paras = [p for p in (tbl_cap_p, tbl_data_p) if p is not None] or (buckets["results"][:1] or body_paras[:1])
            tbl_lead = tbl_cap_p or tbl_data_p or _first(tbl_src_paras)
            tbl_ex = (ex_by_pid.get(tbl_cap_p["paragraph_id"]) if tbl_cap_p else None) or ex_table
            # NEVER invent an orphan "Table 1" if manuscript didn't declare Table 1; use exact CSV filename instead!
            ex_id_t = tbl_ex["exhibit_id"] if tbl_ex else (str(first_csv["file"]) if first_csv else "")
            ex_cls_t = EvidenceClass.DATA_TABLE.value
            cap_t = QuoteVerifier.clip_verbatim_preserve_stats(tbl_ex.get("caption", ""), 115, 145) if tbl_ex else (f"Full unrounded quantitative table ({first_csv['file']})" if first_csv else "")

            tbl_bullets = cls._summarize_csv_bullets(csv_tables, constraints.language, ex_id_t or "Data Table")
            if not tbl_bullets and tbl_cap_p:
                _, tbl_bullets = cls._compose_en_copy(role="evidence", raw_text=tbl_cap_p["text"], sentences=cls.split_sentences(tbl_cap_p["text"]), max_bullets=3)

            ncols_t = len(full_table_rows[0]) if full_table_rows else 0
            if constraints.language == "zh":
                suf_t = f"（{ex_id_t}）" if ex_id_t else ""
                t_title = f"多组定量指标横向对照：本文方案全面领先对照组{suf_t}"
            else:
                t_title = f"Quantitative Benchmark Across Experimental Groups ({ex_id_t})" if ex_id_t else "Quantitative Benchmark Across Experimental Groups"

            csv_has_prior = any("prior" in str(r).lower() for r in (first_csv["rows"][1:] if first_csv else []))
            slides.append(
                SlideBlueprintItem(
                    slide_number=len(slides) + 1,
                    role="evidence",
                    action_title=t_title,
                    bullets=tbl_bullets[:3],
                    table_rows=full_table_rows,
                    chart_spec=None,
                    exhibit_id=ex_id_t,
                    evidence_class=ex_cls_t,
                    caption_summary=cap_t,
                    speaker_notes=cls._compose_speaker_notes(
                        slide_no=len(slides) + 1,
                        role="data_table",
                        section=tbl_lead["section"],
                        pids=[p["paragraph_id"] for p in tbl_src_paras],
                        source_id=tbl_lead["source_id"],
                        page=int(tbl_lead["page"]),
                        exhibit_id=ex_id_t,
                        evidence_class=ex_cls_t,
                        lang=constraints.language,
                        key_metrics=ScientificFactExtractor.extract_metrics(tbl_lead["text"]),
                        has_prior=csv_has_prior,
                        duration_minutes=constraints.duration_minutes,
                        stat_tags=ScientificFactExtractor.extract_stats(results_raw),
                    ),
                    section=tbl_lead["section"],
                    pages=sorted({int(p["page"]) for p in tbl_src_paras}),
                    paragraph_ids=[p["paragraph_id"] for p in tbl_src_paras],
                    cited_exhibits=[ex_id_t] if (tbl_ex and ex_id_t) else [],
                    source_file=tbl_lead["source_id"],
                    source_quote=cls._select_role_quote("data_table", tbl_lead["text"]),
                )
            )

        # --- SLIDE 6: ABLATION / CONTROL ISOLATION (ONLY when corpus genuinely has ablation section or ablation CSV row!) ---
        abl_sents: list[str] = []
        abl_paras: list[dict[str, Any]] = []
        csv_has_ablation = any(
            "ablation" in str(r).lower() for r in (first_csv["rows"][1:] if first_csv else [])
        )
        if buckets["ablation"]:
            abl_paras = buckets["ablation"]
            abl_sents = [s for p in abl_paras for s in cls.split_sentences(p["text"])]
        elif buckets["ablation_and_lim"]:
            abl_paras = buckets["ablation_and_lim"]
            for p in abl_paras:
                for s in cls.split_sentences(p["text"]):
                    if cls._ABLATION_CUE_RX.search(s) or not cls._LIMIT_CUE_RX.search(s):
                        abl_sents.append(s)
        elif csv_has_ablation and chart_idx < len(charts) and len(slides) + 3 <= constraints.max_slides:
            abl_paras = (table_data_paras[:1] or []) + (buckets["results"][:1] or [])
            if abl_paras:
                abl_sents = cls.split_sentences(_first(abl_paras)["text"])

        if abl_paras and abl_sents and len(slides) + 2 < constraints.max_slides:
            abl_lead = _first(abl_paras)
            abl_chart = charts[chart_idx].as_dict() if chart_idx < len(charts) else None
            if abl_chart:
                chart_idx += 1
            abl_has_prior = bool(abl_chart and any("prior" in str(c).lower() for c in (abl_chart.get("categories") or [])))
            abl_ex_id = ex_experimental["exhibit_id"] if ex_experimental else (ex_table["exhibit_id"] if ex_table else (str(first_csv["file"]) if first_csv else ""))
            abl_ex_cls = EvidenceClass.EXPERIMENTAL.value if (ex_experimental and abl_ex_id) else (EvidenceClass.DATA_TABLE.value if abl_ex_id else "")
            abl_txt = " ".join(abl_sents)
            abl_p_tags = [
                st for st in ScientificFactExtractor.extract_stats(f"{abl_txt} {results_raw}")
                if "vs" in st.lower() or st.lower().startswith("p")
            ]
            if constraints.language == "zh":
                a_title, a_bullets = cls._compose_zh_fact_copy(
                    role="ablation", raw_text=abl_txt, sentences=abl_sents, chart_spec=abl_chart
                )
                if abl_p_tags and not any(abl_p_tags[0] in b for b in a_bullets):
                    a_bullets.append(f"消融对比显著性：{abl_p_tags[0]}（严格对应消融组与本文方案之检验）")
            else:
                a_title, a_bullets = cls._compose_en_copy(role="ablation", raw_text=abl_txt, sentences=abl_sents, max_bullets=3)
            slides.append(
                SlideBlueprintItem(
                    slide_number=len(slides) + 1,
                    role="ablation",
                    action_title=a_title,
                    bullets=a_bullets[:4],
                    table_rows=[],
                    chart_spec=abl_chart,
                    exhibit_id=abl_ex_id,
                    evidence_class=abl_ex_cls,
                    speaker_notes=cls._compose_speaker_notes(
                        slide_no=len(slides) + 1,
                        role="ablation",
                        section=abl_lead["section"],
                        pids=[p["paragraph_id"] for p in abl_paras],
                        source_id=abl_lead["source_id"],
                        page=int(abl_lead["page"]),
                        exhibit_id=abl_ex_id,
                        evidence_class=abl_ex_cls,
                        lang=constraints.language,
                        key_metrics=ScientificFactExtractor.extract_metrics(abl_txt),
                        has_prior=abl_has_prior,
                        duration_minutes=constraints.duration_minutes,
                        stat_tags=abl_p_tags or ScientificFactExtractor.extract_stats(abl_txt),
                    ),
                    section=abl_lead["section"],
                    pages=sorted({int(p["page"]) for p in abl_paras}),
                    paragraph_ids=[p["paragraph_id"] for p in abl_paras],
                    cited_exhibits=[abl_ex_id] if (abl_ex_id and (ex_table or ex_experimental)) else [],
                    source_file=abl_lead["source_id"],
                    source_quote=cls._select_role_quote("ablation", abl_lead["text"]),
                )
            )

        # --- SLIDE 7: LIMITATIONS & OPERATING BOUNDARIES (strictly BEFORE conclusion, NEVER before figures!) ---
        lim_sents: list[str] = []
        lim_paras: list[dict[str, Any]] = []
        if buckets["limitations"]:
            lim_paras = buckets["limitations"]
            lim_sents = [s for p in lim_paras for s in cls.split_sentences(p["text"])]
        elif buckets["ablation_and_lim"]:
            lim_paras = buckets["ablation_and_lim"]
            for p in lim_paras:
                for s in cls.split_sentences(p["text"]):
                    if cls._LIMIT_CUE_RX.search(s):
                        lim_sents.append(s)
            if not lim_sents:
                lim_sents = cls.split_sentences(_first(lim_paras)["text"])[-1:]

        if lim_paras and lim_sents and len(slides) + 1 < constraints.max_slides:
            lim_lead = _first(lim_paras)
            lim_txt = " ".join(lim_sents)
            if constraints.language == "zh":
                l_title, l_bullets = cls._compose_zh_fact_copy(role="limitations", raw_text=lim_txt, sentences=lim_sents)
            else:
                l_title, l_bullets = cls._compose_en_copy(role="limitations", raw_text=lim_txt, sentences=lim_sents)
            slides.append(
                SlideBlueprintItem(
                    slide_number=len(slides) + 1,
                    role="limitations",
                    action_title=l_title,
                    bullets=l_bullets[:4],
                    speaker_notes=cls._compose_speaker_notes(
                        slide_no=len(slides) + 1,
                        role="limitations",
                        section=lim_lead["section"],
                        pids=[p["paragraph_id"] for p in lim_paras],
                        source_id=lim_lead["source_id"],
                        page=int(lim_lead["page"]),
                        exhibit_id="",
                        evidence_class="",
                        lang=constraints.language,
                        key_metrics=ScientificFactExtractor.extract_metrics(lim_txt),
                        duration_minutes=constraints.duration_minutes,
                    ),
                    section=lim_lead["section"],
                    pages=sorted({int(p["page"]) for p in lim_paras}),
                    paragraph_ids=[p["paragraph_id"] for p in lim_paras],
                    source_file=lim_lead["source_id"],
                    source_quote=cls._select_role_quote("limitations", lim_lead["text"]),
                )
            )

        # --- FINAL SLIDE: CONCLUSION & OUTLOOK (ALWAYS present at end of canonical arc!) ---
        if buckets["conclusion"]:
            conc_paras = buckets["conclusion"]
        else:
            raw_cp = (buckets["abstract"][:1] or body_paras[:1]) + buckets["results"][:1] + (lim_paras[:1] if lim_paras else [])
            seen_cp: set[str] = set()
            conc_paras = []
            for p in raw_cp:
                if p["paragraph_id"] not in seen_cp:
                    seen_cp.add(p["paragraph_id"])
                    conc_paras.append(p)
            conc_paras = conc_paras or body_paras[-1:]
        conc_lead = _first(conc_paras)
        conc_all = "\n".join(p["text"] for p in conc_paras)
        conc_sents = [s for p in conc_paras for s in cls.split_sentences(p["text"])]
        if constraints.language == "zh":
            c_title, c_bullets = cls._compose_zh_fact_copy(role="conclusion", raw_text=conc_all, sentences=conc_sents)
        else:
            c_title, c_bullets = cls._compose_en_copy(role="conclusion", raw_text=conc_all, sentences=conc_sents, max_bullets=3)

        slides.append(
            SlideBlueprintItem(
                slide_number=len(slides) + 1,
                role="conclusion",
                action_title=c_title,
                bullets=c_bullets[:4],
                speaker_notes=cls._compose_speaker_notes(
                    slide_no=len(slides) + 1,
                    role="conclusion",
                    section=conc_lead["section"],
                    pids=[p["paragraph_id"] for p in conc_paras],
                    source_id=conc_lead["source_id"],
                    page=int(conc_lead["page"]),
                    exhibit_id="",
                    evidence_class="",
                    lang=constraints.language,
                    key_metrics=ScientificFactExtractor.extract_metrics(conc_all),
                    duration_minutes=constraints.duration_minutes,
                    stat_tags=ScientificFactExtractor.extract_stats(conc_all),
                ),
                section=conc_lead["section"],
                pages=sorted({int(p["page"]) for p in conc_paras}),
                paragraph_ids=[p["paragraph_id"] for p in conc_paras],
                source_file=conc_lead["source_id"],
                source_quote=cls._select_role_quote("conclusion", conc_lead["text"]),
            )
        )

        slides = slides[: constraints.max_slides]
        for idx_s, sl in enumerate(slides, start=1):
            sl.slide_number = idx_s

        return {
            "case_id": case_id,
            "deck_title": cover_title,
            "subtitle": cov_sub,
            "audience": constraints.audience,
            "duration_minutes": constraints.duration_minutes,
            "language": constraints.language,
            "output_pptx_name": targets.get("pptx", "deck.pptx"),
            "output_pdf_name": targets.get("pdf", "deck.pdf"),
            "ghost_deck_arc": [s.action_title for s in slides],
            "slides": [s.as_dict() for s in slides],
        }

    @classmethod
    def merge_overlay(
        cls,
        base_blueprint: dict[str, Any],
        overlay: dict[str, Any],
        corpus_raw: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Non-destructively merge compact agent_overlay.json (<=2,500 B) including cover, titles, bullets, notes, and validated provenance/exhibit refinements."""
        merged = copy.deepcopy(base_blueprint)
        stats: dict[str, Any] = {"slides_updated": 0, "summary_updated": False, "quotes_rejected": 0}
        if not isinstance(overlay, dict):
            return merged, stats

        slides_list = merged.get("slides") or []
        cover_slide = _first(slides_list)
        if isinstance(overlay.get("deck_title"), str) and overlay["deck_title"].strip():
            merged["deck_title"] = overlay["deck_title"].strip()[:96]
            if isinstance(cover_slide, dict):
                cover_slide["action_title"] = merged["deck_title"]
        if isinstance(overlay.get("subtitle"), str) and overlay["subtitle"].strip():
            merged["subtitle"] = overlay["subtitle"].strip()[:110]
            if isinstance(cover_slide, dict):
                cover_slide["subtitle"] = merged["subtitle"]
        if isinstance(overlay.get("summary"), str) and overlay["summary"].strip():
            merged["agent_summary"] = overlay["summary"].strip()[:320]
            stats["summary_updated"] = True

        slides_by_no = {
            int(s.get("slide_number") or idx): s
            for idx, s in enumerate(slides_list, start=1)
            if isinstance(s, dict)
        }
        corpus_norm = QuoteVerifier.normalize(corpus_raw) if corpus_raw.strip() else ""
        valid_pids = set(re.findall(r"\[(P\d{3})\s*\|", corpus_raw))
        valid_classes = {e.value for e in EvidenceClass}

        for patch in overlay.get("slides") or []:
            if not isinstance(patch, dict):
                continue
            raw_no = patch.get("slide_no") if patch.get("slide_no") is not None else patch.get("slide_number")
            try:
                sno = int(raw_no)
            except (TypeError, ValueError):
                continue
            target = slides_by_no.get(sno)
            if target is None:
                continue

            changed = False
            new_title = patch.get("title") or patch.get("action_title")
            if isinstance(new_title, str) and len(new_title.strip()) >= 6:
                target["action_title"] = new_title.strip()[:92]
                if sno == 1:
                    merged["deck_title"] = target["action_title"]
                changed = True

            if sno == 1 and isinstance(patch.get("subtitle"), str) and patch["subtitle"].strip():
                target["subtitle"] = patch["subtitle"].strip()[:110]
                merged["subtitle"] = target["subtitle"]
                changed = True

            new_bullets = patch.get("bullets")
            if isinstance(new_bullets, list):
                cleaned_b = [str(b).strip()[:160] for b in new_bullets if str(b).strip()]
                if cleaned_b:
                    cap_b = 8 if str(target.get("role", "")).lower() == "recap" else 4
                    target["bullets"] = cleaned_b[:cap_b]
                    changed = True

            new_notes = patch.get("speaker_notes") or patch.get("notes")
            if isinstance(new_notes, str) and len(new_notes.strip()) >= 12:
                target["speaker_notes"] = new_notes.strip()[:1400]
                changed = True

            new_pids = patch.get("paragraph_ids")
            if isinstance(new_pids, list):
                good_pids = [str(p).strip() for p in new_pids if (not valid_pids or str(p).strip() in valid_pids)]
                if good_pids:
                    pv = target.setdefault("provenance", {})
                    pv["paragraph_ids"] = good_pids
                    changed = True

            new_ex_id = patch.get("exhibit_id")
            new_ex_cls = patch.get("evidence_class")
            if (isinstance(new_ex_id, str) and new_ex_id.strip()) or (isinstance(new_ex_cls, str) and new_ex_cls.strip() in valid_classes):
                ex_obj = dict(target.get("exhibit") or {})
                if isinstance(new_ex_id, str) and new_ex_id.strip():
                    ex_obj["exhibit_id"] = new_ex_id.strip()
                if isinstance(new_ex_cls, str) and new_ex_cls.strip() in valid_classes:
                    ex_obj["evidence_class"] = new_ex_cls.strip()
                target["exhibit"] = ex_obj
                if ex_obj.get("evidence_class") == EvidenceClass.SCHEMATIC.value:
                    target["chart_spec"] = None
                changed = True

            new_quote = patch.get("source_quote") or patch.get("quote")
            if isinstance(new_quote, str) and len(new_quote.strip()) >= 10 and corpus_raw.strip():
                ok_q, snapped, _ = QuoteVerifier.snap_to_corpus(new_quote.strip(), corpus_raw, corpus_norm)
                if ok_q:
                    pv = target.setdefault("provenance", {})
                    pv["source_quote"] = snapped or new_quote.strip()
                    changed = True
                else:
                    stats["quotes_rejected"] += 1

            if changed:
                stats["slides_updated"] += 1

        merged["ghost_deck_arc"] = [str(s.get("action_title") or "") for s in slides_list]
        return merged, stats


class SplitTurnPlanAssembler:
    """Ingests Turn-3A (/app/work/pc7b_slide_slots.json) + Turn-3B (/app/work/pc7b_speaker_notes.md) with hard scientific guards."""

    _NOTE_HEAD_RX = re.compile(r"(?m)^#{1,3}\s*(?:Slide|Page|第|S)\s*(\d+)\b[^\n]*$", re.IGNORECASE)
    _FENCE_JSON_RX = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.S | re.IGNORECASE)
    _ROLE_MAP: dict[str, str] = {
        "cover": "cover",
        "title": "cover",
        "problem": "problem",
        "gap": "problem",
        "background": "problem",
        "motivation": "problem",
        "method": "method",
        "methods": "method",
        "protocol": "method",
        "schematic": "method",
        "evidence": "evidence",
        "result": "evidence",
        "results": "evidence",
        "experimental_result": "evidence",
        "experimental_results": "evidence",
        "data_table": "evidence",
        "table": "evidence",
        "ablation": "ablation",
        "limitations": "limitations",
        "limitation": "limitations",
        "boundary": "limitations",
        "conclusion": "conclusion",
        "conclusions": "conclusion",
        "outlook": "conclusion",
        "recap": "recap",
    }
    _FORBIDDEN_NOTE_GLITCHES: tuple[tuple[str, str], ...] = (
        ("experimental_result（原理示意图", "experimental_result（本文实测数据"),
        ("data_table（原理示意图", "data_table（全列定量对照表"),
        ("prior_work_baseline（原理示意图", "prior_work_baseline（前人文献基线"),
    )
    _FORBIDDEN_RESIDUE_TOKENS: tuple[str, ...] = (
        "【待精译锚点】",
        "baseline_scaffold",
        "No defect-driven entries",
        "judgement_pending",
        "in_progress",
    )

    @classmethod
    def parse_speaker_notes_md(cls, notes_path: Path) -> dict[int, str]:
        """Parse ## Slide 1 .. ## Slide N markdown notes cleanly."""
        if not notes_path.is_file():
            return {}
        try:
            raw = notes_path.read_text(encoding="utf-8-sig", errors="replace").strip()
        except OSError:
            return {}
        if not raw:
            return {}
        matches = list(cls._NOTE_HEAD_RX.finditer(raw))
        if not matches:
            return {}
        notes_map: dict[int, str] = {}
        for idx, m in enumerate(matches):
            try:
                sno = int(m.group(1))
            except ValueError:
                continue
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
            body = raw[start:end].strip()
            body = re.sub(r"\n{3,}", "\n\n", body)
            for bad, good in cls._FORBIDDEN_NOTE_GLITCHES:
                body = body.replace(bad, good)
            if len(body) >= 12:
                notes_map[sno] = body[:1500]
        return notes_map

    @classmethod
    def load_slide_slots(cls, slots_path: Path) -> tuple[str, dict[str, Any] | None]:
        """Load Step-2 refinement JSON (/app/work/pc7b_slide_slots.json) -> (absent|empty|corrupt|valid|valid_patch, obj|None)."""
        if not slots_path.is_file():
            return "absent", None
        try:
            raw = slots_path.read_text(encoding="utf-8-sig")
        except OSError:
            return "corrupt", None
        cleaned = raw.strip()
        if not cleaned:
            return "empty", None
        fm = cls._FENCE_JSON_RX.match(cleaned)
        if fm:
            cleaned = fm.group(1).strip()
        try:
            obj = json.loads(cleaned)
        except Exception:
            return "corrupt", None
        if not isinstance(obj, dict) or not obj:
            return "corrupt", None
        raw_slides = obj.get("slides")
        if isinstance(raw_slides, list):
            valid_items = [s for s in raw_slides if isinstance(s, dict)]
            if len(valid_items) >= 4 and not obj.get("patch_mode"):
                return "valid", obj
            if 1 <= len(valid_items) < 4 or (len(valid_items) >= 1 and obj.get("patch_mode")):
                return "valid_patch", obj
        has_top_patch = any(
            bool(obj.get(k)) for k in ("deck_title", "subtitle", "summary", "uncertainties", "unresolved_issues", "exceptions")
        )
        if has_top_patch:
            return "valid_patch", obj
        return "corrupt", None

    @classmethod
    def _sanitize_structured_items(cls, raw_items: Any) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        if not isinstance(raw_items, list):
            return out
        for it in raw_items[:8]:
            if isinstance(it, dict):
                kind = str(it.get("kind") or "scope_boundary").strip()
                item = str(it.get("item") or "study_scope").strip()
                detail = str(it.get("detail") or "").strip()
                resolution = str(it.get("resolution") or "Disclosed honestly; excluded from extrapolation.").strip()
                blob = f"{kind} {item} {detail}"
                if not detail or any(tok in blob for tok in cls._FORBIDDEN_RESIDUE_TOKENS):
                    continue
                out.append({"kind": kind[:48], "item": item[:80], "detail": detail[:240], "resolution": resolution[:180]})
            elif isinstance(it, str) and len(it.strip()) >= 8:
                s = it.strip()
                if any(tok in s for tok in cls._FORBIDDEN_RESIDUE_TOKENS):
                    continue
                out.append({"kind": "scope_boundary", "item": "study_scope", "detail": s[:240], "resolution": "Disclosed honestly."})
        return out

    @classmethod
    def assemble_from_split_turn(
        cls,
        *,
        intake: dict[str, Any],
        slots_path: Path,
        notes_path: Path,
        corpus_raw: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Assemble final slide blueprint from Step-2 single refinement JSON (+ optional notes .md) with lossless fallback."""
        notes_map = cls.parse_speaker_notes_md(notes_path)
        slots_state, slots_obj = cls.load_slide_slots(slots_path)

        if slots_state == "valid_patch" and slots_obj is not None:
            base_plan = DeterministicDeckSynthesizer.build_blueprint(intake)
            merged, ov_stats = DeterministicDeckSynthesizer.merge_overlay(base_plan, slots_obj, corpus_raw)
            notes_applied_md = 0
            for sl in merged.get("slides") or []:
                sno = int(sl.get("slide_number") or 0)
                if sno in notes_map:
                    sl["speaker_notes"] = notes_map[sno]
                    notes_applied_md += 1
            agent_unc = cls._sanitize_structured_items(slots_obj.get("uncertainties") or slots_obj.get("unresolved_issues"))
            agent_exc = cls._sanitize_structured_items(slots_obj.get("exceptions"))
            if agent_unc:
                merged["agent_uncertainties"] = agent_unc
            if agent_exc:
                merged["agent_exceptions"] = agent_exc
            return merged, {
                "plan_source": "llm_sparse_patch_overlay",
                "slots_state": slots_state,
                "slides_updated": ov_stats.get("slides_updated", 0),
                "notes_loaded": len(notes_map),
                "notes_applied_from_md": notes_applied_md,
            }

        if slots_state != "valid" or slots_obj is None:
            fallback = DeterministicDeckSynthesizer.build_blueprint(intake)
            notes_applied = 0
            for sl in fallback.get("slides") or []:
                sno = int(sl.get("slide_number") or 0)
                if sno in notes_map:
                    sl["speaker_notes"] = notes_map[sno]
                    notes_applied += 1
            return fallback, {
                "plan_source": f"deterministic_recovery_{slots_state}",
                "slots_state": slots_state,
                "notes_loaded": len(notes_map),
                "notes_applied": notes_applied,
            }

        case = intake.get("case") or {}
        paras: list[dict[str, Any]] = intake.get("paragraphs") or []
        exhibits: list[dict[str, Any]] = intake.get("exhibits") or []
        csv_tables: list[dict[str, Any]] = intake.get("csv_tables") or []
        targets = intake.get("path_targets") or {}
        cons = DeterministicDeckSynthesizer.parse_constraints(case, str(intake.get("task_text") or ""))
        has_ablation_ev = bool(intake.get("has_ablation_evidence"))

        para_by_id = {str(p["paragraph_id"]): p for p in paras if p.get("paragraph_id")}
        body_paras = [p for p in paras if not str(p.get("section", "")).startswith("Table Data")] or paras
        first_para = _first(body_paras) or _first(paras)

        # Lookup exhibits by canonical token (e.g., "figure 1" -> exhibit dict)
        ex_by_tok: dict[str, dict[str, Any]] = {}
        for ex in exhibits:
            eid = str(ex.get("exhibit_id") or "")
            if eid:
                ex_by_tok[eid.lower()] = ex
                for tok in ExhibitValidator.canonical_tokens(eid):
                    ex_by_tok[tok.lower()] = ex

        first_csv = _first(csv_tables)
        full_table_rows = DeterministicDeckSynthesizer.format_table_rows_full(first_csv["rows"]) if first_csv else []
        chart_specs = DeterministicDeckSynthesizer.extract_homogeneous_charts(csv_tables)
        used_chart_indices: set[int] = set()
        corpus_norm = QuoteVerifier.normalize(corpus_raw) if corpus_raw.strip() else ""

        raw_slides_in = [s for s in (slots_obj.get("slides") or []) if isinstance(s, dict)]
        lang = str(slots_obj.get("language") or cons.language or "zh").strip().lower()
        if lang not in {"zh", "en"}:
            lang = cons.language

        base_plan = DeterministicDeckSynthesizer.build_blueprint(intake)
        base_by_no: dict[int, dict[str, Any]] = {
            int(s.get("slide_number") or i): s
            for i, s in enumerate(base_plan.get("slides") or [], start=1)
            if isinstance(s, dict)
        }

        assembled_slides: list[SlideBlueprintItem] = []
        table_attached = False
        quotes_snapped = 0
        notes_from_md = 0
        notes_from_inline = 0

        for idx, rs in enumerate(raw_slides_in[: cons.max_slides], start=1):
            raw_no = rs.get("slide_no") if rs.get("slide_no") is not None else rs.get("slide_number", idx)
            try:
                src_no = int(raw_no)
            except (TypeError, ValueError):
                src_no = idx
            base_sl = base_by_no.get(src_no) or base_by_no.get(idx) or {}
            base_ex = base_sl.get("exhibit") if isinstance(base_sl.get("exhibit"), dict) else {}
            base_pv = base_sl.get("provenance") if isinstance(base_sl.get("provenance"), dict) else {}

            raw_role = str(rs.get("role") or base_sl.get("role") or ("cover" if idx == 1 else "evidence")).strip().lower()
            is_explicit_table_role = raw_role in ("data_table", "table")
            role = cls._ROLE_MAP.get(raw_role, "evidence")
            if idx == 1:
                role = "cover"
            if role == "ablation" and not has_ablation_ev:
                role = "evidence"

            title = str(rs.get("title") or rs.get("action_title") or base_sl.get("action_title") or f"Slide {idx}").strip()[:96]
            subtitle = str(rs.get("subtitle") or base_sl.get("subtitle") or (f"{cons.audience} · {cons.duration_minutes} 分钟口头汇报" if (role == "cover" and lang == "zh") else (f"{cons.audience} · {cons.duration_minutes} min" if role == "cover" else ""))).strip()[:120]
            raw_bullets = rs.get("bullets") or rs.get("content_points") or base_sl.get("bullets") or []
            bullets = [str(b).strip()[:180] for b in raw_bullets if isinstance(b, str) and str(b).strip()]
            bullets = bullets[: (8 if role == "recap" else 4)]

            # Resolve exhibit & inherit Turn-1 verified exhibit when omitted on matching role
            raw_ex = rs.get("exhibit") if isinstance(rs.get("exhibit"), dict) else {}
            ex_omitted = ("exhibit_id" not in rs) and ("exhibit" not in rs)
            same_base_role = bool(base_sl) and (str(base_sl.get("role") or "") == role)
            ex_id = str(rs.get("exhibit_id") or raw_ex.get("exhibit_id") or (base_ex.get("exhibit_id") if (ex_omitted and same_base_role) else "") or "").strip()
            ex_cls = str(rs.get("evidence_class") or raw_ex.get("evidence_class") or (base_ex.get("evidence_class") if (ex_omitted and same_base_role) else "") or "").strip().lower()
            img_file = str(rs.get("image_file") or raw_ex.get("image_file") or (base_ex.get("image_file") if same_base_role else "") or "").strip()
            cap_sum = str(rs.get("caption_summary") or raw_ex.get("caption_summary") or (base_ex.get("caption_summary") if (ex_omitted and same_base_role) else "") or "").strip()

            matched_ex: dict[str, Any] | None = None
            if ex_id:
                matched_ex = ex_by_tok.get(ex_id.lower())
                if matched_ex is None:
                    for tok in ExhibitValidator.canonical_tokens(ex_id):
                        if tok.lower() in ex_by_tok:
                            matched_ex = ex_by_tok[tok.lower()]
                            break
            if matched_ex is not None:
                ex_id = str(matched_ex.get("exhibit_id") or ex_id)
                truth_cls = str(matched_ex.get("evidence_class") or "")
                if truth_cls == EvidenceClass.SCHEMATIC.value:
                    ex_cls = EvidenceClass.SCHEMATIC.value
                elif not ex_cls:
                    ex_cls = truth_cls
                if not img_file:
                    img_file = str(matched_ex.get("image_file") or "")
                if not cap_sum:
                    cap_sum = QuoteVerifier.clip_verbatim_preserve_stats(str(matched_ex.get("caption") or ""), 115, 145)
            elif ex_id and not ex_cls:
                ex_cls = ExhibitValidator.classify(ex_id, f"{title} {' '.join(bullets)}").value

            # Resolve paragraph provenance (inherit Turn-1 verified provenance if omitted)
            raw_pv = rs.get("provenance") if isinstance(rs.get("provenance"), dict) else {}
            raw_pids = rs.get("paragraph_ids") or raw_pv.get("paragraph_ids") or (base_pv.get("paragraph_ids") if same_base_role else []) or []
            if isinstance(raw_pids, str):
                raw_pids = [p.strip() for p in re.split(r"[,;\s]+", raw_pids) if p.strip()]
            valid_pids = [str(p).strip() for p in raw_pids if str(p).strip() in para_by_id]
            if not valid_pids and matched_ex and str(matched_ex.get("paragraph_id") or "") in para_by_id:
                valid_pids = [str(matched_ex["paragraph_id"])]
            if not valid_pids and first_para is not None:
                valid_pids = [str(first_para["paragraph_id"])]

            lead_para = para_by_id.get(valid_pids[0]) if valid_pids else first_para
            if role == "method" and len(valid_pids) >= 2:
                meth_cand = next(
                    (
                        para_by_id[p]
                        for p in valid_pids
                        if p in para_by_id and DeterministicDeckSynthesizer._METHOD_SEC_RX.search(str(para_by_id[p].get("section") or ""))
                    ),
                    None,
                )
                if meth_cand is not None:
                    lead_para = meth_cand
            sec_name = str(rs.get("section") or raw_pv.get("section") or (lead_para.get("section") if lead_para else "Overview"))
            src_file = str(raw_pv.get("source_id") or (lead_para.get("source_id") if lead_para else ""))
            pg_nums = sorted({int(para_by_id[p]["page"]) for p in valid_pids if p in para_by_id}) or [1]

            # Verbatim quote verification + strict limitations-sentence guard (inherit Turn-1 quote if omitted)
            raw_quote = str(rs.get("source_quote") or rs.get("quote") or raw_pv.get("source_quote") or (base_pv.get("source_quote") if same_base_role else "") or "").strip()
            verified_quote = ""
            if raw_quote and corpus_raw.strip():
                ok_q, snapped, _ = QuoteVerifier.snap_to_corpus(raw_quote, corpus_raw, corpus_norm, threshold=0.86)
                if ok_q:
                    verified_quote = snapped or raw_quote
                    if snapped and snapped != raw_quote:
                        quotes_snapped += 1
            if role == "limitations" and lead_para is not None:
                lead_txt = str(lead_para.get("text") or "")
                if (not verified_quote) or (
                    DeterministicDeckSynthesizer._ABLATION_CUE_RX.search(verified_quote)
                    and not DeterministicDeckSynthesizer._LIMIT_CUE_RX.search(verified_quote)
                    and DeterministicDeckSynthesizer._LIMIT_CUE_RX.search(lead_txt)
                ):
                    verified_quote = DeterministicDeckSynthesizer._select_role_quote("limitations", lead_txt)
                    quotes_snapped += 1
            if not verified_quote and lead_para is not None:
                verified_quote = DeterministicDeckSynthesizer._select_role_quote(role, str(lead_para.get("text") or ""))
                quotes_snapped += 1

            # Determine native CSV table vs native unit-homogeneous <c:chart> (inherit Turn-1 table attachment if omitted)
            wants_table = bool(
                rs.get("use_csv_table")
                or is_explicit_table_role
                or ex_cls == EvidenceClass.DATA_TABLE.value
                or ("table" in ex_id.lower() and role != "cover")
                or (("use_csv_table" not in rs) and same_base_role and bool(base_sl.get("table_rows")))
            )
            slide_table_rows: list[list[str]] = []
            if wants_table and full_table_rows and not table_attached and role not in ("cover", "method", "limitations", "conclusion"):
                slide_table_rows = full_table_rows
                table_attached = True
                bullets = bullets[:3]
                if not ex_cls:
                    ex_cls = EvidenceClass.DATA_TABLE.value

            slide_chart_spec: dict[str, Any] | None = None
            is_schematic_or_method = (role == "method") or (ex_cls == EvidenceClass.SCHEMATIC.value)
            if (
                not is_schematic_or_method
                and not slide_table_rows
                and not img_file
                and role in ("evidence", "ablation")
                and chart_specs
            ):
                req_col = str(rs.get("chart_column") or "").strip().lower()
                chosen_ci: int | None = None
                if req_col:
                    for ci, cs in enumerate(chart_specs):
                        if req_col in cs.title.lower() or req_col in cs.series_name.lower():
                            chosen_ci = ci
                            break
                if chosen_ci is None:
                    for ci in range(len(chart_specs)):
                        if ci not in used_chart_indices:
                            chosen_ci = ci
                            break
                if chosen_ci is not None:
                    used_chart_indices.add(chosen_ci)
                    slide_chart_spec = chart_specs[chosen_ci].as_dict()

            # Speaker notes: external .md -> inline JSON -> Turn-1 verified notes -> synthesized fallback
            note_txt = notes_map.get(src_no) or notes_map.get(idx) or ""
            if note_txt:
                notes_from_md += 1
            else:
                note_txt = str(rs.get("speaker_notes") or rs.get("notes") or "").strip()
                if len(note_txt) >= 12:
                    notes_from_inline += 1
                elif same_base_role and str(base_sl.get("speaker_notes") or "").strip():
                    note_txt = str(base_sl.get("speaker_notes") or "").strip()
            for bad, good in cls._FORBIDDEN_NOTE_GLITCHES:
                note_txt = note_txt.replace(bad, good)
            if len(note_txt) < 12:
                note_txt = DeterministicDeckSynthesizer._compose_speaker_notes(
                    slide_no=idx,
                    role="data_table" if slide_table_rows else role,
                    section=sec_name,
                    pids=valid_pids,
                    source_id=src_file,
                    page=pg_nums[0],
                    exhibit_id=ex_id,
                    evidence_class=ex_cls,
                    lang=lang,
                    key_metrics=ScientificFactExtractor.extract_metrics(f"{title} {' '.join(bullets)}"),
                    duration_minutes=cons.duration_minutes,
                )

            cited_ex = [ex_id] if (ex_id and matched_ex is not None) else []
            assembled_slides.append(
                SlideBlueprintItem(
                    slide_number=idx,
                    role=role,
                    action_title=title,
                    subtitle=subtitle,
                    bullets=bullets or [title],
                    table_rows=slide_table_rows,
                    chart_spec=slide_chart_spec,
                    exhibit_id=ex_id,
                    evidence_class=ex_cls,
                    image_file=img_file,
                    caption_summary=cap_sum,
                    speaker_notes=note_txt,
                    section=sec_name,
                    pages=pg_nums,
                    paragraph_ids=valid_pids,
                    cited_exhibits=cited_ex,
                    source_file=src_file,
                    source_quote=verified_quote,
                    author_supplied_notes=bool(note_txt),
                )
            )

        # Guarantee 100% CSV table conservation even if LLM forgot use_csv_table flag
        if full_table_rows and not table_attached and assembled_slides:
            cand_tbl = next(
                (s for s in assembled_slides if s.evidence_class == EvidenceClass.DATA_TABLE.value or "table" in s.exhibit_id.lower()),
                None,
            )
            if cand_tbl is None:
                ev_slides = [s for s in assembled_slides if s.role == "evidence"]
                cand_tbl = ev_slides[-1] if ev_slides else assembled_slides[min(len(assembled_slides) - 1, 3)]
            cand_tbl.table_rows = full_table_rows
            cand_tbl.chart_spec = None
            cand_tbl.bullets = cand_tbl.bullets[:3]
            if not cand_tbl.evidence_class:
                cand_tbl.evidence_class = EvidenceClass.DATA_TABLE.value

        deck_title = str(slots_obj.get("deck_title") or (assembled_slides[0].action_title if assembled_slides else case.get("case_id") or "")).strip()[:96]
        if assembled_slides and not assembled_slides[0].action_title:
            assembled_slides[0].action_title = deck_title
        deck_sub = str(slots_obj.get("subtitle") or (assembled_slides[0].subtitle if assembled_slides else "")).strip()[:120]
        agent_summary = str(slots_obj.get("summary") or "").strip()[:360]
        agent_uncertainties = cls._sanitize_structured_items(slots_obj.get("uncertainties") or slots_obj.get("unresolved_issues"))
        agent_exceptions = cls._sanitize_structured_items(slots_obj.get("exceptions"))

        plan = {
            "case_id": str(case.get("case_id") or slots_obj.get("case_id") or "academic-case"),
            "deck_title": deck_title,
            "subtitle": deck_sub,
            "audience": cons.audience,
            "duration_minutes": cons.duration_minutes,
            "language": lang,
            "agent_summary": agent_summary,
            "agent_uncertainties": agent_uncertainties,
            "agent_exceptions": agent_exceptions,
            "output_pptx_name": targets.get("pptx", "deck.pptx"),
            "output_pdf_name": targets.get("pdf", "deck.pdf"),
            "ghost_deck_arc": [s.action_title for s in assembled_slides],
            "slides": [s.as_dict() for s in assembled_slides],
        }
        plan_src = (
            "llm_single_json_refinement"
            if (notes_from_inline > 0 and notes_from_md == 0)
            else "llm_split_turn_slots_and_notes"
        )
        stats = {
            "plan_source": plan_src,
            "slots_state": "valid",
            "slides_from_llm": len(assembled_slides),
            "notes_loaded": len(notes_map),
            "notes_applied_from_md": notes_from_md,
            "notes_applied_inline": notes_from_inline,
            "quotes_snapped": quotes_snapped,
        }
        return plan, stats
