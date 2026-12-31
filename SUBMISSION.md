# Academic Deck Foundry v4.5 — 作品交付说明

## 好任务

科研工作者在准备国际会议口头报告、课题评审或组会汇报时，常常需要将论证连贯、细节密集的论文（PDF、Markdown 或 LaTeX）与配套定量数据表，在明确的听众背景、汇报时长、页数范围与机构母版规范约束下，重构为结构清晰、证据逐页可溯源、开箱可放映且支持二次编辑的学术汇报 PPT。

现有方案往往在两个极端失守：若完全依赖多回合碎片化自由拼接，大模型不仅容易消耗过多回合与时间，还易在长输出时遭遇 16,384 token 截断，或出现将原理示意图混同为实验实测、把前人文献基线或裸对照失效阈值误归因于本文方案、遗漏 CSV 数据列或篡改统计显著性配对等严重学术偏差；而若仅停留在粗放脚本模板，又难以兼顾面向学术听众的主张提炼与自然流畅的会议讲稿。

因此，我们构建了 **首轮一步成稿 + 单文件精炼 + 无损终审** 的三步快收敛协同架构：首轮离线确定性管线即可直接交付完整可放映、全核验通过的正向基线演示文稿，随后大模型只需一次紧凑单文件润色即可显著提升学术表达与演讲备注深度，最终由原生 OOXML 编译器无损合入、同步哈希并即时收束。

## 好作品

**Academic Deck Foundry（v4.5.0）** 采用零必选第三方依赖、全 UTF-8 纯文本交付的模块化架构（`/skills/weekly-skill/scripts/foundry_cli.py` 与 `scripts/deck_foundry/` 下 8 个高内聚模块，Python `>= 3.10` 标准库即可全链路运行，可选库均经 `try/except ImportError` 安全隔离）：

1. **三步快收敛防截断闭环**：
   - **Step 1（`run-all`）**：自动适配四类输入拓扑（`/input/case.json`、`/input/input.json`、`environment/cases/C01/input.json` 或 `task.md`+图文素材、`--case`），深度解析 `.pptx`/`.potx` 母版与主题（计算 `master_xml_sha256`、`theme_xml_sha256`、配色、字体与占位符坐标），切分原文为带 `P001..P0NN` 编号的切片 `/app/work/pc7b_chunk_01.md`（每片 `<= 6,000 B`），抽取未舍入 CSV 表格、四类图表属性与消融证据判定（`has_ablation_evidence`），**首轮即直接产出** `>= 6` 页母版继承可编辑 `deck.pptx`、PDF/PNG/SVG 预览、全套伴生审计与正向 `/app/output/result.json`（`status="answered"` 或契约自定义正向状态），同时写入紧凑润色简报 `/app/work/pc7b_brief.md`（`<= 4,500 B`）。
   - **Step 2（单文件精炼 JSON `<= 8,500 B`）**：阅读 `/app/work/pc7b_brief.md` 与 `/app/work/pc7b_chunk_01.md` 后，在单次写入中产出 `/app/work/pc7b_slide_slots.json`（完整页数组或局部 `slide_no` 补丁均可），将面向听众的主张型标题、定量要点、图表分类、CSV 绑定、整句逐字引文、不确定性与内嵌分页 `speaker_notes` 一次性落盘，显著缩短执行回合数并杜绝超长截断。
   - **Step 3（无损终审 `finalize --autofix`）**：由 `SplitTurnPlanAssembler` 校验并合入精炼内容；若润色文件缺失、为空或 JSON 损坏，自动比特级保留 Step 1 已验证的完整交付物（零数据损失，退出码恒为 `0`）。合入后重新执行母版继承编译、预览导出、`C01`–`C11` 核验与 64 位 SHA-256 跨文件同步，并打印含 `delivered_files`、`png_previews`、`slide_outline` 与 `"stop_recommended": true` 的完整自检回执，实现自然即时收束。
2. **原生母版继承、动态防溢出排版与同量纲原生图表**：`template_resolver.py` 与 `slide_builder.py` 直接基于 PresentationML ZIP XML 解析三层 `<a:xfrm>` 几何与主题色/字体，全页文字绑定 `<p:ph>` 占位符（`bare_txbox == 0`），自动转换 `.potx` 并剥离 16:9 下的 `screen4x3` 冲突。针对 5 列以上宽表采用动态高度分配的全幅堆叠版式，100% 保留未舍入 CSV 全列（含 `not_reported`/`not_tested`）且消除正文折行溢出；实验与消融页自动生成同量纲单轴原生 `<c:chart>`，并在编译与审计双重层面对 `method` 与 `schematic_diagram` 页拦截定量柱图；结合 2D AABB 排斥求解、WCAG 2.1 `>= 4.5:1` 硬对比度与 `notesSlideN.xml` 讲稿物理隔离，确保打开即放映。
3. **证据保真、紧凑根键前置与诚实渲染披露**：`evidence_ledger.py` 与 `preview_exporter.py` 实现统计尾保护逐字引文对齐、词边界数值核对、四类图表零错配检查与无截断第 4 节数值/单位/样本量/边界核对表；`ContractRouter` 严格遵循运行时 `output_contract` 声明类型与自定义状态词表，将全部紧凑标量、路径、异常、不确定性、`compliance_checks` 与 `render_and_version_log` 前置于 `result.json` 首 2,500 字符内，且总字节数控制在契约上限之内；运行时缺少 LibreOffice 时通过 Pillow 导出多页栅格预览 PDF 并诚实标注 `pdf_status: "preview_fallback"` 与 `manual_confirmation: "pending_human_review"`。
4. **双领域合成示例与模块化治理文档**：随包提供固态石榴石电解质（Markdown + CSV）与钙钛矿自组装单分子层（LaTeX + CSV）两组离线合成示例，以及契约路由表、治理策略与四篇专项技术规范，开箱可复跑。

**适用边界**：适用于包含可读文本层论文（PDF/Markdown/LaTeX/TXT）、可选定量数据表与可选 `.pptx`/`.potx` 模板的学术演示构建；遇到加密或纯扫描 PDF 且尚未通过 `/app/work/pc7b_ocr_text.txt` 补录文本时，工具诚实输出 `insufficient_evidence` 并登记异常，绝不凭空臆造数据或伪造软件导出状态。

## 好效果

本包不含任何正式评测案例预制答案或虚构平台分数，以下工程指标全部来自离线确定性自检套件、双领域端到端演练与静态合规门禁实测：

- **21 项离线确定性对抗自检（`foundry_cli.py --selftest`）**：全链路覆盖 Step 1 `run-all` 首轮一步产出完整正向 `answered` 8 页母版继承 `.pptx` + `<= 4.5 KB` 简报、Step 2 单文件含内嵌讲稿 JSON 合入与 Step 3 `finalize --autofix` 全部 `C01`–`C11` 通过、缺失及损坏润色文件下的比特级无损基线保留、局部补丁无损覆盖、有消融证据 8 页与无消融证据 7 页零伪造消融、外部 `.pptx`/`.potx` 原生继承与 `screen4x3` 清理、100% CSV 全列与未测项三端守恒、`schematic_diagram` 零混挂 `<c:chart>`、全部紧凑根键前置在首 2,500 字符内、跨文件 64 位 SHA-256 比特同步、`/app/work/pc7b_ocr_text.txt` 文本补录、四形态输入拓扑与缺失/空/损坏三态安全退出（`rc=0`，零宿主机路径泄漏）。
- **端到端渲染与静态门禁核验**：在含机构模板、多列 CSV 与中英混排论文的离线实测中，`C01`–`C11` 全部通过（`bare_txbox == 0`、`aabb_overlaps == 0`、WCAG 对比度 `>= 10:1`、逐页 PNG 非空白无乱码无表格碰撞、`python-pptx` 往返打开正常）；全包通过严格静态门禁与零缓存检查。
