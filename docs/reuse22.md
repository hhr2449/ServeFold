# 复用同一派发或完全相同的提案

适用于带内置派发器的 sweep，输入和基线与 [选宽示例](spec22.md) 一致。用新的输出目录，warm 是从解析状态开始、每臂都执行的完整重放。若已有同一安装物、同一计划与输入的 warm 回执，直接 compare。

```bash
sdk sweep run input/study.json live input/choices.plan reuse candidate
sdk sweep run input/study.json live input/choices.plan warm full
sdk sweep compare candidate full
sdk sweep impact candidate 3
sdk sweep generation candidate 3
```

reuse 的首次返回以及 candidate/native/proof.csv 逐臂列出处理方式。same_assignment 表示要求改派的实例恰好等于内置路由在该时刻的实际选择。same_proposals 表示从首个探测直到尝试结束，每个探测都产生了完全相同的提案序列。simulated 表示从本次派发前的原始快照继续执行。probes 是基线选宽次数。first_mismatch_step 是从 0 开始的首个不同步骤。−1 表示没有观测到不同提案，也用于不涉及起草的派发动作。

每步先用相同的已见前缀、历史接受数、竞争数和空闲页，计算原规则及候选规则的全部提案。候选没有访问目标的接口。若提案相同，授予需求和计费相同，固定目标带的退役结果相同，后续可见状态因此保持一致。只在所有步骤均相同、至少探测了一次时复用。宽度相同而标签不同也要重算。这个判断不能用于有外部副作用、切换规则会改变目标分布或切换本身有额外建模代价的系统。

复用臂以完整基线文件或其前缀作为内容，单独写变化的动作记录。原始目录不可分拆。使用 sweep restore 可以物化一臂，使用 sweep compare 核对所有臂的逻辑字节、摘要和首差。复用不会取消强制动作标记，也不能将这类臂当作部署基线。
