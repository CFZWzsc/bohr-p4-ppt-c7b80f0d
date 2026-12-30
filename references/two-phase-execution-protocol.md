# 两阶段低耗执行协议、文本层补录与故障退路

## 1. 两阶段工作流与防空转纪律

在 64 次模型请求 / 900 秒 / 单次响应 16,384 tokens 预算内，按“取证一次 → 精读一次 → 顺序单文件落盘 → 构建终审一次”收敛：

1. **阶段 1（一键取证建账）**：运行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py --input /input --work /app/work --out /app/output`。脚本完成论文解析、PDF 布局增益统计（含 PDF 时写出 `document-structure.json` 与 `gain-report.json/.md`）、图表分类、`.pptx`/`.potx` 母版解析，并在 `/app/work` 写出紧凑 `deck_brief.md`（已内嵌完整 `output_contract` 与 `slide_plan.json` 紧凑格式）、编号全文 `evidence_ledger.txt` 与 `agent_tasks.json`，同时落地保底 `result.json` 并写入 `.phase1_result_sha` 指纹标记（确保代理后续改写 `result.json` 绝不被覆盖）。
2. **并行精读一次**：仅并行读取 `/app/work/deck_brief.md`、`/app/work/evidence_ledger.txt` 与 `/input/case.json`（及必要时的 `/input/task.md`）。**禁止**调用 `ls` / `cat` / `grep` / `find` / `python3 -c` 反复探查或窥探像素，**禁止**阅读 `scripts/` 源码。
3. **顺序单文件写入（防 16K token 截断）**：分三回合依次独立写出 `/app/work/slide_plan.json`（也兼容旧式 `/app/work/agent_judgement.json`）、契约指定路径的中文页级映射报告（默认 `/app/output/slide-evidence-report.md`）与 `/app/output/result.json`。
4. **阶段 2（原生构筑、审计与同步终审）**：运行 `python3 -B /skills/weekly-skill/scripts/foundry_cli.py --input /input --work /app/work --out /app/output --autofix`。若 stdout 返回 `"ok": true` 且 `"stop_recommended": true`，立即结束全部工具调用并输出简洁交付总结。如需只读复核，可运行 `--verify` 生成 `/app/output/verify-report.json`。

## 2. 扫描件与无文本层补录路径

若阶段 1 返回 `no_readable_material` 或 `anomalies` 提示 PDF 无可读文本层：
- 调用平台 `pdf-text-tool` / `pdf-render-tool` / `ocr-tool` 读取真实页面内容；
- 将真实原文写入 `/app/work/material_text.txt`（多文件可用 `=== 文件名 ===` 分段）或 `/app/work/extracted/<原文件名>.txt`；
- 重跑阶段 1 命令，引擎会自动纳入该语料作为逐字引文核验基准；OCR 结果在说明中标为推断，切忌编造未读出的数值。

## 3. 常见异常与确定性处置

| 异常情形 | 规范处置 |
|---|---|
| PDF 加密、损坏或纯扫描无文本层 | 明确登记异常；无 OCR 文本补充时输出诚实 `insufficient_evidence` / `partial`，零编造 |
| 图表或公式为纯位图 | 仅依据原图注与正文已报告数字引用，未读出的数据点如实记入 `exceptions`，不重绘曲线 |
| 模板结构破损或缺少母版 | 自动回退至内置 ISO/IEC 29500 双版式占位符母版，在 `template-application.json` 记录 `inherited: false` 与 `fallback_reason` |
| 运行时缺少 LibreOffice 或第三方 Python 库 | 所有可选导入均经 `try/except ImportError` 隔离；PNG 预览平滑切换 Pillow 或纯标准库光栅器，`deck.pdf` 如实标 `unavailable_in_runtime` |
| 页数或单页要点超出限制 | 优先拆出续页 `〔续 k/m〕` 保持字号 `>= 13 pt`；超页数上限时按辅助页优先顺序裁剪并在 `truncation` 明细披露 |
| 输入目录不存在或 `case.json` 异常 | 触发三态安全兜底，写出结构合法、零宿主机路径泄漏的 `result.json` 并以退出码 `0` 正常结束 |
