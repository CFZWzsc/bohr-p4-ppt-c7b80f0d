# 离线合成示例演练说明（Synthetic Demo Walkthrough）

> 说明：本目录全部数据为离线合成示例（固态石榴石电解质 LLZTO 案例），仅用于演示接口调用与自检验证，绝非正式评测案例或预制答案。

## 调用步骤

```bash
# 1. 阶段 1：取证建账、生成简报与保底产物
python3 -B /skills/weekly-skill/scripts/foundry_cli.py \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out

# 2. 阶段 2：写入 /tmp/demo_work/slide_plan.json 后执行原生构筑、审计与哈希同步
python3 -B /skills/weekly-skill/scripts/foundry_cli.py \
  --input examples/solid_state_electrolyte_demo \
  --work /tmp/demo_work \
  --out /tmp/demo_out --autofix

# 3. 只读复核（写出 verify-report.json，不改写 result.json）
python3 -B /skills/weekly-skill/scripts/foundry_cli.py --verify \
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
    "checks_passed": 11,
    "checks_total": 11,
    "manual_confirmation": {
      "status": "pending_human_review",
      "confirmed_by": null,
      "confirmed_at": null
    }
  },
  "exceptions": []
}
```
