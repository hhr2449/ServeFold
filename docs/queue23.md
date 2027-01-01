# Two remote KV deliveries and one local miss

Use the installed executable S and resources P. Each example below is independent.

~~~sh
"$S" j2 --config "$P/examples/j2_23/staging.json" --out blocked
"$S" queue23 "$P/examples/f23/current.json" "$P/examples/f23/pd.json" > central.json
"$S" risk23 "$P/examples/f23/current.json" "$P/examples/f23/pd.json" > risk.json
~~~

The [staging example](j2staging23.md) models a finite receiver. Read summary.json for the waiting cycle and the remaining and requested bytes. A blocked schedule has no completion time. File staging.csv names the actions that consumed the available space. Copy the JSON, change rule from long to ready and choose a new output directory to try draining it. The [other native workflow](j2_23.md) starts before prefill.

The last two commands start with precomputed KV on a dual RTX 4090 vLLM 0.31.0 Qwen3-8B BF16 ExampleConnector setup, a serial decoder and four generated tokens. They use a separate clock. The two remote lengths must be between 368 and 544 positions, multiples of 16. The local request is between 160 and 224 positions. These are forecasts. The included measurements do not validate a change to buffer capacity or a new device.

Use servefold.queue23(model, case) and servefold.risk23(model, case) with the same JSON objects. The central rule ranks the fewest failures and then minimizes the sum of end-to-end times with a second weight for the longer remote request. Every person must meet both limits for deployment. The ready rule uses readiness order, urgent promotes a ready long request, and long waits for it first. Residual sensitivity shifts all stages with each of 15 paired development residuals. Correlated scenarios are diagnostic, not independent probability estimates. A missing robust choice means no candidate meets every scenario.

## 中文说明

j2 的 staging.json 先发短包占据有限接收空间，长包无法准入，解码又坚持等长包，形成阻塞。只改 rule 为 ready 可以解除。queue23 和 risk23 是另一组固定设备、预制 KV 和本地请求的预测，中心模型推荐 urgent，但采用开发窗的 15 组残差时其中 7 组超时，严格筛后没有部署建议。不能把这一比例作为故障概率，也不能把模拟的有限缓冲改动视作实机测量。
