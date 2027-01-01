# More installed studies / 更多独立样例

Use a fresh working directory for these examples. S is the absolute path to sf/bin/servefold and P to sf/libexec/servefold. Each study uses its own input unless the commands explicitly pass a result directory. To review the main transfer experiment see [the task guide](tasks23.md).

## Device evidence on a CPU / 离线复核历史设备证据

~~~sh
"$S" fitclock23 "$P/examples/f23" "$P/examples/f23/training.csv" fitted > calibration.json
cmp fitted/tp1.txt "$P/examples/f23/adapt.txt"
"$S" paired23 "$P/examples/f23" --group holdout --candidate fitted > fitted-review.json
"$S" budget23 "$P/examples/f23" --explain capacity conv15031 > people.json
"$S" fitclock23 "$P/examples/f23" "$P/examples/f23/tp2-144.csv" --inspect --environment "$P/examples/f23/tp2-machine.json"
"$S" overlap23 "$P/examples/f23" > resources.json
"$S" align23 "$P/examples/j1_23/observed/strict.json" strict
"$S" align23 "$P/examples/j1_23/observed/study.json" shared
"$S" paired23 "$P/examples/f23" --group contrast > contrast.json
"$S" paired23 "$P/examples/f23" --group holdout > transfer.json
"$S" review23 "$P/examples/f23" > holdout.json
"$S" budget23 "$P/examples/f23" --decide capacity conv15031
"$S" budget23 "$P/examples/f23" --decide capacity conv15031 --first -5005724 216
~~~

The first replay differs at 285997617 ns. Enabling same-batch dependencies matches 438 grant records at observed times. The two-replica prediction and the separate five-window serial decoder use different observations. See docs/align23.md, paired23.md and holdout23.md in the installed docs directory. These are recorded results.

仅切换同批依赖可消除实测时刻重放中的首差。双副本选择和串行解码复核各自使用独立数据。四窗每窗核准一臂时 adapt、pooled 各选对 3、2 窗，前二核准两者都选对 4 窗。

## Optional independent examples / 其他独立入口

~~~sh
"$S" experiment --config "$P/examples/indirect23/input.json" --out queues > queues.json
"$S" diagnose23 queues --window 1 --off local --on copy --source-row 7 --out indirect
"$S" j1 --config "$P/examples/j1_23/parents/compare.json" --out compare
"$S" check-tree23 compare/input.kvt compare/frozen barriers
"$S" slo-tree23 compare --ttft-ns 6000000 --e2e-ns 12000000 --nearest > choices.json
"$S" j1 --config "$P/examples/j1_23/parents/reversal.json" --out reversal
"$S" j1 --config "$P/examples/j1_23/rescue/base.json" --out timeout
"$S" j1 --config "$P/examples/j1_23/rescue/live.json" --out rescued
"$S" sweep23 "$P/examples/sweep23/config.json" sweep > static.json
"$S" frontier23 sweep --through loose > early.json
"$S" frontier23 sweep > all-limits.json
"$S" select23 "$P/examples/j1_23/segments.json" segments --method splice --lanes 2 --verify
cp -R "$P/examples/j1_23/parents" parents
( cd parents && for x in base live frozen; do "$S" j1 --config "$x.json" --out "$x" || exit 1; done )
"$S" select23 "$P/examples/j1_23/select.json" decision --verify
"$S" experiment --config "$P/examples/f23/phase.json" --out phase > phase.json
"$S" j2 --config "$P/examples/j2_23/online.json" --out two
"$S" j2 --config "$P/examples/j2_23/slot.json" --out one
"$S" j2 --config "$P/examples/j2_23/shared-fit.json" --out fit
"$S" j2 --config "$P/examples/j2_23/uplink0.json" --out split0
"$S" j2 --config "$P/examples/j2_23/uplink1.json" --out split1
"$S" j2 --config "$P/examples/j2_23/masked.json" --out fifo
"$S" j2 --config "$P/examples/j2_23/observer0.json" --out west
"$S" j2 --config "$P/examples/j2_23/observer1.json" --out east
"$S" j1 --config "$P/examples/j1_23/reprice.json" --out repriced
"$S" experiment --config "$P/examples/experiment23/study.json" --out study --stop-after-development
"$S" experiment --resume --out study > result.json
"$S" experiment --replay study --out independent
"$S" experiment --config "$P/examples/experiment23/pressure.json" --out contention > contention.json
"$S" online --config "$P/examples/online20/completed23.json" --events --override '{"id":2,"instance":1}' --out online > online.json
"$S" experiment --config "$P/examples/experiment23/tp1.json" --out tp1 > tp1.json
"$S" j2 --config "$P/examples/j2_23/migrate.json" --out migrate
"$S" j1 --config "$P/examples/j1_23/study.json" --out boundary
"$S" j2 --config "$P/examples/j2_23/compete.json" --out split
"$S" j2 --config "$P/examples/j2_23/staging.json" --out cycle
"$S" explain23 "$P/examples/explain23/study.json" decomposition > explain.json
"$S" transfer-grid23 "$P/examples/j1_23/thresholds.json" thresholds > grid.json
"$S" j1 --config "$P/examples/j1_23/alias.json" --out same-batch
"$S" queue23 "$P/examples/f23/current.json" "$P/examples/f23/pd.json" > queue.json
"$S" risk23 "$P/examples/f23/current.json" "$P/examples/f23/pd.json" > risk.json
"$S" prepare23 --config "$P/examples/experiment23/study.json" --out frozen
"$S" audit23 "$P/examples/audit23/choice.json" audit.json
"$S" device-quote "$P/examples/f23/kv.json" 448 --receive-ns 50000000 --free-ns 90000000
~~~

## Existing two-window workflow / 旧版两窗重放

~~~sh
R="$P/examples/research22"
"$S" research --config "$R/two-windows.json" --trace "$R/two-windows.csv" --out old --html old.html > old.json
"$S" export old/cross --out cross.zip
python3 -I -m zipfile -e cross.zip cross
echo '{"w0":"old/w0/input/trace.csv","w1":"old/w1/input/trace.csv"}' > traces.json
"$S" replay cross --trace traces.json --out checked
~~~

The preparation step binds beta-00 to row 6 of the source, local ID 0 of window 1. See frozen/w1/input/ids.csv. Audit returns partial with two measured winners. The price is a historical model in a restricted domain. Replay uses normalized windows. The expected number of checked files is 44.

Inspect why/report.html for the four transfer controls and original request. See docs/diagnose23.md in the installation. The price example changes only the quote.

打开 contention/report.html 及 study/report.html 检查选型和单点改派。详见 sf/libexec/servefold/docs/experiment23.md。J1 采用合成位置时钟，J2 是独立的分离服务示例。安装后用 sf/bin/python -I 调用 servefold.prepare23(config,out)、servefold.audit23(config_dict) 及 servefold.quote23(model_dict,kv,target)。跨窗重放验证历史原始身份摘要和本次逐人行为，不重建原始 CSV。

The finite staging example is deliberately blocked. See docs/queue23.md in the installed resources. Queue and sensitivity forecasts use paired historical residuals. To run on a separately obtained Qwen B file, see docs/experiment23.md. No public dataset is required for the commands above.

暂存队列示例将返回 blocked，这是有意保留的依赖环。queue23 和 risk23 分别给出中心预测与开发残差敏感性，未在本机执行模型推理。外部 Qwen B 文件仅用于可选公开研究。
