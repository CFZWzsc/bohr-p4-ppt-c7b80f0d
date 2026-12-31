# 三步快收敛执行协议、扫描件补录与无损回退规范

## 1. 三步快收敛协议（64 请求 / 900 秒 / 16,384 tokens）

为在有限回合内同时兼顾首轮即交付与高质量学术润色，本 Skill 采用 **首轮成稿 + 单文件精炼 + 无损终审** 三步协作流：

1. **Step 1（一键基线成稿 `run-all`）**：执行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py run-all --input /input --work /app/work --out /app/output`。脚本自动适配四类输入拓扑，解析 `.pptx`/`.potx` 母版与主题（记录 `master_xml_sha256`、`theme_xml_sha256`、配色、字体与 `<p:ph>` 槽位），切分原文为 `/app/work/pc7b_chunk_01.md`（每片 `<= 6,000 B`，含 `P001..P0NN` 编号），完整提取 CSV 表格、四类图表属性与消融证据判定（`has_ablation_evidence`），直接生成 `>= 6` 页母版继承 `deck.pptx`、PDF/PNG/SVG 预览、全套伴生审计与正向 `/app/output/result.json`（`status` 为 `"answered"` 或契约自定义正向状态），同时写入 `/app/work/pc7b_master_spec.json` 与紧凑简报 `/app/work/pc7b_brief.md`（`<= 4,500 B`）。
2. **Step 2（精读简报与单次精炼 JSON `<= 8,500 B`）**：读取 `/app/work/pc7b_brief.md` 与 `/app/work/pc7b_chunk_01.md` 后，单次写出 `/app/work/pc7b_slide_slots.json`（建议 `<= 8,500 B`，可为完整页数组或局部 `slide_no` 补丁），在同一 JSON 中提供面向听众的主张型标题、精炼定量要点、图/表绑定、`paragraph_ids`、整句逐字 `source_quote`、`uncertainties` 及分页 `speaker_notes`（校准用时、准确 `evidence_class` 口头提示、过渡与 Q&A 备证）。
3. **Step 3（无损合入、审计核验与即时收束 `finalize --autofix`）**：运行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py finalize --input /input --work /app/work --out /app/output --autofix`。编译器合入润色内容（若润色文件缺失/为空/损坏则比特级保留 Step 1 已验证产物）、重新执行母版继承编译、预览导出、`C01`–`C11` 审计与 64 位 SHA-256 跨文件同步，并打印完整核验回执。看到 `"ok": true` 且 `"stop_recommended": true` 后立即停止工具调用并提交精炼交付总结。

## 2. 扫描件与无文本层补录路径

若 Step 1 返回 `insufficient_evidence` 或 `anomalies` 提示 PDF 无可读文本层：
- 使用平台 PDF 文本提取或 OCR 工具读取真实页面内容；
- 将真实原文写入 `/app/work/pc7b_ocr_text.txt`（多文件用 `=== 文件名 ===` 分段）或 `/app/work/pc7b_extracted/<原文件名>.txt`；
- 重跑 Step 1 `run-all` 命令，引擎会自动纳入该语料作为逐字引文核验基准，绝不编造未读出的数值。

## 3. 常见异常与确定性处置

| 异常情形 | 规范处置 |
|---|---|
| `pc7b_slide_slots.json` 缺失、空文件或截断损坏 | `finalize --autofix` 完整保留 Step 1 已验证基线（或冷启动自动确定性构建），退出码恒为 `0` |
| PDF 加密、损坏或纯扫描无文本层 | 明确登记异常；无 OCR 文本补充时诚实输出 `insufficient_evidence`，零编造 |
| 模板结构破损或缺少母版 | 回退至内置 ISO/IEC 29500 双版式占位符母版，在 `template-application.json` 记录 `inherited: false` |
| 运行时缺少 LibreOffice 或第三方 Python 库 | 可选导入经 `try/except ImportError` 隔离；PNG 预览走 Pillow 或纯标准库光栅器，`deck.pdf` 走 Pillow 预览回退并诚实标注 `preview_fallback` |
| 输入目录不存在或 `case.json` 为空/损坏 | 顶层 `try/except` 触发三态安全兜底，以退出码 `0` 输出零宿主机路径泄漏的合法 `result.json` |
