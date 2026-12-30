# 交付产物与结构化字段规格（Academic Deck Foundry v3）

本说明界定 `/app/work` 与 `/app/output` 下各结构化 JSON/Markdown 产物的字段规范；运行期全部契约键名、类型与状态枚举均以输入 `output_contract` 为最终权威。

## 1. `/app/output/result.json`（首轮 `run-all` 即完整落盘）

- **顶层约束**：`case_id` 原样回填；`output_contract` 声明的每个键直接位于根级并严格遵循 `path`/`string`/`array`/`object` 声明类型；同步保留完整伴生锚点根键（`compliance_checks`、`status_reason`、`summary`、`evidence`、`uncertainty`、`uncertainties`、`change_log`、`source`、`sources`、`metadata`、`quality`、`coverage`）；正常可读输入时 `status` 映射为契约正向状态（`answered`/`ok`/`success`），零命中异常数组保留 `[]`。
- **压缩体积分层**：
  - `path_object` 契约：minified UTF-8 JSON 严格 `<= 14,500 B`，根级前置 `compliance_checks` 及 `deck_title`/`audience`/`duration_minutes`/`language`/`slide_count` 等完整锚点根键，绝不词中截断要点或引文；
  - `flat_descriptor` / `envelope` 契约：minified UTF-8 JSON 严格 `<= 18,000 B`。

## 2. `/app/work/brief.md`（`<= 4,500 B`）与可选 `/app/work/agent_overlay.json`（`<= 2,500 B`）

首轮 `run-all` 写出紧凑简报 `/app/work/brief.md`（硬限 `<= 4,500 B`）及内部蓝图 `/app/work/turn1_blueprint.json`。若 Turn 3 需要润色，仅写出紧凑 `/app/work/agent_overlay.json`（`<= 2,500 B`）：

```json
{
  "summary": "一句凝练核心结论",
  "deck_title": "可选优化封面标题",
  "slides": [
    {
      "slide_no": 2,
      "title": "完整一句主张标题（<=44字）",
      "bullets": ["<=4条精炼短语，保留原数值与单位"],
      "speaker_notes": "非复读过渡语、强调点与 Q&A 备证"
    }
  ]
}
```

Turn 4 `finalize --autofix` 无损合入有效补丁并重编译/重算哈希；若 `agent_overlay.json` 缺失、为空或因截断损坏，则完整保留 Turn 1 产物并以退出码 `0` 结束。

## 3. 伴生核验文件（全部与最终 `deck.pptx` 同步同一 64 位 SHA-256）

| 文件路径 | 核心字段 |
|---|---|
| `/app/output/slide-evidence-map.json` | `case_id`、`deck_file{path,bytes,sha256}`、`page_count`、`pages[]{page,kind,title,paragraph_id,source_paragraph_ids,source_id,exhibit_id,evidence_class,quote,bullets,has_notes}` |
| `/app/output/slide-export-checks.json` | `deck{bytes,sha256}`、`ooxml_inheritance{template_inherited,placeholder_bound_shapes,bare_textbox_shapes,native_tables_count,native_charts_count,sld_sz_consistent,python_pptx_roundtrip}`、`geometry_and_readability`、`wcag_contrast`、`notes_isolation`、`render_verification`、`checks[C01..C11]`、`manual_confirmation{status:"pending_human_review",confirmed_by:null,confirmed_at:null}` |
| `/app/output/template-application.json` | 仅当输入含 `.pptx`/`.potx` 时落盘：`inherited`、`fallback_reason`、`source_template`、`deck{bytes,sha256,slide_size_emu,slide_masters}` |
| `/app/output/speaker-notes.md` | 仅收录逐页演讲讲稿、过渡逻辑与问答备证（不回显页面正文要点），对应 `notesSlideN.xml` |
| `/app/output/verify-report.json` | `--verify` 只读校验报告，核查契约键、锚点根键、体积上限、路径文件、逐字引文与 SHA-256 跨文件一致 |
