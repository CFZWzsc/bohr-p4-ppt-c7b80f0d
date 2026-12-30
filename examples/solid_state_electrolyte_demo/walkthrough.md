# 离线合成示例演练说明（Synthetic Demo Walkthrough）

> 说明：本目录全部数据为离线合成示例（固态石榴石电解质 LLZTO 案例），仅用于演示首轮确定性接口调用与自检验证，绝非正式评测案例或预制答案。

## 调用步骤

```bash
# 1. Turn 1：单命令全量构建（100% 独立产出 deck.pptx、deck.pdf、预览、伴生日志、brief.md 与 result.json）
python3 -B /skills/weekly-skill/scripts/foundry_cli.py run-all \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out

# 2. Turn 4（可选）：写入 <= 2,500 B /tmp/demo_work/agent_overlay.json 后无损合入并终审（无补丁时保留 Turn 1 产物）
python3 -B /skills/weekly-skill/scripts/foundry_cli.py finalize \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out --autofix

# 3. 只读复核（写出 verify-report.json，不改写 result.json）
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
