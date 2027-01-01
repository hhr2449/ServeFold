# 只有一到两次实测机会

安装后令 P 指向 libexec/servefold。仅需 Python 标准库。先读提名，再给第一项实测，最后用已保存的全部观测回顾。

~~~sh
python3 "$P/python/budget23.py" "$P/examples/f23" --decide capacity conv15031
python3 "$P/python/budget23.py" "$P/examples/f23" --decide capacity conv15031 --first -5005724 216
python3 "$P/python/budget23.py" "$P/examples/f23" > audit.json
~~~

前两条命令只打开 budget-menu.json。第一项为 216 页，第二项为 288 页。第一项预测可用，但旧钟 legacy 不同意。参数 --first 依次给第一项实测联合余量与目标值。余量为每人 min(首词限−实际首词，末词限−实际末词) 中第 k 大者，k 为最低通过人数。示例中第 27 人差 5005724 ns，after 为真，建议再测。最后一条才读取 budget-results.json，288 页结果过线。可把预算组、窗口名换成 contrast backlog、holdout stream4、decoder window2 或 natural code4711。

## 数据和判断

这是已揭盲实验的回顾。每个配置的单次观测供全部方法共用。0 核准时预测上线或拒绝，1 或 2 次时只在测过的合格配置中选，没有合格项即拒绝。脚本中 offers 和 decide 只用提名，check 依决定读被选臂，audit 另用整表核对。模型校准、离线推导、进程加载、预热均不在核准时长中。各组互相独立报告。

- holdout 与 contrast 分别为 V23 六窗双副本、四窗低压对照。首词 300 ms、末词 900 ms，至少九成达标，先少失败，再低平均末词，再少实付位置。核准成本为控制器窗口时间之和。model 是修订分段钟，simple 为同批次总位置价，legacy 为旧钟。contrast 的旧钟路径是事后补算。
- decoder 是 V23 预制 KV 五窗，三人均需满足 600/685 ms，失败数相同按短+两倍长+本地末词排序。按窗口到最后释放计核准成本。simple 为同标定平价。按目标比较时的单位是加权纳秒。
- capacity 与 natural 为 V22 同卡 TP1 的五个边界窗和七个自然窗，各用 144、216、288 页，首词 900 ms、末词 1400 ms，至少九成人同时满足。边界窗每窗 30 人，需 27 人。自然窗每窗 24 人，需 22 人。取最小合格页数。核准成本为每档最后一次步返回减共同原点。residual 是原模型，legacy、width、nearest 为原对手。consensus 要求四种钟一致判断可部署，预计无解时首测最大档。posthoc216 为看到数据后增设的中间档优先。
- 其余 residual 为用开发旧钟各策略的逐人 TTFT 和 E2E 有符号误差中位数修订旧价。fixed 固定首测，J1 按 pin、least、rr、kv 补第二个不同者；J2 按 urgent、ready、long 补。cheapest 在 J1/J2 按预测排空从快到慢，在页组按页数从少到多。posthoc_pairs 枚举事后最佳的固定两项，不代表事前策略。

summary 键后半部 zero、one、two、fail 分别表示直接执行、只测第一、总测前二、第一实测失败才测第二。主方法另含 before 和 after。J1/J2 的 U 和 V 来自修订前开发各臂余量绝对误差、同窗两臂目标差绝对误差的最近秩 p90。若第二预测余量低于 −U，两规则都不追加。否则，before 在预测路径不同且第一余量不超过 U 或第二有机会在 V 内追平时追加，两种机会均要求不同路径。after 在首测失败或不同路径且第二预测目标不高于第一实测目标加 V 时追加。页组 before 在任一钟反对首档时追加，after 在首档实测失败时追加。posthoc_backup 是事后提出的保底办法，仅在首测失败且至少一种估价认为第二项可行时追加。不能把开发误差的经验界当成概率保证。

exact 包括正确拒绝，usable 为实际合格的部署数，miss 为有解却拒绝。unsafe 为错误放行数，short 为错放组达到最低人数还差的总人数，worst 为这些组中最大的个人超额。cost 统一为 ns，regret 为与真实最优都可行的 comparable 个窗口的目标差之和，容量组以页为单位。gain 是前两项相对只核第一项的结果，same_path 要求两臂同序或同派发、相同实付及命中抢占口径、同词。它不能证明两次运行时钟相同。

## 判断边界

双副本和预制包的 15 个窗口里，主模型测第二项没有救回新的可行部署。三次严格第一名改善全部是同执行路径、同输出的时差。decoder 中固定 urgent 测一次严格中 4/5，模型 3/5。五个边界页窗则有两次真实救回。首测失败再补只用 7 次、32.040 秒，两个都测用 10 次、45.053 秒，均选到五个最小可行页数。固定 216 失败再升 288 也能 7 次、29.995 秒完成这一组，在七个自然窗却对两个可行窗各多用 72 页。自然窗其余五项无解，失败必追加会多测五次。

## 追到错放的请求

~~~sh
python3 -I "$P/python/budget23.py" "$P/examples/f23" --explain capacity conv15031
~~~

--explain 是事后核对，打开 budget-people.json、预测和真值，展示主模型前两项，不能与 --decide 或 --first 混用。arms 中每档给预测和实测。boundary 是按联合余量降序第 k 人，余量相同按从零开始的请求编号排序。separate 独立计算两列各自的第 k 人。令 k 为至少需达标的人数。以 J1 或页组为例，两列各自 p90 过线仍可能凑不够同一批人。部署判据始终用联合余量。focus 给出边界、最差和预测错判的个体，时长对按 [首词,末词] 排列，单位 ns。first_arguments 可核对 --first 入参，代价和变化分别见 cost_two、recovered、new_misses、changed_output。same_path 在容量组不判。

conv15031 的 216 页实测两列 p90 为 831.771/1347.549 ms，均过 900/1400 ms 的限制。8、20、25、26 号有至少一项超时，只过 26/30。第 27 名是 26 号，首词 905.006 ms，预测 848.904 ms。把每步授予换成实际记录、继续用预测价格，首词仍为 849.174 ms。clock_error 是这种条件重放减实际，path_error 是自由预测减条件重放，两者之和等于总预测误差。时钟项低估 55.832 ms，路径项低估 0.269 ms。条件重放使用真值，只用于页组定位。288 页原来四位都恢复，另四位输出有差异，整窗只按长度与时限合同解释。

同样可查 capacity conv19727、holdout stream4、contrast backlog、decoder window2 和 natural code4711。全部为旧观测上的回顾，不能以事后解释替换原提名。posthoc_backup 所要求的任一钟支持也可能漏掉唯一可用动作。
