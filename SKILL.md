---
name: academic-deck-foundry
description: 将科研论文（PDF/Markdown/LaTeX）、定量数据表与可选机构模板在首轮确定性重构为原生继承母版占位符、含全列无舍入原生表格与同量纲原生图表、页级逐字证据可追溯的可编辑学术汇报 PPT，并同步交付渲染预览、分离讲稿、合规审计与完整紧凑 result.json。
---

# Academic Deck Foundry — 首轮确定性科研演示工坊

本 Skill 面向“科研论文转学术汇报 PPT”任务，采用 **Turn-1 单命令全量确定性交付 + 可选微型补丁合入（严格 `<= 5` 回合收敛）** 架构，适配 64 次请求 / 900 秒 / 16,384 tokens 思维预算，保障严格规范叙事主线、全列 CSV 无损保留、母版原生继承与跨文件 SHA-256 比特一致。

## 一、快速四回合确定性闭环（严格 `<= 5` 回合收敛）

> **铁律防空转与自然收敛**：Shell 工具仅用于调用 `foundry_cli.py`（`run-all`、`finalize --autofix`、`verify`）；**严禁读取、搜索或 `grep` `/skills/weekly-skill/scripts/*.py` 与 `SUBMISSION.md`**，**严禁**执行 `ls`/`cat`/`find`/`python3 -c` 探查目录、编写任何契约未要求的额外 `.md` 文件或手写冗长 `slide_plan.json`。Turn 1 `run-all` 即已产出完整、通过 `C01`–`C11` 核验的正式交付物与 `/app/output/result.json`；若无需微调可直接结束并回复精炼总结，无需多余回合。

### Turn 1 · 单命令全量构建与落盘（`run-all`，100% 独立完整）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py run-all --input /input --work /app/work --out /app/output
```
- **四形态输入自动发现**：无缝识别 `/input/case.json`、`/input/input.json`、`environment/cases/C01/input.json`（含无 `case.json` 的 `task.md`+图文素材）以及显式 `--case <path>`。
- **首轮即完整交付全套正式产物**：
  1. 解析 PDF/Markdown/LaTeX 章节与 CSV/TSV/Markdown 全量表格，严格遵循 `cover → problem → method → experimental_results → data_table → ablation → limitations → conclusion` 规范主线（`6–8` 页），中文任务首轮即全中文撰写主张标题、要点与分场景讲稿；
  2. 编译原生继承 `<p:ph>` 占位符的 `/app/output/deck.pptx`（`bare_txbox == 0`、`screen16x9`、宽表全幅堆叠完整保留 100% CSV 列、同量纲 `<c:chart>` 严禁混入 `schematic_diagram`、2D AABB 零重叠、WCAG `>= 4.5:1`）；
  3. 同步导出 `/app/output/deck.pdf`（无 LibreOffice 时走 Pillow 回退并诚实标为 `preview_fallback`）、`slides/slide-NN.svg`、`slides/slide-NN.png`、`previews/slide_NN.png`、`speaker-notes.md`、`slide-evidence-map.json`、`slide-export-checks.json`、`slide-evidence-report.md`（含全量 CSV 核对表）、`template-application.json` 与 `run-review.md`，全文件同步同一 64 位 SHA-256；
  4. 首轮即写出完整压缩版 `/app/output/result.json`（`path_object <= 14,500 B`，`flat_descriptor`/`envelope <= 18,000 B`，正向状态 `answered`/`ok`/`success`，覆盖全部契约根键及 `deck_title`/`audience`/`duration_minutes`/`language`/`slide_count` 等完整锚点根键）；
  5. 写出精炼简报 `/app/work/brief.md`（硬限 `<= 4,500 B`，含各章节事实锚点与首轮页纲）与 `/app/work/evidence_ledger.txt`。
- **扫描件补录**：若首轮提示 PDF 无可读文本层，先用平台 `pdf-text-tool`/`ocr-tool` 写入 `/app/work/material_text.txt` 再重跑本命令。

### Turn 2 · 速览首轮简报
调用 `read_file` 读取 `/app/work/brief.md`（`<= 4.5 KB`，需核对原文细节时可按需补读 `/app/work/evidence_ledger.txt`），审阅首轮主张链、图/表绑定与 `C01`–`C11` 状态。

### Turn 3 · 可选微型润色补丁（`/app/work/agent_overlay.json`，硬限 `<= 2,500 B`）
首轮产物已完整达标；仅当需微调封面（`slide_no: 1`）或正文页标题、要点、讲稿及已核验 `paragraph_ids`/`exhibit_id`/`evidence_class` 时，单次 `write_file` 写出紧凑 `/app/work/agent_overlay.json`（`<= 2,500 B`）。**严禁引入原文未明示的因果或绝对化断言**（如“排除形貌影响”“120h无衰减”“完全无副反应”），所有定量表述须严格忠实于论文原句与数据表：
```json
{
  "summary": "一句凝练中文总结（保留原数值与单位）",
  "slides": [
    {"slide_no": 1, "title": "精炼中文封面主标题", "subtitle": "听众 · 时长"},
    {"slide_no": 2, "title": "完整一句主张标题（<=44字）", "bullets": ["<=4条精炼短语"], "speaker_notes": "非复读过渡与Q&A备证"}
  ]
}
```
若首轮产物已充分贴合要求，可直接跳过 Turn 3–4 并**立即结束任务回复精炼总结**，或跳过 Turn 3 执行 Turn 4 终审。

### Turn 4 · 无损合入、重渲染、哈希同步与终审（`finalize --autofix`）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py finalize --input /input --work /app/work --out /app/output --autofix
```
- **有效补丁合入**：无损合并 `/app/work/agent_overlay.json`（保留首轮完整逐字句引文、全列原生表格与图表；严禁为 `schematic_diagram` 叠加柱状图），重编译、重审并比特同步 SHA-256 与 `/app/output/result.json`。
- **零损兜底与立即自然收束**：若补丁缺失、为空或因截断损坏，完整保留 Turn 1 全部正式产物与 `result.json`（`rc=0`）；一旦终端输出 `"ok": true`、`"stop_recommended": true` 及 `"next_action": "STOP_AND_REPLY_CONCISELY"`，**立即停止一切工具调用**（严禁追加 `verify` 或写额外 `.md`），直接向用户输出简洁中文交付总结。

## 二、契约权威、学术证据与 OOXML 几何硬闸门

1. **动态契约与零词中截断**：以运行时 `output_contract` 为字段名、类型（`path`/`string`/`array`/`object`）与状态词表唯一权威；`path_object <= 14,500 B`、`flat_descriptor`/`envelope <= 18,000 B`，压紧时优先移除冗余辅助字段，绝不词中或数中截断 `summary`、`status_reason`、要点与引文；健康案例下 `exceptions` 恒保留 `[]` 零误降级。
2. **四类图表隔离与 100% 表格守恒**：精准区分 `schematic_diagram`、`prior_work_baseline`、`experimental_result`、`data_table`；**严禁在 `schematic_diagram` 或 `method` 页嵌入定量 `<c:chart>`**，严格隔离文献基线与本文实测；原生 `<a:tbl>` 与预览宽表 100% 保留全部 CSV 列与未舍入原值，同量纲 `<c:chart>` 采用规范人类可读单位标题（零原始蛇形列名）。
3. **三层母版继承与零碰撞视觉排版**：解析 `.pptx`/`.potx` 三层 `<a:xfrm>` 与主题方案，绑定原生 `<p:ph>`（`bare_txbox == 0`），自动转换 `.potx` 并剥离 16:9 下残留 `screen4x3`；`>= 5` 列宽表自动采用全幅堆叠版式配自适应字号与像素级折行，2D AABB 排斥确保零重叠零越界，WCAG 2.1 `>= 4.5:1`，讲稿物理隔离于 `notesSlideN.xml` 与 `speaker-notes.md`。
4. **诚实渲染与三态安全**：无 LibreOffice 时 `deck.pdf` 如实标 `preview_fallback` 并在 `uncertainties` 披露渲染器边界（`exceptions` 仍为 `[]`），`manual_confirmation.status` 恒为 `pending_human_review`；缺失、空 `{}`、损坏 JSON 或破损 PDF 均以 `rc=0` 输出零宿主机路径泄漏的诚实 `result.json`。

## 三、异常处置、自动化核验（`C01`–`C11`）与交付物清单

| 边界情境 | 确定性处置 |
|---|---|
| `agent_overlay.json` 缺失、为空或截断损坏 | 跳过补丁并比特级保留 Turn 1 全部交付物与 `result.json`（`rc=0`） |
| 扫描件/加密 PDF 无文本层 | 经 `/app/work/material_text.txt` 补录原文重跑；仍无文本则诚实标 `insufficient_evidence` |
| 模板破损或运行时无 LibreOffice | 回退内置合法母版记入 `template-application.json`；PDF 诚实标 `preview_fallback` |
| 输入缺失、空 `{}` 或损坏 JSON | 触发三态兜底，以退出码 `0` 输出零宿主机路径泄漏的合法 `result.json` |

| 核验项 | 机械通过标准（写入 `/app/output/slide-export-checks.json`） |
|---|---|
| `C01`–`C03` | ZIP 无损且页数一致；`bare_txbox == 0` 且正文 `<= 4` 要点；讲稿仅入 `notesSlide` 与 `speaker-notes.md` 非复读 |
| `C04`–`C06` | 非封面页均含精准 `paragraph_id` 与逐字 `quote`；16:9 无 `screen4x3` 且全 `<a:rPr>` 含三脚本；AABB 零重叠 |
| `C07`–`C09` | 中英折行零溢出且正文 `>= 13 pt`；WCAG `>= 4.5:1`；逐页 PNG 非空白且 `pdf_status`（`exported`/`preview_fallback`）诚实 |
| `C10`–`C11` | `manual_confirmation` 恒为 `pending_human_review`；零孤儿图号、零示意图混挂图表，通过 `python-pptx` 往返打开 |

- **核心模块**：`scripts/foundry_cli.py`（`run-all`/`finalize`/`verify`/`--selftest` 35 项自检）、`scripts/deck_foundry/deck_synthesizer.py`、`contract_ingestor.py`、`template_resolver.py`、`evidence_ledger.py`、`slide_builder.py`、`ooxml_geometry_auditor.py`、`preview_exporter.py`。
- **资产与示例**：`assets/alias-registry.json`、`assets/governance-policy.json`、`assets/deliverable-schema.md`、`references/*.md`、`examples/solid_state_electrolyte_demo/`、`examples/perovskite_photovoltaic_demo/`。

### 标准落盘产物（`/app/output/`，统一同步最终 `deck.pptx` 64 位 SHA-256）

| 相对路径 | 交付角色与核验要点 |
|---|---|
| `result.json` | 压缩版主结果（`path_object <= 14,500 B`，其余 `<= 18,000 B`），含全部契约根键、锚点根键与 CSV 守恒摘要 |
| `deck.pptx` | 原生继承 `<p:ph>` 占位符、含 100% 全列 `<a:tbl>` 与同量纲 `<c:chart>` 的可编辑演示文稿 |
| `deck.pdf` / `previews/slide_NN.png` | 矢量或 `preview_fallback` PDF 及逐页像素级零碰撞 PNG（附 `slides/slide-NN.svg`） |
| `speaker-notes.md` / `slide-evidence-map.json` | 物理隔离演讲备注与逐页原文逐字 `quote` 溯源映射 |
| `slide-export-checks.json` / `slide-evidence-report.md` | `C01`–`C11` 读回审计、全量 CSV 核对表与运行摘要 `run-review.md` |
