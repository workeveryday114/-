# 灰度/构图确定性审计（无模型调用）

- images: 8
- PASS: 8
- WARN: 0
- FAIL: 0

- 平均亮度 mean: 0.8940（0.824–0.957）
- 对比度 p95-p5: 0.6613（0.341–0.965）

## 规则
- 角色内 robust z（median/MAD），|z|>3.5 才报灰度异常；避免把合法深色场景全报错。
- 未提供模范图；只用批次内 robust profile。
- 过曝：mean>0.978 且 contrast<0.25。
- person: bottom ink ≥0.045, width_fill ≥0.50；object: bbox_fill ≥0.18；非场景 border_white ≥0.90。
- 同名精确重复视为设计；只有不同名的精确重复才 WARN。

## WARN/FAIL

