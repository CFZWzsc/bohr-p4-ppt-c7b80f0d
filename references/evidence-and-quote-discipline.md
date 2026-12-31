# 逐字引文、四类图表甄别与数值守恒纪律

## 1. 完整逐字短引（杜绝截断统计量）

学术评审复核证据时，常直接在原论文中搜索 `quote` 字符串。因此所有显式引文字段（`quote`、`source_quote`、`verbatim_quote`、`evidence_quote`、`exact_quote`、`paper_quote`）必须遵守三条硬规则：

1. **原文连续子串**：必须逐字出自 `/app/work/pc7b_evidence_ledger.txt`（及 `/app/work/pc7b_chunk_01.md`），禁止改写、翻译、跨段拼凑或插入省略号 `...`。
2. **统计尾保护（Statistic-Safe Clipping）**：截短超长段落时优先落于完整句末标点；若需在句内截断，`scripts/deck_foundry/evidence_ledger.py` 中的 `QuoteVerifier.clip_verbatim_preserve_stats` 会向后完整保留正在扫描的数字、单位、`±` 误差区间、`n = ...` 样本量与 `p = 0.0003` 等显著性统计尾，绝不在统计量中间腰斩。
3. **非破坏回正**：`build-finalize` 阶段会对标点全半角或连续空白轻微漂移（相似度 `>= 0.86`）的显式引文自动对齐为原文逐字子串，绝不覆盖语义结论。

## 2. 四类图表严格边界与零误报核验

每页涉及的视觉/数据证据按四类严格标注 `evidence_class`，严禁混用：

- `schematic_diagram`：机理图、实验流程图、系统架构示意图 —— **严禁**当作实验实测数据论证性能提升；
- `experimental_result`：本文实测曲线、谱图、显微表征或对比柱状图；
- `data_table`：定量汇总表、参数表或消融实验表（取值须明确表号、行列语义与单位）；
- `prior_work_baseline`：引用前人文献的基线数据或既有综述图，须与本文结果明确区分。

**防误报准则**：
- 当段落或章节存在真实图号/表号（如 `Figure 2`、`Table 1`）时，必须绑定真实 `exhibit_id`，绝不草率回退为 `"Text"`。
- `ExhibitValidator.audit_slides` 以全论文语料出现的真实图/表集合为参照：页面要点中正常提及论文内已有的 `Figure 2` 或 `Table 1` 不会被误判为 `exhibit_mismatch`；仅拦截论文中根本不存在的孤儿编号（如 `Figure 99`）以及将 `schematic_diagram` 误标为 `experimental_result` 的实质错误。

## 3. 数值守恒与认知诚实

- **词边界数值溯源**：`NumericAuditor.contains_number` 采用前后非数字边界匹配并兼容千分位写法（`1,234` 与 `1234` 等价），防止 `"5"` 在 `"5,000"` 或 `"2019"` 中虚假通过；页面展示的所有数值、单位、样本量与误差范围须与原文一致，不得凭印象四舍五入。
- **反编造外部链接**：`QuoteVerifier.detect_fabricated_links` 具备否定语境识别能力，拦截正文捏造的外部 DOI 或 URL，同时不误伤“原文未提供 DOI”这类诚实披露。
- **未报告与多源冲突**：原文未报告的指标记为 `not_reported`（绝不填 `0`）；两处数据冲突时并列双方逐字引文并登记 `source_conflict`，绝不静默取平均或择一。
