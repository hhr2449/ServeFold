# Trace an original request from a frozen routing decision

Use the Python environment and version that produced the study. Both the included workload and a Qwen B window work without the original CSV after the study has finished. Run the following in a new directory after installing to sf.

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" experiment --config "$P/examples/experiment23/inflight.json" --out lab > result.json
"$S" diagnose23 lab --window 1 --off compute --on reuse --request return-first --source-row 5 --out why
~~~

Open lab/report.html to see the locked policy. Open why/report.html to see this request under four histories. Check why/indexed.csv for the same analysis on every input identity. The supplied name and zero-based source row must both match the selected window. Either identifier alone also works. A local request number cannot identify a request across windows.

~~~python
from servefold import diagnose23
result = diagnose23("lab", "why-sdk", window=1, off="compute", on="reuse", request="return-first")
print(result["locked"], result["cells"]["on"]["outcome"])
~~~

For a completed [Qwen B study](experiment23.md) in qwen, use the following command.

~~~sh
"$S" diagnose23 qwen --window 2 --off off-3-least --on link-3-least --source-row 153621 --out why-qwen
~~~

The command verifies the frozen study and both natural CSV bundles, including resource events, slices and the joint score. A and D are the natural policy executions. B and C hold dispatches to their observed assignments. They estimate path-dependent differences after the fact. No diagnostic row enters the deployment ranking. Compare the two paths in [the decomposition guide](explain23.md). Only position-clock candidates that differ in link settings are supported. Use the default stepping mode. The separately observed dispatch intervention is excluded from all four cells. For that comparison see w1/impact.csv in the example.

## 从选型追到同一请求

先看 lab/report.html。每个可配对窗口都有一条归因命令。STUDY 指向报告所在目录。原始身份来自对应窗口的 input/ids.csv。source-row 从 0 起，不含 CSV 表头。锁定的策略可以在留出窗失败，仍可分析该窗。两条原始路径的 CSV 和达标人数必须与档案吻合。why/report.html 对照同一人的首词和完成时限，列出所属或命中过的远端页对应传输、时间片和并发流数。why/diagnosis.json 记录首个资源差异、匹配表摘要和请求事件。两条固定派发路径仅供事后解释。原实验里单独指定的改派另看 lab/w1/impact.csv。

如果想追查一次估价错误，用 [reprice](reprice23.md) 另开 J1 场景。若要比较历史设备观测，用 [paired23](paired23.md)。两项都不作为本次四格的新真值。
