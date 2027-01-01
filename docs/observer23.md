# 网络日志相同，哪台 P 应该增加出口

安装后使用包内的程序 S 和资源目录 P。两个配置共用同一份五行 CSV、相同价格和候选次序，唯一变化是 observer 由哪台 P 处理。这位请求只要首词，不发送 KV。

~~~sh
"$S" j2 --config "$P/examples/j2_23/observer0.json" --out west
"$S" j2 --config "$P/examples/j2_23/observer1.json" --out east
for arm in p0-coupled p1-coupled
do
  for table in commands slices service reservations
  do
    cmp "west/$arm/$table.csv" "east/$arm/$table.csv"
  done
done
~~~

每个窗有两个等价预算。split0 给 P0 两条通路，P1 一条。split1 相反。两个 P 各两页，各有一笔在 0 ns 到且去 D0，另一笔在 1 ns 到且去 D1。每批预填与解码各需 1 ns，独占传一页需 4 ns。时限为到达至首词 6 ns、至末词 11 ns，全员均须达标。

| 观察者所在源 | 拆 P0 的观察者首词延迟 | 拆 P1 的观察者首词延迟 | 唯一全通过方案 |
|---|---:|---:|---|
| P0 | 4 ns | 7 ns | split0 |
| P1 | 7 ns | 4 ns | split1 |

原有四人均达标。拆开时第一笔 5 ns 发布，同时释放源页。共用时第一笔独发 1 ns，随后两笔在 [2,8) 平分。第一笔在 8 ns 才发布并释放源页。2 ns 已到的观察者须等到有空页，再花 1 ns 给出首词。到达改为 12 ns 时均已解锁，两项并列。

先看两个目录的 explain/result.json，再看 explain/requests.csv 中的 observer。用 admissions.csv 的 unlock_id 在 transfers.csv 查发布和释放时刻，contention.csv 列共同付费的另一人。配对比较两个窗时，同一方案的命令、切片、逐跳和预留完全相同。远程四人的 requests.csv 各字段也一致。任何只使用上述网络记录、部署参数与固定平手顺序的确定性选择器，两次输入相同，不能同时给出两个不同的唯一赢家。两窗还存在一个可见差别，即等待源页的本地请求落在哪台 P。

其他输入和诊断合同见 [共同通路的选型](pdcompare23.md)。
