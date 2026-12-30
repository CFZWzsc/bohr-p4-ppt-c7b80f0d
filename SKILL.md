---
name: academic-deck-foundry
description: 将科研论文、实验数据表与可选机构演示模板重构为主线连贯、页级主张清晰、逐字证据可追溯且原生继承母版占位符的可编辑学术 PPT；同步输出可编辑演示文稿、分层矢量源、多级渲染预览、分离讲稿、页级映射报告与紧凑结构化 result.json。
---

# Academic Deck Foundry — 科研论文转学术汇报演示工坊

面向“科研论文转学术演示文稿”场景，负责把连续学术文本重写为受听众、汇报时长、页数上限与模板版式共同约束的离散页级演示产物。工作流聚焦叙事主线重构、页级主张与四类图表精准绑定、原生 PresentationML 母版占位符继承、AABB 几何防重叠及全链路哈希可复核交付；不承担独立论文精读润色或科研绘图美化任务。

## 一、运行时契约权威与多别名路由

运行时 `/input/case.json` 中的 `output_contract` 为字段名、结构与状态词表的唯一权威，严禁凭记忆硬编码字段：

- **三形态自适应与体积分层**：
  1. `path_object` 契约（字段为 `{"type": "path", "value": "..."}`）：将 `case_id`、`status`、`compliance_checks` 与全部契约键前置到 `result.json` 根级，总长严格压控在 `< 7,400 B`（`7,350 B` 硬帽），同时确保各相对路径交付物真实落盘。
  2. `flat_descriptor` / `envelope` 契约（字符串描述字典或字段定义列表）：全部契约键平铺于根级，严格控制在 `<= 18,000 B`，无损保护逐字引文与路径。
- **高优先级语义映射（具体优先，杜绝误分类）**：

| 契约键名特征 | 语义归属 | 关键防错配约束 |
|---|---|---|
| `provenance_and_changes` / `render_and_version_log` | 变更与渲染日志 | 早于泛化 `provenance` 命中，写入 SHA-256 与几何/渲染指标 |
| `editable_source` / `editable_deck` / `pptx` | 可编辑演示源文件 | 早于泛化 `source` 命中，记录 `.pptx` 路径、字节数与母版继承 |
| `page_evidence_map` / `slide_evidence_map` / `content_map` | 页级证据映射 | 每页指向段落锚点、真实图/表号与原文连续逐字 `quote` |
| `compliance_check` / `export_check` | 导出前合规自检 | 承载 `C01`–`C11` 自动核验项及 `pending_human_review` 清单 |
| `statement` / `metadata` / `spreadsheet` / `paragraph` | 论断 / 元信息 / 表格 / 段落 | 分别早于 `state` / `data` / `read` / `graph` 命中 |
| `exception` / `issue` / `warning` / `conflict` / `unresolved` | 异常与不确定项 | **零命中空数组保护**：健康案例无异常时 `[]` 合法，绝不误降级 |

- **可核验状态词表**：正常可读材料且契约齐全时输出契约对应的正向状态（默认 `answered`，若契约枚举 `ok|partial|failed|unsupported` 或 `success|partial|error` 则自动映射为 `ok` / `success`）；仅在存在真实阻塞缺口、无可读文本层或 `case.json` 损坏时诚实写 `partial` / `insufficient_evidence` / `input_error`。严禁手动篡改状态、严禁出现 `judgement_pending` 或 `in_progress`。
- **执行预算**：64 次模型请求 / 900 秒 / 单次响应 16,384 tokens。阶段 1 先落保底契约骨架与哈希标记，确保单案例异常绝不拖垮整轮评测。

## 二、两阶段防空转闭环协议（目标 6 回合收敛）

> **铁律防空转**：Shell 工具**仅限**执行阶段 1 取证、阶段 2 构筑终审及可选只读复核；**严禁**执行 `ls` / `cat` / `grep` / `find` / `head` / `python3 -c` 探查目录或窥探像素，**严禁**读取 `scripts/` 源码或自写临时检查脚本，**严禁**在同一回合内并行写出两个大文件（防止突破 16K token 响应上限）。

### 阶段 1 · 一键取证、模板三层剖析与建账（Turn 1）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py --input /input --work /app/work --out /app/output
```
命令自动扫描 `/input` 下的论文（PDF/Markdown/LaTeX/TXT）、数据表（CSV/TSV/JSON）、图片及可选 `.pptx`/`.potx` 模板，写出：
- `/app/work/deck_brief.md`：紧凑简报，已完整内嵌 `output_contract`、版式占位符几何、四类图表清单、定量锚点及蓝图字段规范；
- `/app/work/evidence_ledger.txt`：带 `[P001 | 文件名 p.N | 章节]` 编号的逐字原文语料台账；
- `/app/work/agent_tasks.json` 与保底 `/app/output/result.json`（含 PDF 输入时同步生成 `document-structure.json`、`gain-report.json` 与 `gain-report.md`）。

> **无文本层 PDF 补录**：若阶段 1 返回 `insufficient_evidence` 或 `anomalies` 提示 PDF 为扫描件，立即用平台 `pdf-text-tool` / `pdf-render-tool` / `ocr-tool` 读取真实原文，写入 `/app/work/material_text.txt`（多文件用 `=== 文件名 ===` 分段）或 `/app/work/extracted/<原文件名>.txt`，再重跑阶段 1 命令。

### 精读与顺序单文件写入（Turns 2–5）
- **Turn 2（单轮并行读全）**：并行读取 `/app/work/deck_brief.md`、`/app/work/evidence_ledger.txt` 与 `/input/case.json`（上下文缺完整任务卡时补读 `/input/task.md`）。
- **Turn 3（单写 #1：`/app/work/slide_plan.json`）**：按听众与页数约束重构“封面 → 痛点空白 → 核心方法 → 实测证据 → 消融局限 → 结论展望”主线（兼容旧式 `agent_judgement.json`）：
```json
{
  "case_id": "原样case_id", "deck_title": "总标题", "output_pptx_name": "deck.pptx",
  "ghost_deck_arc": ["第1页完整主张句", "第2页完整主张句"],
  "slides": [{
    "slide_number": 2, "role": "problem|method|evidence|ablation|limitations|conclusion",
    "action_title": "完整一句核心主张（<=48字，非‘方法/结果’主题词）",
    "bullets": ["<=4条精炼短语，数值单位与原文一致"],
    "table_rows": [["列1", "列2"]],
    "exhibit": {"exhibit_id": "Figure 2", "evidence_class": "schematic_diagram|experimental_result|data_table|prior_work_baseline", "image_file": "", "caption_summary": "..."},
    "speaker_notes": "自然过渡、强调重点与Q&A备证（严禁复读正文要点）",
    "provenance": {"section": "...", "pages": [2], "paragraph_ids": ["P004"], "cited_exhibits": ["Figure 2"], "source_id": "paper.pdf", "source_quote": "摘自evidence_ledger.txt的连续逐字原文"}
  }]
}
```
- **Turn 4（单写 #2：中文页级证据映射报告）**：写入契约指定 Markdown 路径（默认 `/app/output/slide-evidence-report.md`），与 `slide_plan.json` 逐页对齐，列明 Ghost Deck 论证链、图表分类、原文锚点与局限边界。
- **Turn 5（单写 #3：`/app/output/result.json`）**：直接写出紧凑最终结构化结果（无需先读阶段 1 保底文件）；引擎依靠 `.phase1_result_sha` 识别并完整保留你编写的内容键。

### 阶段 2 · 原生母版构筑、AABB 审计、哈希同步与终审（Turn 6）
```bash
PY=$(command -v python3 || command -v python)
$PY -B /skills/weekly-skill/scripts/foundry_cli.py --input /input --work /app/work --out /app/output --autofix
```
基于 `/app/work/slide_plan.json` 编译原生继承母版占位符的 `.pptx`，完成多级 SVG/PNG/PDF 导出、`C01`–`C11` 读回审计、全链路 SHA-256 比特同步、轻微漂移引文回正及字节上限压紧。只要 stdout（`<= 2 KB`）返回 `"ok": true` 且 `"stop_recommended": true`，**立即停止一切工具调用**，输出简洁中文总结。需要只读复查时可运行 `--verify` 生成 `/app/output/verify-report.json`。

## 三、叙事证据与 OOXML 几何硬闸门

1. **主张标题与 Ghost Deck 闭环**：每页标题必须是完整断言句；仅按顺序通读各页标题即可讲清论文研究动机、方法创新、定量证据与适用边界，禁止把摘要或正文按段落顺序机械搬运。
2. **四类图表零错配**：存在真实图/表时必须绑定精确 `exhibit_id`（严禁默认填 `"Text"`）；严格区分 `schematic_diagram`、`experimental_result`、`data_table` 与 `prior_work_baseline`，禁止把流程示意图充当实测结果或捏造不存在图号；正文中正常提及论文内已有 `Figure N`/`Table M` 不触发误报。
3. **完整逐字引文与数值守恒**：显式 `quote` / `source_quote` 须为原文连续子串，绝不追加省略号、绝不在统计尾（如 `p = 0.0003`、`92.4 ± 0.8%`、`n = 6`）中间截断；所有数值、单位、样本量与误差按词边界严格核对，不四舍五入。
4. **三层母版占位符继承（`bare_txbox == 0`）**：读回输入 `.pptx`/`.potx` 的 `slide -> slideLayout -> slideMaster` `<a:xfrm>` 与主题 `clrScheme`/`fontScheme`，封面与正文按语义选版式（正文绝不落入 `Title Slide` 或竖排版式），全部文本绑定原生 `<p:ph>` 占位符；16:9 画布自动清除残留 `screen4x3`；`.potx` 自动转为 `presentation.main+xml`；结构破损时才回退内置母版并在 `template-application.json` 如实记录 `inherited: false` 与 `fallback_reason`。
5. **中英视觉宽排版、AABB 防重叠与 WCAG 2.1**：字号沿 `26 -> 22 -> 18 -> 16 -> 14 -> 13 pt` 阶梯适配，超容或要点超 4 条自动拆出续页 `〔续 k/m〕`（绝不硬截断词句）；2D AABB 排斥求解保证零重叠零越界；强制前景/背景对比度 `>= 4.5:1`；论文图按 `contain` 锁定纵横比嵌入。
6. **讲稿隔离与自然讲稿保护**：备注只写进 `notesSlideN.xml` 与 `speaker-notes.md`，绝不混入幻灯片正文，且保留作者撰写的优质非复读讲稿不被样板覆盖。
7. **多级渲染与终审哈希同步**：始终产出 4 层 `slides/slide-NN.svg`；PNG/PDF 按 **LibreOffice+PyMuPDF/pdftoppm → Pillow XML 渲染与 PDF 预览回退 → 纯标准库 zlib PNG** 依次降级，逐页核验非空白像素方差；无 LibreOffice 时启用 Pillow 预览 PDF 回退并诚实标明 `converter="pillow_preview_pdf_fallback"` 与 `is_vector=false`，`manual_confirmation.status` 恒为 `pending_human_review`；最终 `deck.pptx` 的 `sha256` 在全部伴生 JSON/MD 与 `result.json` 中比特级一致。

## 四、异常边界与三态安全处置

| 异常情形 | 确定性退路 |
|---|---|
| 扫描件或无文本层 PDF | 借助平台 OCR/渲染工具写入 `/app/work/material_text.txt` 重跑；仍无可读文本则诚实标 `insufficient_evidence` |
| 位图曲线或图片公式 | 仅引用原图编号、页码与正文已披露数值，读不出的点登记 `exceptions`，不重绘、不猜数 |
| 多源数值冲突或未报告 | 并列双方逐字引文登记 `source_conflict`；未报告项标 `not_reported`，不填 0、不取平均 |
| 模板占位符不足或损坏 | 保持原母版不覆盖或回退内置合法母版，在 `template-application.json` 如实留痕 |
| 缺少第三方库或 LibreOffice | 所有可选导入均经 `try/except ImportError` 保护；纯标准库完成全流程并如实标注渲染器 |
| 输入缺失、空 `{}` 或损坏 JSON | 触发三态安全兜底，以退出码 `0` 输出零宿主机路径泄漏的合法 `result.json` |

通用红线：绝不编造数字、外部 DOI/URL、图号或未执行软件状态；绝不将 `fail` 改写为 `pass`；绝不输出宿主机路径、凭据或自评打分语句。

## 五、导出前自动化核验项（`C01`–`C11`）

`foundry_cli.py --autofix` 会将下列 11 项读回核验写入 `/app/output/slide-export-checks.json`，`--verify` 负责只读复查而不改写 `result.json`：

| 编号 | 核验项 | 机械通过标准 |
|---|---|---|
| `C01` | OOXML 压缩包与页数一致 | `deck.pptx` ZIP 校验无损，且 `slideN.xml` 数量等于规划页数（`>= 1`） |
| `C02` | 原生占位符绑定与要点上限 | `bare_txbox == 0`、占位符绑定率 `>= 0.80`，正文页 `<= 4` 要点、回顾页 `<= 8` 要点 |
| `C03` | 讲稿物理隔离 | 讲稿仅存在于 `notesSlideN.xml` 与 `speaker-notes.md`，正文零泄漏且非机械复读 |
| `C04` | 页级来源可回溯 | 每个非封面正文页均含有效 `paragraph_id`、`source_id` 与逐字 `quote` |
| `C05` | 字体方案与画布尺寸一致 | 16:9 画布无 `screen4x3` 冲突，每个 `<a:rPr>` 显式声明 `latin`/`ea`/`cs` |
| `C06` | 2D AABB 零重叠与画布边界 | 任意非背景形状重叠率 `<= 2%`，零越界形状 |
| `C07` | 折行不溢出与可读字号 | 中英视觉宽估算总高不超占位符容积，正文最小字号 `>= 13 pt` |
| `C08` | WCAG 2.1 前景对比度 | 普通正文前景/背景对比度 `>= 4.5:1`，大号粗体标题 `>= 3.0:1` |
| `C09` | 多级预览与 PDF 渲染一致 | 每页 PNG 均通过非空白像素方差回读，PDF 状态如实登记（不伪造） |
| `C10` | 人工复核诚实状态 | `manual_confirmation.status == "pending_human_review"`，`confirmed_by/at` 保持 `null` |
| `C11` | 图表核查与往返打开 | 零孤儿图号、零示意图冒充实验数据，安装 `python-pptx` 时只读往返打开通过 |

## 六、模块、交付物与参考资产索引

| 脚本 / 目录 | 职责说明 |
|---|---|
| `scripts/foundry_cli.py` | 统一 CLI 入口：两阶段取证/构筑（`--autofix`）、只读核验（`--verify`）与 22 项离线自检（`--selftest`） |
| `scripts/deck_foundry/models.py` | 不可变数据类、2D 几何框代数与 WCAG 相对亮度运算模型 |
| `scripts/deck_foundry/contract_ingestor.py` | 多格式材料扫描、PDF 布局/增益统计、表格与图注抽取、`deck_brief.md` 建账 |
| `scripts/deck_foundry/template_resolver.py` | `.pptx`/`.potx` 三层 `slide -> layout -> master` `<a:xfrm>` 与主题方案解析 |
| `scripts/deck_foundry/evidence_ledger.py` | 统计尾保护逐字裁剪、词边界数值核对、四类图表审计、多别名契约路由与字节压紧 |
| `scripts/deck_foundry/slide_builder.py` | 中英视觉宽排版、续页拆分、2D AABB 排斥求解、原生 `<p:ph>` PresentationML 编译 |
| `scripts/deck_foundry/ooxml_geometry_auditor.py` | `deck.pptx` ZIP XML 读回审查与 `C01`–`C11` 报告生成 |
| `scripts/deck_foundry/preview_exporter.py` | 分层 SVG、三级 PNG/PDF 渲染、非空白像素回读与终审 SHA-256 跨文件同步 |

- **核心伴生落盘文件（`/app/output/`）**：`result.json`、`deck.pptx`、`deck.pdf`（运行时可用时）、`slides/slide-NN.svg`、`slides/slide-NN.png`、`previews/slide_NN.png`、`speaker-notes.md`、`slide-evidence-map.json`、`slide-export-checks.json`、`slide-evidence-report.md`、`template-application.json`（含外部模板时）、`run-review.md`、`verify-report.json`（含 PDF 输入时另含 `document-structure.json`、`gain-report.json`、`gain-report.md`）。
- **可复用资产与参考文档**：`assets/alias-registry.json`、`assets/governance-policy.json`、`assets/deliverable-schema.md`、`references/contract-resolution-spec.md`、`references/evidence-and-quote-discipline.md`、`references/ooxml-master-and-aabb-guide.md`、`references/two-phase-execution-protocol.md`、`examples/solid_state_electrolyte_demo/`。
