# 交付产物与结构化字段规格（Academic Deck Foundry）

本说明界定 `/app/work` 与 `/app/output` 下各结构化 JSON/Markdown 产物的字段规范，所有字段名在运行期均以 `/input/case.json -> output_contract` 为最终权威。

## 1. `/app/output/result.json`

- **顶层约束**：`case_id` 原样回填；`output_contract` 声明的每个键必须直接位于根级（禁止包裹在子对象下）；正常可读输入时 `status` 映射为契约认可的正向状态（如 `answered` / `ok` / `success`），绝不因零命中异常空数组 `[]` 降级为 `partial`。
- **体积分层**：
  - `path_object` 契约（含 `{"type":"path","value":"..."}`）：`< 7,400 B`，且在顶层前置 `compliance_checks`（含最终 `deck_sha256`、`checks_passed/checks_total` 与 `manual_confirmation`）；
  - `flat_descriptor` / `envelope` 契约：`<= 18,000 B`，无损保留全部契约根键与原文逐字 `quote`。

## 2. `/app/work/slide_plan.json`

```json
{
  "case_id": "原样案例标识",
  "deck_title": "汇报总标题",
  "subtitle": "听众与时长",
  "output_pptx_name": "deck.pptx",
  "output_pdf_name": "deck.pdf",
  "ghost_deck_arc": ["第1页完整主张", "第2页完整主张"],
  "slides": [
    {
      "slide_number": 2,
      "role": "problem | method | evidence | ablation | limitations | conclusion",
      "action_title": "完整一句主张（<=48字，不得为‘方法/结果’标签）",
      "bullets": ["<=4条短语要点，保留原数值与单位"],
      "table_rows": [["指标", "对照组", "本文方案"]],
      "exhibit": {
        "exhibit_id": "Figure 2",
        "evidence_class": "schematic_diagram | experimental_result | data_table | prior_work_baseline",
        "image_file": "可选提取图文件名",
        "caption_summary": "原图注要点"
      },
      "speaker_notes": "非复读过渡语、强调点与 Q&A 备证（仅入备注视图）",
      "provenance": {
        "section": "章节名",
        "pages": [2],
        "paragraph_ids": ["P004"],
        "cited_exhibits": ["Figure 2"],
        "source_id": "paper.pdf",
        "source_quote": "来自 evidence_ledger.txt 的连续原文逐字片段（完整保留统计量，不加省略号）"
      }
    }
  ]
}
```

## 3. 伴生核验文件（全部与 `deck.pptx` 同步 SHA-256）

| 文件路径 | 核心字段 |
|---|---|
| `/app/output/slide-evidence-map.json` | `case_id`、`deck_file{path,bytes,sha256}`、`page_count`、`pages[]{page,kind,title,paragraph_id,source_paragraph_ids,source_id,exhibit_id,evidence_class,quote,bullets,has_notes}` |
| `/app/output/slide-export-checks.json` | `deck{bytes,sha256}`、`ooxml_inheritance{template_inherited,placeholder_bound_shapes,bare_textbox_shapes,sld_sz_consistent,python_pptx_roundtrip}`、`geometry_and_readability`、`wcag_contrast`、`notes_isolation`、`render_verification`、`checks[C01..C11]`、`manual_confirmation{status:"pending_human_review",confirmed_by:null,confirmed_at:null}` |
| `/app/output/template-application.json` | 仅当输入含 `.pptx`/`.potx` 时落盘：`inherited`、`fallback_reason`、`source_template`、`deck{bytes,sha256,slide_size_emu,slide_masters}` |
| `/app/output/speaker-notes.md` | 仅收录逐页演讲讲稿、过渡逻辑与问答备证（不回显页面正文要点），对应 `notesSlideN.xml` |
| `/app/output/verify-report.json` | `--verify` 只读校验报告，含契约键、体积上限、路径文件、逐字引文与 SHA-256 跨文件一致性 |
