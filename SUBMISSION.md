# Academic Deck Foundry — 作品交付说明

## 好任务

科研工作者在准备国际学术会议口头汇报、课题组进展评审或基金答辩时，面临的核心难题并不是“如何批量排版几张幻灯片”，而是如何把篇幅紧凑、前后互指的连续论证论文，无损转化为受听众背景、报告时长、页数配额及机构母版约束的离散页级演示稿。

在真实科研交付中，通用生成方案常在五个关键环节失守：其一，直接按摘要与章节顺序切分文本块，导致演讲失去“研究缺口 → 方法突破 → 实测证据 → 消融与边界 → 结论”的递进逻辑；其二，将系统架构示意图混同为实验数据展示，或在搬运中篡改单位、样本量与显著性统计量，甚至引用论文中并不存在的图号；其三，面对机构 `.pptx`/`.potx` 模板时退回空白版式堆叠裸文本框，破坏原有母版配色、字号层级与页脚体系；其四，超长条目溢出占位符或被粗暴截断，演讲备注缺位或机械复读屏幕正文；其五，缺少渲染回读校验与跨文件哈希对齐，导致 `result.json`、映射报告与最终 `.pptx` 各说各话，甚至因忽略运行时契约结构或零命中空数组保护而触发误降级。

因此，打造一套既守住学术证据溯源底线、又具备原生 OOXML 几何求解与确定性核验能力的专属 Skill，对真实科研汇报复用具有直接的工程价值。

## 好作品

**Academic Deck Foundry** 采用纯 UTF-8 文本交付的模块化面向对象架构（`scripts/foundry_cli.py` + `scripts/deck_foundry/` 下 7 个高内聚数据类与引擎模块），在无任何第三方依赖的纯 Python `>= 3.10` 环境下即可完整运行，并在可选库（`python-pptx`、`PyMuPDF`、`pypdf`、`Pillow`、`LibreOffice`）可用时经 `try/except ImportError` 安全启用增强链路：

1. **多形态契约路由与防空转两阶段闭环**：`contract_ingestor.py` 与 `evidence_ledger.py` 自动识别运行时 `path_object`、`flat_descriptor` 与 `envelope` 三类 `output_contract`，按具体优先顺序路由多别名语义键（如 `provenance_and_changes`、`editable_source`、`page_evidence_map`、`content_map`、`compliance_checks`），保护健康案例下的零命中异常空数组 `[]`，并自适应契约自定义状态枚举。阶段 1 单命令产出含契约、模板占位符、图表分类与紧凑蓝图规格的 `/app/work/deck_brief.md` 及编号原文台账 `/app/work/evidence_ledger.txt`；代理单轮精读后分三回合顺序落盘 `slide_plan.json`、映射报告与 `result.json`，避免触发 16,384 token 输出截断；扫描件 PDF 可经 `/app/work/material_text.txt` 补录真实文本后无缝接入逐字核验。
2. **三层母版继承与确定性 OOXML 排版求解**：`template_resolver.py` 与 `slide_builder.py` 基于 ElementTree 直接读写 PresentationML ZIP XML，实现 `slide -> slideLayout -> slideMaster` 三层 `<a:xfrm>` 坐标与主题 `clrScheme`/`fontScheme` 解析。构建阶段按页面语义精准匹配版式（封面与正文严格分离，绝不将 `Title Slide` 或竖排版式赋予正文页），将全部标题、正文与页脚绑定至原生 `<p:ph>` 占位符（实测 `bare_txbox == 0`），自动转换 `.potx` 内容类型并剔除 16:9 画布下的 `screen4x3` 冲突。同步内置中英混合视觉宽排版引擎（`26 -> 22 -> 18 -> 16 -> 14 -> 13 pt` 阶梯 + 续页 `〔续 k/m〕` 自动拆分）、2D AABB 排斥防重叠求解器、WCAG 2.1 `>= 4.5:1` 硬对比度修正与自然讲稿保护策略。
3. **证据守恒、多级渲染与终审哈希同步**：`evidence_ledger.py` 实现统计尾保护的连续逐字短引裁剪（杜绝在 `p = 0.0003`、`±` 误差或样本量中间腰斩，绝不加省略号）、词边界数值溯源与四类图表防误报审计；`ooxml_geometry_auditor.py` 与 `preview_exporter.py` 执行 `C01`–`C11` ZIP XML 读回核验、分层 SVG 导出与三级 PNG/PDF 渲染（LibreOffice → Pillow → 纯标准库 zlib 光栅回退 + 非空白像素方差检查），并在终审后将最终 `deck.pptx` 的 SHA-256 比特级同步至 `template-application.json`、`slide-export-checks.json`、`slide-evidence-map.json`、`run-review.md` 与 `result.json`（`path_object` 严格 `< 7,400 B` 且前置 `compliance_checks`，信封契约 `<= 18,000 B`）。
4. **完备复用资产**：配套 `assets/`（别名注册表、治理策略、产物字段规格）、`references/` 四篇专项技术规范与 `examples/solid_state_electrolyte_demo/` 离线合成石榴石固态电解质演示案例，便于科研团队直接复现与二次扩展。

**适用条件**：适用于给定论文原文（PDF/Markdown/LaTeX/TXT）、可选数据表与可选 `.pptx`/`.potx` 模板的学术演示重构任务；若源 PDF 加密或纯扫描且未提供 OCR 文本，工具将诚实登记异常并降级披露，绝不凭空补造实验数据或伪造渲染状态。

## 好效果

本包不含任何预制正式案例答案或虚构平台分值，所有可核验工程表现均基于本地离线确定性自检与静态合规门禁实测验证：

- **22 项离线对抗自检（`foundry_cli.py --selftest`）**：覆盖外部 `.pptx` 原生 `<p:ph>` 继承（`bare_txbox == 0`）、标准 PowerPoint 封面 `ctrTitle` 高度保护（`y=2130425 EMU` 零溢出）、`.potx` 主类型转换与 `screen4x3` 剥离、三层 `<a:xfrm>` 回溯、中英混排续页 `〔续 k/m〕` 拆分、2D AABB 零重叠求解、WCAG `>= 4.5:1` 自动修正、自然讲稿保护与复读拦截、统计尾无损逐字裁剪、词边界数值核对、四类图表零误报审计、有序多别名路由、8 页 `path_object` 契约无损压紧（`<= 7,350 B` 且零旧哈希残留）、JSON Schema 严格类型遵循（`array`/`string`/`object`）与 Pillow 预览 PDF 回退同步、自定义状态枚举（`ok|partial|failed|unsupported`）、纯标准库非空白 PNG 光栅回退、终审全链路 SHA-256 比特级一致、OCR 补录文本回查、缺失/空/损坏 JSON/破损 PDF 三态 `exit 0` 零路径泄漏以及 `--verify` 与 `python-pptx` 往返打开校验。
- **静态质量与离线闭环验证**：全量 Python 源码通过 `pyflakes` 零告警检查；包结构、UTF-8 纯文本约束、零隐藏二进制与零宿主机路径泄漏均通过严格单包校验；针对合成石榴石固态电解质案例完成阶段 1 取证 → 阶段 2 `--autofix` 构筑 → `--verify` 只读复核端到端闭环，在保持精简交互回合与紧凑输出体积的同时，实现了模板继承可查、版面零重叠、证据逐字可回与跨文件哈希一致的可复核交付。
