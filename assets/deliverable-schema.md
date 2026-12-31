# 交付产物与结构化字段规格（Academic Deck Foundry v4.5）

本说明界定 `/app/work/pc7b_*` 与 `/app/output` 下各结构化 JSON/Markdown 产物的字段规范；运行期全部契约键名、类型与状态枚举均以输入 `output_contract` 为最终权威。

## 1. `/app/output/result.json`（Step 1 `run-all` 即达正向终态 -> Step 3 `finalize --autofix` 无损刷新）

- **顶层约束**：`case_id` 原样回填；`output_contract` 声明的每个键直接位于根级并严格遵循 `path`/`string`/`array`/`object` 声明类型；同步保留完整伴生锚点根键（`compliance_checks`、`status_reason`、`summary`、`evidence`、`uncertainty`、`uncertainties`、`change_log`、`source`、`sources`、`metadata`、`quality`、`coverage`）；全部紧凑标量/路径/异常/不确定性/`compliance_checks`/`render_and_version_log` 根键均前置在字符 `0..2,500` 内。
- **体积分层**：
  - `path_object` 契约：minified UTF-8 JSON 严格 `<= 14,500 B`，绝不词中截断要点或引文；
  - `flat_descriptor` / `envelope` 契约：minified UTF-8 JSON 严格 `<= 18,000 B`。

## 2. 三步工作区产物（`/app/work/pc7b_*`）

| 路径 | 阶段与大小限制 | 作用 |
|---|---|---|
| `/app/work/pc7b_master_spec.json` | Step 1 (`run-all`) | 完整母版/主题 SHA-256、占位符槽位、CSV、图表分类与消融检测结果 |
| `/app/work/pc7b_brief.md` | Step 1 (`<= 6,800 B`) | 紧凑简报（基线页纲、版式映射、`role` 别名、契约键、CSV 表、内联原文段落与单文件精炼格式） |
| `/app/work/pc7b_chunk_01.md` | Step 1 (`<= 6,000 B`/片) | 带 `P001..P0NN` 精确段落编号的原文切片 |
| `/app/work/pc7b_evidence_ledger.txt` | Step 1 (`run-all`) | 逐行编号原文账本，供逐字引文校验 |
| `/app/work/pc7b_slide_slots.json` | Step 2 (`<= 8,500 B`) | 单文件精炼 JSON（页级主张标题、要点、图表分类、CSV 绑定、逐字引文、不确定性与内嵌 `speaker_notes`；亦兼容局部补丁） |
| `/app/work/pc7b_run_state.json` | Step 1 / Step 3 | 阶段状态与最终 SHA-256 追踪记录 |

## 3. 伴生核验文件（全部与最终 `deck.pptx` 同步同一 64 位 SHA-256）

| 文件路径 | 核心字段 |
|---|---|
| `/app/output/slide-evidence-map.json` | `case_id`、`deck_file{path,bytes,sha256}`、`page_count`、`pages[]{page,kind,title,paragraph_id,source_paragraph_ids,source_id,exhibit_id,evidence_class,quote,bullets,has_notes}` |
| `/app/output/slide-export-checks.json` | `deck{bytes,sha256}`、`ooxml_inheritance{template_inherited,master_xml_sha256,theme_xml_sha256,placeholder_bound_shapes,bare_textbox_shapes,native_tables_count,native_charts_count,sld_sz_consistent,python_pptx_roundtrip}`、`geometry_and_readability`、`wcag_contrast`、`notes_isolation`、`render_verification`、`checks[C01..C11]`、`manual_confirmation{status:"pending_human_review",confirmed_by:null,confirmed_at:null}` |
| `/app/output/template-application.json` | 仅当输入含 `.pptx`/`.potx` 时落盘：`inherited`、`master_xml_sha256`、`theme_xml_sha256`、`fallback_reason`、`source_template`、`deck{bytes,sha256,slide_size_emu,slide_masters}` |
| `/app/output/speaker-notes.md` | 仅收录逐页演讲讲稿、过渡逻辑与问答备证（不回显页面正文要点），对应 `notesSlideN.xml` |
| `/app/output/verify-report.json` | `--verify` 只读校验报告，核查契约键、锚点根键、首 2,500 字符前置键、零禁用残留、路径文件、逐字引文与 SHA-256 跨文件一致 |
