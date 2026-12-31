# 离线合成示例演练说明（Synthetic Demo Walkthrough）

> 说明：本目录全部数据为离线合成示例（固态石榴石电解质 LLZTO 案例），仅用于演示三步快收敛接口调用与自检验证，绝非正式评测案例或预制答案。

## 调用步骤

```bash
# 1. Step 1：一键完成基线成稿（>=6 页母版继承 deck.pptx + PDF/PNG + 正向 result.json）并输出 <=4.5KB 简报
python3 -B /skills/weekly-skill/scripts/foundry_cli.py run-all \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out

# 2. Step 2（可选学术润色）：阅读 /tmp/demo_work/pc7b_brief.md 与 pc7b_chunk_01.md 后，
#    单次写入 <= 8,500 B 的 /tmp/demo_work/pc7b_slide_slots.json（含精炼标题、要点、引文与内嵌 speaker_notes）

# 3. Step 3：无损合入精炼内容、重跑 C01-C11 核验、同步 64 位 SHA-256 并输出完整核验回执
python3 -B /skills/weekly-skill/scripts/foundry_cli.py finalize \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out \
  --autofix

# 4. 只读复核（写出 verify-report.json，不改写 result.json）
python3 -B /skills/weekly-skill/scripts/foundry_cli.py verify \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out
```

## 示意产出节选（示例数据）

```json
{
  "case_id": "demo-garnet-llzo-2026",
  "status": "answered",
  "compliance_checks": {
    "file": "slide-export-checks.json",
    "passed": 11,
    "total": 11,
    "failed": [],
    "manual_confirmation": {
      "status": "pending_human_review",
      "confirmed_by": null,
      "confirmed_at": null
    }
  },
  "exceptions": []
}
```
