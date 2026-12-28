# 在离线包中复算实机决策

随包 examples/f22/holdout.json 存放五组 23 道同输入选型题。每道题有候选、预测方法和实际测得的时延。每人两个整数，依次为 TTFT 和 E2E，单位 ns。任务内按原请求对齐。可以改变验收时限和决策规则。无需设备、外网、模型权重、第三方库或原始设备日志。复算既有观测不能生成新设备或新配置的预测。

|套件|比较内容|题数|
|---|---|---:|
|g2|两个副本上的策略，含私有和共享请求、两档页数|8|
|host-a、host-b|相同输入与单池预测在两台主机上分别评分|各 4|
|feedback|完成后发布与双副本路由|4|
|capacity|单池在 144、216、288 页中的选择|3|

保留每组的 primary、seal 和 capture。默认使用该批次的主预测。两台主机单列，同一型号的跨主机证据不用于证明跨硬件型号成立。选择时只看预测，随后以同规则的实测最佳为参照。成本以页数或 p90 E2E 表达。

## 原始门槛

从含 sf 的目录执行，输出文件请使用新路径。

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" holdout "$P/examples/f22/holdout.json" --rule joint --out joint.json
"$S" holdout "$P/examples/f22/holdout.json" --suite feedback --rule fastest --out fastest.json
~~~

缺省首词 900 ms、完成 1400 ms。joint 要求至少 90% 的请求同时满足两条上界。p90 分别比较两列的第 ceil(0.9 n) 个值。fastest 不过滤时限，只按完成时延 p90 选择。容量题通过过滤后取最少页数，路由题取最低 p90 E2E，平手按 rr、least、kv 顺序。空选择用 null。correct 包含双方都拒绝的情形，另报 both_infeasible。unsafe 为预测放行的选择在实测下不合格，miss 为实测有解但预测拒绝。extra_pages 和 regret_ns 只对实测合格的选择计损失。每组同时查看这几项，避免把误放的空损失当作无代价。

## 已观测的口径分歧

~~~sh
"$S" research --config "$P/examples/research22/capacity.json" --out study-capacity
"$S" report --run study-capacity --out capacity.html
~~~

打开 HTML 查找 82-u。该题是读过观测后选择的边界样例，两个时限为 825622153、1558765762 ns。对 144 页候选可单独复算。

~~~python
import json
from pathlib import Path
import servefold as sf

root = Path(sf.__file__).resolve().parents[1]
data = json.loads((root/"examples/f22/holdout.json").read_bytes())
observed = data["suites"]["capacity"]["groups"]["82-u"]["actual"]["144"]
first = {i for i,(t,e) in enumerate(observed) if t > 825622153}
end = {i for i,(t,e) in enumerate(observed) if e > 1558765762}
print(first, end, len(observed)-len(first|end))
for rule in ("p90","joint"):
    r = sf.holdout(data,suite="capacity",rule=rule,ttft_ns=825622153,e2e_ns=1558765762)
    print(rule,[(x["choice"], x["best"]) for x in r["groups"] if x["task"]=="82-u"])
~~~

两个集合各有两人且不重叠，联合达标 32 人，要求至少 33 人。分别看 p90 得到 144 页，按同一请求的联合规则得到 216 页。用户可复制 capacity.json，修改 manifest 为 holdout.json 的绝对路径和两个时限，用新结果目录检验推荐随门槛的变化。scores.json 保存两种规则的逐候选达标数。report 会核对研究索引、锁和列出的产物，再写独立 HTML。可在离线机器打开，摘要验证以已保存的可信索引为依据。
