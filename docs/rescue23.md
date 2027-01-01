# 改派使在途请求免于超时

从可写目录用同一包的 J1 运行，S 指向安装目录内的 bin/servefold，P 指向 libexec/servefold。两份配置只差一次 override。

```sh
"$S" j1 --config "$P/examples/j1_23/rescue/base.json" --out timeout
"$S" j1 --config "$P/examples/j1_23/rescue/live.json" --out rescued
```

一棵树有四个请求，另有一个 3 号外生请求。两者共享同一页。1 收到父 0 的完成后，若在窗口的 11680153 ns 仍然在途则被取消。2 依赖 1，4 要等 1 和 2。两个副本轮询，调用顺序以实际派发为准。 

* timeout 的 transfers.csv 中，1 从副本 0 向 1 传了一半，撤销支付 2048 字节，目标没有发布。2 和 4 的 arrival_ns 均为 -1。它们没有改变轮询序号。3 同刻到达，序号为 2，留在 0 本地。
* rescued 将 1 留在 0，命中已有页，在 10720170 ns 完成。2 在 10820170 ns 到达，之后 3 的派发序号变为 3，去副本 1，搬运 4096 字节，完成时刻从 16720170 变为 28720170 ns。4 在 2 返回后就绪。五人全完成。

先按请求 ID 核对 requests.csv，再读 views.csv 的 dispatch_id。两个输出中同一序号可能已是不同的人。基准两人没有实际到达，无法用该基准冻结后继或单按排空时长推荐它。
