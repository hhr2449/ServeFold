# 从分组长度选择副本池

在 Linux 或 WSL 安装后，从新的工作目录执行。需要 Python 3.11 或以上的标准库。随包合成输入含四组、十人、十二条依赖边。无须获取外部数据。

~~~bash
SF="$PWD/sf"
W="$SF/libexec/servefold/experiments/workflow22"
cp "$W/packed23.jsonl" my-groups.jsonl
python3 -I -B "$W/workflow.py" packed my-groups.jsonl groups \
  --count 4 --lanes 2 --slo 250 23000 \
  --cell 2,least,512,8,256 --cell 2,kv,512,8,256 --graph23
~~~

先看 groups/decision.json。样例两项都达到 10/10，都是 4,256,593,628 副本纳秒，末词 p90 也相同。平局按输入顺序取第一项 selected=0。若 selected=null，reference 只用于查原因。查看 groups/ids.csv 和 groups/c0/requests.common.csv 的同一 id，再去 decisions.common.csv 按 id 找派发。派发表按时间排列。c0 代表第一项。hit 是实际重用的位置数，visible_prefix_pages 是派发时可见的整页数。

## 替换数据

每行一个训练组，沿用样例的 JSON 字段，建议一行从一个采样组直接导出。--start 从零数物理行，--count 数连续组，保留组内全部样本和原顺序。行内给出非负整数 step、rank、dp_rank、local_index、tp_rank。只接同一步、tp_rank=0、validate=false，前四项合在一起必须唯一。input 正整数，output 为每件样本正输出长度，n_sampling 等于列表长度，可变组宽。每人输入加输出不超过 262144。每个部署池的可用页必须能容纳最长请求。只按原件提供的组身份共享已知相同的完整提示页，每页 16 个位置。输出尾部和跨组都按私有处理。长度相等不足以跨组共享。改文件或参数后换新输出目录。

--lanes 是实验条件。窗口内按原顺序轮流分配通道，首批各组在零时释放。下一组等待同通道上一组全部实际完成。样例第 3 组等待第 1 组的 3 人，第 4 组等待第 2 组的 2 人。要所有组同时释放，令通道数等于组数。另加 --private 可测全私有条件。--cell 依次指定副本数、派发策略、每副本可用页、批量和每步位置预算。费用按副本数乘排空时刻，不按卡型换算。默认要求至少 95% 的人同时满足首词和末词时限，--slo 均为毫秒。

## 选择实现

仅有长度时无需排序 token，--labels23 只接受共享的 POLARIS。--graph23 适用于内置的静态依赖图，可在首次使用新输入时去掉此参数、另取输出目录，比对 decision.json。长且私有的生成尾部最可能受益，短树会有额外开销。两条路径都按原图实际完成触发，不支持 J1 显式传输干预或自定义回调。图上有实际等待观察时，请改用 [父依赖](../../docs/parents23.md) 明确指定。只有长度的组日志无法给出观测到达或真实跨组前缀。

Packed lengths are sufficient for a local what-if study. Input group membership and lengths are observed. The lane barriers, routing, page-sharing assumptions and position clock are experiment choices. This example runs fully offline. For other source formats, see [workflow inputs](README.md).
