# 从固定到达对照恢复一次选择

如果已有按基准时刻发出的 J1 改派结果，先检查每一项是否必须重算。下面的完整例子使用安装包里的多父树。P 为安装目录的 libexec/servefold，S 为 bin/servefold。已有合规回放时只需最后一条命令。

```sh
cp -r "$P/examples/j1_23/parents" my-case
cd my-case
"$P/bin/servefold" --pack tree.txt input.kvt 1
sed -i 's/tree\.txt/input.kvt/' base.json frozen.json
"$S" j1 --config base.json --out base
"$S" j1 --config frozen.json --out frozen
python3 -I -B "$P/python/recover_tree23.py" base.json frozen.json --ttft-ns 6000000 --e2e-ns 12000000 --out corrected
```

需要同版生成的树记录。保留 identity.json、arrivals.csv、requests.csv、decisions.csv、summary.json 和 events.csv。若旧档没有 tree_tables，按原配置重建基准和固定对照两臂。不要附加重排的 ids.csv。可用 --ids 提供原树的同一物理行序映射。映射不符时无法保证改派对象，恢复器将拒绝评分。

基准应为无 override 的 parents。可以在 frozen.json 后面追加多个固定对照的配置文件，各自从同一基准冻结到达并只改一处派发。每份 JSON 和同名去后缀的输出目录相邻。限同一份可信原生 KVT1 树、相同配置、同一 J1 程序、无取消且全员完成。若用户已有单独的外生 CSV 或者未完成者，请先用 [check_tree23.py](check_tree23.md) 核对，不直接混入恢复。每人实际到达必须与发送同刻。--ids 可传树行到外部身份的 CSV。

corrected/summary.json 中序号 0 指基准，其后按输入顺序。每项列出核对前后的同时达标者、绝对排空、付费字节和首差。排序依次最大化联合人数、最小化排空与字节，完全平局取在前者。frozen_choice 为原固定对照推荐，choice 为核对后推荐，restored/lost 是从前者换到后者的真实得失。feasible 检查是否达到 --required-percent（默认 95），无可行项时 choice 只是最接近的参照。

* reuse 表示到达序列与稳定顺序均符合本臂父任务实际完成和工具等待，可直接沿用原回放的逐人记录，原始事件仍有 frozen_arrival 标记。
* rerun 表示在 audit-N 中发现违反屏障或顺序。重算从冷启动开始，生成 input.kvt、live-N.json 和 live-N 原生目录。首差指首次需要对执行作区分的时刻，没有以错误后缀修补过的时间戳。

已有缓存页、链路、排队和决策都取原配置。工具用于接手现有固定对照；若只想看一次从头生成的三臂，直接用 [compare_arrivals](parents23.md)。
