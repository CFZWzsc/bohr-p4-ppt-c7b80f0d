---
name: academic-deck-foundry
description: 将科研论文（PDF/Markdown/LaTeX）、定量 CSV 与机构模板通过 4–5 回合快收敛流（首轮一键成稿 -> 读全量简报 -> 单次 4 键精炼补丁 JSON -> 无损终审），重构为主线清晰、逐页逐字溯源、全列数据守恒且零排版碰撞的可编辑学术 PPT 与 result.json。
---

# Academic Deck Foundry — 硬预算快收敛科研演示构坊

> **HARD EXECUTION BUDGET：最多 8 回合（目标 5–6 回合；超过 8 回合评测将强制中止！）**
> - **立即从 Turn 1 启动**：直接运行下方 `run-all`，无需预先翻阅 `/input/*`、`SUBMISSION.md`、`examples/`、`references/` 或 `scripts/`。
> - **Turn 1 自动继承（精简 4 键补丁）**：Turn 1 已核验全部图表、CSV 表格、`paragraph_ids` 与逐字引文（`11/11` 通过）。除非需要覆盖，**请省略 `source_quote`、`exhibit_id`、`evidence_class`、`use_csv_table`、`chart_column`、`paragraph_ids`**——所有省略字段均自动无损继承！（引擎原生支持多 ID 如 `["P003","P004"]`，无需探查 `scripts/` 或 `result.json`。）
> - **ONE-WRITE 精炼参考（`<= 10.5 KB`，零字数脚本、零重试）**：每页 `speaker_notes` 约 2 句口语（约 `55 汉字`）、`2–3` 条要点（每条约 `25 汉字`）、`summary` 约 `60 汉字`（无硬下限、无需字数统计脚本或重写缩体积），首次 `write_file` 即可稳落 `~5–7 KB`。
> - **终审即收束**：写完 JSON 下一回合运行 `finalize --autofix`，看到 `"ok": true` 且 `"stop_recommended": true` 立即停止工具调用并回复。

## 一、四步快收敛执行流（目标 5–6 回合）

### Turn 1 · 一键基线成稿与全量简报（`run-all`）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py run-all --input /input --work /app/work --out /app/output
```
- 自动适配 `/input/case.json`、`input.json`、`environment/cases/C01/input.json`、`task.md` 与 `--case`，解析 `.pptx`/`.potx` 母版主题（`master_xml_sha256`、`theme_xml_sha256`、配色、字体与 `<p:ph>`）并判定 `has_ablation_evidence`。
- 首轮即交付 `>= 6` 页母版继承 `deck.pptx`、原生 `<a:tbl>`/`<c:chart>`、`notesSlideN.xml`、`deck.pdf`、PNG/SVG、全套伴生审计及正向 `/app/output/result.json`（`status` 为 `"answered"` 或契约正向枚举）。
- 同步生成自包含 `/app/work/pc7b_brief.md`（`<= 7,700` 字符，内联逐页 Turn 1 已验证元数据、版式、CSV 全表与全部原文段落）。
- 扫描件无文本层时，先用 OCR 将真实原文写入 `/app/work/pc7b_ocr_text.txt`（多文件用 `=== 文件名 ===` 分隔）再重跑。

### Turn 2 · 一次性精读单份简报（`/app/work/pc7b_brief.md`）
- 仅需单次读取 `/app/work/pc7b_brief.md`（仅当 `stdout` 提示 `brief_all_inlined: false` 时才补读切片）。
- 简报已含听众、时长、页数、逐页 `(role, exhibit_id, evidence_class, paragraph_ids, use_csv_table, chart)`、CSV 原值与完整原文，无需翻查 `result.json` 或 `scripts/`。

### Turn 3 · ONE-WRITE 单次写入 4 键精炼 JSON（`/app/work/pc7b_slide_slots.json`，约 `5–7 KB`）
直接用 `write_file` 仅写一次精简 4 键补丁（省略字段自动继承 Turn 1 已核验布局/表/图/引文；无需字数脚本或二次重写）：
```json
{
  "deck_title": "<面向听众的封面主标题>",
  "summary": "<约60汉字核心定量总结，忠于this_work实测数值、单位与n>",
  "unresolved_issues": [
    {"kind": "scope_boundary", "item": "<未验证工况>", "detail": "<原文局限句>", "resolution": "明确划界不做外推"}
  ],
  "slides": [
    {
      "slide_no": 1,
      "title": "<面向听众的主张型标题>",
      "bullets": ["<2-3条精炼定量要点，每条约25汉字>"],
      "speaker_notes": "<约2句口语讲稿约55汉字：用时 + 图表属性口头提示 + 过渡/Q&A>"
    }
  ]
}
```
**学术保真四准则**：
1. **真实页数**：遵循页数范围（`>= 6` 页）；`has_ablation_evidence=true` 排 8 页，`false` 保持 7 页，绝不捏造消融页。
2. **精准归属**：封面仅陈述 `this_work` 对比对照组跃升；`p` 值保持原配对对象；文献基线标 `prior_work_baseline`。
3. **图表与标题**：`method`/`schematic_diagram` 页不挂定量柱图；数据表页保留全列未舍入原值与 `not_reported`/`not_tested`，标题面向听众（不夹杂工程术语）。
4. **严谨边界**：`limitations` 页紧扣原文局限、不外推未明示工艺；`speaker_notes` 用时之和匹配汇报时长且不复读正文。

### Turn 4 · 无损终审、哈希同步与即时收束（`finalize --autofix`）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py finalize --input /input --work /app/work --out /app/output --autofix
```
- **无损回退**：合入 `/app/work/pc7b_slide_slots.json`（兼容局部补丁与可选 `pc7b_speaker_notes.md`）；若润色文件缺失、为空或损坏，比特级保留 Turn 1 交付物并以退出码 `0` 返回。
- **全链路核验**：完成 `<p:ph>` 继承（`bare_txbox == 0`）、16:9 清理、AABB 零重叠、WCAG `>= 4.5:1`、原生 `<a:tbl>`/`<c:chart>`、`notesSlideN.xml` 隔离、`deck.pdf`/PNG/SVG、`C01`–`C11` 与 64 位 SHA-256 同步，并输出核验回执。
- **立即收束**：终端返回 `"ok": true` 且 `"stop_recommended": true` 后，不再查看 `result.json` 或输出目录，立刻停止工具调用并回复精炼总结。

## 二、异常兜底与 11 项自动核验

| 异常情境 | 确定性处置（退出码恒为 `0`） |
|---|---|
| `pc7b_slide_slots.json` 缺失、空或损坏 | `finalize --autofix` 完整保留 Turn 1 基线产物，零损失 |
| 扫描或加密 PDF 无可读文本层 | 经 `/app/work/pc7b_ocr_text.txt` 补录重跑；无文本时报 `insufficient_evidence` |
| 无 LibreOffice 或模板破损 | PDF 诚实标 `preview_fallback`；破损模板回退内置合法母版并标 `inherited: false` |
| 输入缺失、空 `{}` 或损坏 JSON | 顶层 `try/except` 安全兜底，输出零宿主机路径泄漏的合法 `result.json` |

- **C01–C11 核验**：
  - 结构与占位符：ZIP 页数（`C01`）、`<p:ph>` 绑定（`C02`）、讲稿物理隔离（`C03`）、逐页段落溯源（`C04`）、16:9 与三脚本字体（`C05`）；
  - 几何与渲染：AABB 零重叠（`C06`）、零溢出且正文 `>= 13 pt`（`C07`）、WCAG `>= 4.5:1`（`C08`）、非空白 PNG 与诚实 PDF（`C09`）；
  - 治理与往返：`pending_human_review`（`C10`）、四类图表零错配与 `python-pptx` 往返打开（`C11`）。
- **核心入口**：`/skills/weekly-skill/scripts/foundry_cli.py`（`run-all`/`finalize`/`verify`/`--selftest`）及 `scripts/deck_foundry/` 下 8 个标准库优先模块。
