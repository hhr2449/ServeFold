# WEKA 长路径的可选紧凑表示

WEKA 转换器先离线读取整棵树。它比较同一作用域内的其他请求来识别前导请求（preamble），再根据提示前缀与调用时刻推断会话、屏障、汇合和可共享范围。图、发送时间下界与页字典固定后，实际派发才按模拟中的父项完成、可见缓存和各副本积压在线决定。压段需要看到全部路径的切点，不能据单条新到达请求决定哪些页将永不共享。

从 workflow22 的 WEKA 命令开始，在另一个新目录加 `--paths23`。只改变 KVT1 内连续整页的存储，同一原始页号仍代表同一位置。步进法和 `--graph23` 均可用。不可与 `--external` 或 `--private` 同用。POLARIS 另有 `--labels23`，两个输入开关各限一种数据格式。

~~~sh
python3 -I "$P/experiments/workflow22/workflow.py" weka "$INPUT" weka-runs \
  --start 3 --count 2 --slo 6000 33000 --paths23 --graph23 \
  --cell 2,least,32768,24,768 --cell 2,kv,32768,24,768
~~~

每条路径先保留页号连续的半开区间。汇总所有路径的首、尾与跳号边界，按这些边界把字典切为互不重叠的段。任一区间恰由若干相邻整段组成，依次展开可恢复原页序列。每个候选复用同一输入文件。路径分叉多、共享段短、候选少时，先用一份有代表性的输入对照。小窗口中读取 Parquet 的时间可能大于所有原生执行时间。

首用时保持同一批原件与相同网格，另做一次默认输出。对照 ids.csv、interaction.txt、每格 requests.common.csv 和 decisions.common.csv，逐字节相同。decision.json 中 source.task 是 KVT1 的文件摘要，会随页段编码改变。其余字段应相同。timing.json 记录 paths23，组合时另有 method。保留两组文件各自的完整摘要。
