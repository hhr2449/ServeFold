# 给已有训练分组改派一个样本

先按安装包 [分组选型说明](../experiments/workflow22/packed23.md) 输出 groups。已有该目录时不必重新生成。保留 timing.json、decision.json、KVT、图、身份和两份标准表。运行前先核对原决策摘要。下面取第 0 格，把示例首个用户 0/3/0/0/0/0 改到副本 1。P 指向安装目录内的 libexec/servefold。

```sh
python3 -I -B "$P/python/tree_workflow23.py" groups whatif --cell 0 --target 0/3/0/0/0/0 --instance 1
```

使用自己的输出时，将 --target 换成 groups/ids.csv 的 external 原值。编号从 0 开始。只看跨入口对齐可以同时省去 --target 与 --instance。Python 入口为 tree_workflow23.run(workflow,out,cell=0,target=None,instance=None)。新目录不得已存在。

1. 从 decision.json 核对所选格的原始身份、图、KVT 和标准表摘要。保留全部提示键，将图的边写进同一 KVT，同时还原 ids.csv 的保底时刻和用户行号。原件不改。
2. 用相同的副本数、页数、批量、步预算、路由在 J1 中运行。检查 alignment.json 的逐人九列与派发七列，派发保持原顺序。若有差异，保留首差并停止改派。base 目录中的事件可定位同批依赖何时才对外可见。
3. 改派后沿用原到达做一次固定对照。checked/audit-1/barriers.csv 对每个父重算屏障。只有同一物理行、程序和原生树的成功派发序列完全相符才会复用。否则从相同冷启动运行 checked/live-1，保留首个需要重新执行的位置。
4. 用 selection.json 按原工作流的联合时限、占比、总副本时间、末词延迟 p90、原顺序比较基准与这一次改派。两者都未过线时 selection 为 null。frozen_selection 为未经核对的选择。actual 的 lost 与 recovered 给出用户键。checked/summary.json 另列按人数优先的诊断排名。

本入口针对 packed 输出中有组内共享提示的静态图，2 至 4 个副本。逻辑通道上的下一组要等上一组全部完成。使用位置时钟和 J1 的 batch_alias，不开迁移、取消、延迟反馈或生成页共享。每位的输出长度仍按输入记录。组内共享与通道是模型条件，原始日志未给出工作流的真实调度时刻。只比较同一格的两种动作，不改变原有其他部署的排名。

first.expected 根据固定回放自身的父完成推导，表示原表违反了哪条释放条件。闭环重算会改变排队和父完成时刻，真正的后继时刻请看 checked/live-1/requests.csv。没有首差且完整、同序的原生树通过回执核对时，使用 frozen 的已核结果。
