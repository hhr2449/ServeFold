# 如何选出部署并只重放一臂

在[离线发行目录](install31.md)安装到新目录。已有安装可直接设置 S 和 P。从源码运行时，先在源码根目录执行 `make research24`，再设置 `S="$PWD/servefold"`、`P="$PWD"`。下面使用合成纳秒时钟，可直接改本地 plan.json 的配置、候选次序和时限。

```sh
python3 -I ServeFold.pyz sf
S="$PWD/sf/bin/servefold"
P="$PWD/sf/libexec/servefold"
cp "$P/examples/study24/plan.json" plan.json
"$S" batch24 --config plan.json --out scan --implementation fast
"$S" study24 pick scan --percent 75 --out choice.json
"$S" study24 replay scan --selection choice.json --out audit
"$S" inspect24 audit/full --id join
```

四个人共享两个 P、两个 D。worker 的工具可能超时，join 必须等到 owner 完成再加 2 ns 且 worker 完成。original 采用自然派发，move 改 worker 的第一次派发，frozen 固定首次到达。smaller 只留一对工作者，extra 增加一台 D。base.slo 为所有候选共用的首词和端到端时限。要研究另一套服务目标，请改这两个值并使用新输出目录。

默认例中 original 为 2/4，move 达到 3/4。smaller 用 1P1D 也达到 3/4，所以按最少资源选 smaller。重放后 join 在 8 ns 到达、10 ns 首词、19 ns 结束。下面的 frozen 固定 10 ns 到达，比这条臂自身的就绪门限迟 2 ns。改变提示、时限或执行策略后，选择可能不同。

## 怎么读选择

每人要同时满足两项时限。75% 至少 3 人。重试仍按一个逻辑请求计，取消和未派发都在分母。只允许 split 部署，假设每台 P 与每台 D 等价。先选 P+D 最少的合格项，同档选过线人数多的，再按输入次序。frozen 只用于诊断，排除在候选之外。失败的动态臂会使结论为 incomplete，best_observed 只描述已完成项。若没有合格项，choice 为空。CLI 的 batch24 在 partial 时输出 JSON 后非零退出。用 inspect24 scan --verify 查看各臂状态。

### 总时长相同，逐人选择不同

用三人合成图只改变 D 端的就绪队列顺序，要求所有人都在 95 ms 内拿到首词并完成。下面沿用 S 与 P，在新的输出路径执行。

```sh
"$S" batch24 --config "$P/examples/study24/queue.json" --out order --implementation fast
"$S" study24 pick order --percent 100 --out vote.json
"$S" study24 replay order --selection vote.json --out details
"$S" inspect24 details/full --id r1
```

两臂都在 110,500,001 ns 排空。在 `order/comparison.csv` 中看 r1 的 `e2e_ns`。按收齐时间排序的 ready 让 r1 等到 101,500,001 ns 才完成，只有两人满足双限。按实际预留次序排序的 reserve 把 r1 的耗时缩短到 85,500,001 ns，r2 的耗时增加到 92,500,001 ns，三人都合格。在 `details/audit.json` 核对 `arm=reserve` 和 `status=matched`。

### 查阅原批次

需要复核具体候选或冻结边界，可独立运行。
```sh
"$S" inspect24 scan --arm frozen --id join
"$S" study24 replay scan --arm original --out baseline
"$S" inspect24 baseline/full --id worker
```

## 核验范围

保留整个 scan。choice.json 记录原批次回执摘要和选择口径。重放会核原版、实际程序、调用实现和逐臂文件，依原配置把 observability 改为 full、audit 改为 true。audit/full 独立执行，audit/audit.json 给出原件、重放回执和比较结果。原始图、时限或动作有变时重新 batch24。物理尝试和业务 ID 见 [读档指南](inspect24.md)。回执用作本地一致性检查，跨用户传递时另存可信摘要。

```python
# 在安装的 sf/bin/python 中使用，新建输出路径
import json
import servefold as sf
from pathlib import Path
plan = json.loads(Path("plan.json").read_bytes())
sf.batch24(plan, "sdk-jobs", implementation="fast")
decision = sf.pick24("sdk-jobs", "selected.json", percent=75)
if decision["choice"]:
    print(sf.replay24("sdk-jobs", "sdk-detail", selection="selected.json"))
```


## 从一份原始请求图到批量决策

先设置 SF="$PWD/sf"。在已安装目录旁运行。这里使用四个请求的合成图，包含父节点 a、b 共同释放的 c。若已有原始 WEKA 或 POLARIS，按 "$P/docs/workload24.md" 把完整窗口转换成 tree/config.json，将第一行的源文件换成它。公共转换另需 Python 3.11 以上、PyArrow 25 和所述相应数据，以下合成例不需要。已定价的部署和固定改派目标需要单独适配候选，以下示范用合成价、无固定目标的 split 池。

```sh
cp "$P/examples/workload24/small.json" graph.json
"$SF/bin/python" -IB - <<'PY'
import json
from pathlib import Path
cfg = json.loads(Path("graph.json").read_bytes())
cfg.update(observability="requests", audit=False)
arms = [dict(name=f"{p}P{d}D", set=dict(p=cfg["p"][:p], d=cfg["d"][:d]))
        for p in range(1,len(cfg["p"])+1) for d in range(1,len(cfg["d"])+1)]
with open("grid.json", "x", encoding="utf8") as f:
    json.dump(dict(schema="ServeFold.batch24/1",base=cfg,candidates=arms), f)
PY
"$S" batch24 --config grid.json --out batch --implementation fast
"$S" study24 pick batch --percent 95 --out best.json
"$S" study24 replay batch --selection best.json --out checked
"$S" inspect24 checked/full --verify
best=$("$SF/bin/python" -I -c 'import json; print(json.load(open("checked/audit.json"))["arm"])')
"$SF/bin/python" -IB "$P/python/audit_requests24.py" --full checked/full \
  --requests "batch/arms/$best" --export graph-projection.json
"$S" inspect24 checked/full --id c
```

95% 的四人图必须四人均同时达标。真实输入可能无解，此时保留 best.json，改用 --arm 加指定部署名进行诊断，最后一步的 c 换成实际请求名。若需不同的首词和端到端时限，在生成 grid.json 前修改 graph.json 的 slo。另见 "$P/docs/audit-requests24.md" 的八人反例，执行时换一空目录，安装路径用同一个绝对前缀。

从 i16 起，复核只采用原回执登记的表，保留按实际配置选出的观测档。选型记录逐臂回显在途策略、主机页数、路由和指定动作是否生效。重试与到达随原图重算，不跨版本移植选择。
