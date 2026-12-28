# 双副本实机上的单次选择与风险核算

本例读取双卡同步控制记录。请设置 DATA 指向自行提供原始计划和配对设备归档的目录。安装目录 `SF` 下使用 experiments/online22，源码目录可直接设置 `app=experiments/online22`。只需 Python 标准库。每次选择都限定在一个任务键下，身份为计划摘要、归档摘要、任务名、任务内行号。

```bash
app="$SF/libexec/servefold/experiments/online22"
plan="$DATA/tasks.json"
raw="$DATA/trigger01.tar.gz"
mkdir result
python3 -I -B "$app/real.py" export "$plan" "$raw" result/views.json
python3 -I -B "$app/real.py" choose result/views.json result/choice.json
python3 -I -B "$app/real.py" measure "$plan" "$raw" result/views.json result/choice.json result/risk.json
```

第一步只输出各机看到的未完成数、页数、本次提示长度与此前落点及其提示和可见命中。第二个进程只收到剥离后的输入文件。它按最近若干次派发估计在途工作量，未命中位置最少者优先，平手取 KV。选择文件以排他写入封存，附程序和视图摘要。将命令打印的选择摘要留在本地。第三步核对来源和封存关系，才加载两臂物理帧和实际响应，逐人按计划到达计算首词 900 ms 和 E2E 1400 ms。

先看 strict。两端已派历史、可见状态、物理前缀或报告数不符时保留 unpaired。对齐后先比较同人达标数，平手才看 E2E90 和总时间。outcome 为 neither 时两种落点都未让九成人合格。people_base_then_alt 中每位依次给 KV、改派结果，lost 和 recovered 只在任务内使用。固定切点和自然首触发分列。文件只读回已发生的两臂，无法生成第三种未实测动作。同人时限不等于内容一致性。
