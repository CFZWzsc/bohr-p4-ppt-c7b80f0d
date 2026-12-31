# 运行时契约解析、多别名路由与体积分层规范

## 1. 契约三形态自动识别

评测执行时，`/input/case.json` 中的 `output_contract` 是唯一权威，可能以三种形态呈现：

1. **路径对象型（`path_object`）**：至少一个字段声明为 `{"type": "path", "value": "deck.pptx"}` 等相对路径对象。序列化器将 `case_id`、`status`、`compliance_checks` 与全部契约键及锚点根键置于根级，结果文件严格压控在 `<= 14,500 B`（杜绝词中或数中截断），并确保对应相对路径下的真实产物已落盘。
2. **扁平描述型（`flat_descriptor`）**：键值映射为自然语言字段说明，如 `{"slide_outline": "...", "page_evidence_map": "..."}`。序列化器严格控制在 `<= 18,000 B`，完整保留逐页结构与逐字短引。
3. **清单信封型（`envelope`）**：字段列表 `[{"name": "...", "description": "..."}]` 或混合字典结构，同样压控在 `<= 18,000 B`。

`/skills/weekly-skill/scripts/foundry_cli.py`（`run-all` 与 `finalize --autofix`）统一将全部 `output_contract` 字段提升至 JSON 根级，并将全部紧凑标量/路径/审计/渲染根键前置在字符 `0..2,500` 内。

## 2. 优先级敏感的语义路由规则

为防止泛化子串抢占具体语义键，`scripts/deck_foundry/evidence_ledger.py` 与 `assets/alias-registry.json` 按“最长最具体优先”顺序路由：

| 键名特征（优先顺序） | 规范语义域 | 防错配要点 |
|---|---|---|
| `provenance_and_changes` | `change_log` | 必须早于 `provenance` 命中，避免误写成纯引文列表 |
| `editable_source` / `editable_deck` | `editable_sources` | 必须早于 `source` 命中，承载可编辑 `.pptx` 元信息与 SHA-256 |
| `render_and_version_log` | `render_log` | 承载母版继承、AABB、对比度、渲染引擎与版本记录 |
| `page_evidence_map` / `content_map` | `evidence_map` | 逐页回链到 `paragraph_id`、`exhibit_id` 与原文 `quote` |
| `compliance_check` / `export_check` | `compliance_checks` | 承载 C01–C11 检查结果与 `manual_confirmation` |
| `statement` | `claims` | 必须早于 `state` 命中，避免误填状态词 |
| `metadata` / `spreadsheet` / `paragraph` | `metadata` / `tables` / `paragraphs` | 分别早于 `data` / `read` / `graph` 命中 |
| `exception` / `issue` / `warning` / `conflict` | `exceptions` | **零命中空数组保护**：健康案例无异常时 `[]` 合法有效，绝不触发降级 |

## 3. 状态词表自适应与三态安全兜底

- 内部判定遵循四档可核验规则：`answered`（正常可读输入且契约齐备、引文核验通过） / `partial`（存在真实阻塞缺口） / `insufficient_evidence`（无可读论文文本层） / `input_error`（缺失或损坏 `case.json`）。
- 若运行时 `output_contract.status` 枚举自定义词表（如 `ok|partial|failed|unsupported` 或 `success|partial|error`），`ContractRouter.map_status` 自动按语义映射输出；正常可读案例严禁写 `partial`，且严禁出现 `judgement_pending`、`in_progress` 等自我否定占位词。
- 面对输入目录缺失、`case.json` 为空 `{}` 或损坏 JSON、PDF 加密或无文本层，入口脚本始终以退出码 `0` 写出结构合法、零宿主机路径泄漏的诚实 `result.json`。
