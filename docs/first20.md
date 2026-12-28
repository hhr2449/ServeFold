# 按用户给定的网格顺序选第一个可行项

原生 servefold-cluster 的 kv-limit、kv-branch、kv-frontier、kv-frontier-sample 或 kv-frontier-deep 摘要调用末尾可以加 `--first20 TTFT_NS E2E_NS`。两个时限为非负整数，分别检查最近秩 p90，等于门槛即满足。输入仍为完整网格，映射与逐请求输出两个位置均传 `-`。可以用常规输入文件重定向。

```sh
make bin/servefold-cluster
python3 -B tests/first20.py /tmp/first-example
```

stdout 逐项输出实际检查的前缀，保留 ordinal 和 reuse_of。stderr 的末行 JSON 给出 first_feasible，按 0 起始编号；无解为 null。searched 是检查过的格数，含证书复用。只在一个配置已完整模拟、两个门槛均通过时退出。先前可复用结果必然已经检查且不可行。未访问的尾部不解析。按资源费用递增提供候选，即可用首个可行项找最低费用。无解返回成功退出和完整搜索记录。该命令不对单个未完成的配置做近似裁剪。
