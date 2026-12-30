# Academic Deck Foundry v3 — 作品交付说明

## 好任务

科研人员在筹备学术会议口头报告、项目评审或课题组研讨时，常常需要将高度凝练、论证前后交织的论文（PDF、Markdown 或 LaTeX）与配套定量数据表，在严格的听众背景、汇报时长、页数上限和机构模板约束下，重构为可编辑、可追溯、打开即放映的学术汇报演示文稿。

传统通用流程与多回合大模型流水线在这一任务中容易在两类层面同时失守：在科研表达层面，直接按摘要与段落切块搬运会丢失“痛点空白 → 方法设计 → 定量证据 → 消融边界 → 结论展望”的叙事主线，且易把原理示意图混同为实测数据、在搬运中舍入统计量或截断 `p` 值，或用裸文本框覆盖机构母版占位符导致排版错位与换机字体崩坏；在真实评测运行层面，若工作流要求代理在中间回合手写上万字节的完整演示蓝图与结果 JSON，开启深度推理时极易触发单回合 16,384 token 输出上限而截断，导致整例交付归零。

因此，构建一套 **首轮单命令即确定性完成高质量全量交付、再以轻量可选补丁无损润色** 的科研演示重构 Skill，既能守住学术溯源与原生 OOXML 排版底线，又能彻底消除长响应截断风险。

## 好作品

**Academic Deck Foundry（v3.0.0）** 采用纯 UTF-8 文本交付、零必选第三方依赖的模块化面向对象架构（`scripts/foundry_cli.py` + `scripts/deck_foundry/` 下 8 个高内聚模块，Python `>= 3.10` 标准库即可全链路运行，可选库经 `try/except ImportError` 安全启用）：

1. **首轮确定性全量合成与四回合防截断闭环**：执行 `foundry_cli.py run-all` 时，`contract_ingestor.py` 自动兼容 `/input/case.json`、`/input/input.json`、`environment/cases/C01/input.json`（含无 `case.json` 的 `task.md`+图文素材）与 `--case` 四类输入拓扑，解析 PDF/Markdown/LaTeX 章节与定量表；新增 `deck_synthesizer.py` 首轮直接确定性生成 6–8 页“主张-证据”学术演示蓝图（封面、研究空白、方法框架、定量实测、对比表/图、消融机理、局限与结论），即时编译原生 `.pptx`、导出 `deck.pdf` 与多级预览、写入全套伴生审计日志与完整压缩版 `/app/output/result.json`，并产出 `<= 4,500 B` 的 `/app/work/brief.md`。代理在 Turn 2 速览简报后，Turn 3 仅需可选写出 `<= 2,500 B` 的微型 `/app/work/agent_overlay.json` 精修标题、要点或讲稿，Turn 4 `finalize --autofix` 执行无损合入、重渲染与哈希同步；即便补丁缺失、为空或发生截断损坏，引擎仍完整保留首轮全部产物并以退出码 `0` 正常收尾。
2. **原生母版继承、原生表格与同量纲原生图表**：`template_resolver.py` 与 `slide_builder.py` 基于 ElementTree 直接操作 PresentationML ZIP XML，完成 `slide -> slideLayout -> slideMaster` 三层 `<a:xfrm>` 坐标与主题色/字体解析，封面与正文版式严格分离，所有文字绑定 `<p:ph>` 占位符（`bare_txbox == 0`），自动转换 `.potx` 主类型并清理 16:9 画布下的 `screen4x3` 冲突。定量结果页除无损嵌入原生 `<a:tbl>` 未舍入数据表外，还可从 CSV/Markdown 表格中自动抽取同量纲单轴数据序列生成 ISO/IEC 29500 原生 `<c:chart>` 柱状图（严禁混轴异量纲），并同步在 SVG/PNG 预览中绘制表格与图表。内置中英视觉宽阶梯排版（`26 -> 22 -> 18 -> 16 -> 14 -> 13 pt` + 续页 `〔续 k/m〕` 拆分）、2D AABB 排斥防重叠、WCAG 2.1 `>= 4.5:1` 硬对比度兜底与非复读自然讲稿保护。
3. **证据守恒、动态契约压缩与全链路哈希同步**：`evidence_ledger.py`、`ooxml_geometry_auditor.py` 与 `preview_exporter.py` 贯彻统计尾保护逐字裁剪（绝不腰斩 `p` 值、`±` 误差或样本量，绝不词中截断）、词边界数值核对与四类图表防误报审计（严禁在 `schematic_diagram` 混挂 `<c:chart>`，严格隔离 `prior_work_baseline`）；`result.json` 遵循运行时 `output_contract` 声明类型与自定义状态词表，覆盖完整伴生锚点根键与全列 CSV 守恒摘要并采用无损压缩序列化（`path_object <= 14,500 B`，`flat_descriptor`/`envelope <= 18,000 B`）；无 LibreOffice 时 `deck.pdf` 如实标注 `preview_fallback`；终审后将最终 `deck.pptx` 的 64 位 SHA-256 比特级同步至全部伴生 JSON/MD 与 `result.json`。
4. **可复用参考与双领域合成示例**：附带 `assets/` 契约路由表与治理策略、`references/` 四篇专项规范，以及固态石榴石电解质（Markdown + CSV，`flat_descriptor`）与钙钛矿光伏自组装单分子层（LaTeX + CSV，`path_object`）两组独立离线合成示例，供科研团队直接复用。

**适用边界**：适用于具备可读文本层论文（PDF/Markdown/LaTeX/TXT）、可选数据表与可选 `.pptx`/`.potx` 模板的学术演示构建；遇到加密或纯扫描 PDF 且未经 `/app/work/material_text.txt` 补录文本时，工具诚实记录异常并输出合规降级状态，绝不凭空编造实验数值或伪造人工确认状态。

## 好效果

本包不含任何正式评测案例预制答案或虚构平台分值，以下全部工程效果均基于本地离线确定性自检、双合成案例端到端闭环及静态合规门禁实测验证：

- **31 项离线确定性对抗自检（`foundry_cli.py --selftest`）**：除全面覆盖三层母版继承（`bare_txbox == 0`）、标准 PowerPoint 封面 `ctrTitle` 高度防挤压、`.potx` 类型转换与 `screen4x3` 清理、中英混排续页拆分、2D AABB 零重叠、WCAG `>= 4.5:1` 修正、自然讲稿保护、统计尾无损引文裁剪、词边界数值核对、四类图表审计、多别名契约路由、`path_object` 8 页无损压缩与全链路 SHA-256 比特同步、OCR 文本补录、三态安全兜底及四种输入拓扑自动发现外，专项验证严格规范主线（绝不在 `limitations` 后放置实测/图示页）、`schematic_diagram` 零混挂定量 `<c:chart>`、7 列宽表 100% CSV 守恒与 `prior_work_baseline` 隔离、首轮中文原生合成零词中截断、`r0016` 全量根键超集、无 LibreOffice 时 `pdf_status: "preview_fallback"` 诚实披露及封面 `agent_overlay.json`（`<= 2,500 B`）无损合入。
- **双合成案例独立端到端验证与静态门禁**：在固态石榴石电解质（Markdown + CSV）与钙钛矿单分子层（LaTeX + CSV）两组离线案例上不依赖任何外部补丁运行首轮 `run-all`，均单步完成 `C01`–`C11` 全通过、`bare_txbox == 0`、`aabb_overlaps == 0`、`deck.pdf` 与逐页非空白 PNG 预览齐备、SHA-256 跨文件一致及 `--verify` 零失败；全包通过 `pyflakes` 零告警与严格单包结构规范校验。
