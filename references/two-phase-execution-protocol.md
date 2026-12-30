# 四回合首轮确定性执行协议、文本层补录与故障退路

## 1. 四回合防截断工作流（64 请求 / 900 秒 / 16,384 tokens）

为彻底消除“中间回合手写超大 `slide_plan.json` 触发 16,384 token 输出截断”风险，本 Skill 在首轮即完成 100% 确定性全量构筑：

1. **Turn 1（单命令全量交付 `run-all`）**：运行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py run-all --input /input --work /app/work --out /app/output`。脚本自动发现四类输入拓扑（`/input/case.json`、`/input/input.json`、`environment/cases/C01/input.json` 或无 `case.json` 的 `task.md`+素材、`--case` 显式路径），解析 PDF/Markdown/LaTeX 章节与表格，通过 `scripts/deck_foundry/deck_synthesizer.py` 确定性合成 6–8 页学术演示蓝图，立即编译原生 `<p:ph>`/`<a:tbl>`/同量纲 `<c:chart>` 的 `deck.pptx`，导出 `deck.pdf`、SVG 与 PNG 预览，写入全套伴生 JSON/MD 日志与完整压缩版 `/app/output/result.json`，并输出 `<= 4,500 B` 的 `/app/work/brief.md` 与 `/app/work/evidence_ledger.txt`。
2. **Turn 2（速览简报）**：调用 `read_file` 读取 `/app/work/brief.md`（按需补读 `/app/work/evidence_ledger.txt`）。**严禁**执行 `ls`/`cat`/`grep`/`find`/`python3 -c` 探查目录或阅读 `scripts/` 源码。
3. **Turn 3（可选微型补丁 `<= 2,500 B`）**：仅在需要精修标题、要点或讲稿时，单次 `write_file` 写出紧凑 `/app/work/agent_overlay.json`（`<= 2,500 B`）；若首轮产物已达标可直接跳过。
4. **Turn 4（无损合入与终审 `finalize --autofix`）**：运行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py finalize --input /input --work /app/work --out /app/output --autofix`。若 `agent_overlay.json` 有效，则无损合并后重编译、重审并同步 SHA-256；若补丁缺失、为空或因截断损坏，则完整保留 Turn 1 全部正式交付物与 `result.json`（`rc=0`）。看到 `"ok": true` 且 `"stop_recommended": true` 立即停止工具调用。

## 2. 扫描件与无文本层补录路径

若 Turn 1 返回 `insufficient_evidence` 或 `anomalies` 提示 PDF 无可读文本层：
- 调用平台 `pdf-text-tool` / `pdf-render-tool` / `ocr-tool` 读取真实页面内容；
- 将真实原文写入 `/app/work/material_text.txt`（多文件用 `=== 文件名 ===` 分段）或 `/app/work/extracted/<原文件名>.txt`；
- 重跑 Turn 1 `run-all` 命令，引擎会自动纳入该语料作为逐字引文核验基准，绝不编造未读出的数值。

## 3. 常见异常与确定性处置

| 异常情形 | 规范处置 |
|---|---|
| `agent_overlay.json` 缺失、空或截断损坏 | `finalize --autofix` 自动跳过补丁并比特级保留 Turn 1 全部产物，退出码 `0` |
| PDF 加密、损坏或纯扫描无文本层 | 明确登记异常；无 OCR 文本补充时输出诚实 `insufficient_evidence`，零编造 |
| 模板结构破损或缺少母版 | 回退至内置 ISO/IEC 29500 双版式占位符母版，在 `template-application.json` 记录 `inherited: false` |
| 运行时缺少 LibreOffice 或第三方 Python 库 | 可选导入经 `try/except ImportError` 隔离；PNG 预览走 Pillow 或纯标准库光栅器，`deck.pdf` 走 Pillow 预览回退并诚实标注 |
| 输入目录不存在或 `case.json` 为空/损坏 | 触发三态安全兜底，以退出码 `0` 输出零宿主机路径泄漏的合法 `result.json` |
