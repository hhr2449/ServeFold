# 两个预制 KV 包与一个本地请求

安装根目录为 P。Python 3.10+，使用本包的 device23、queue23 和 device24。

```sh
X="$P/examples/f24"
python3 -I "$P/python/prepared24.py" "$X/profile.json" "$X/target.json" "$X/window.json"
python3 -I "$P/python/prepared24.py" "$X/profile.json" "$X/target.json" "$X/window.json" --method pooled
```

Python 可调用 prepared24.choose(profile, target, window, method="staged")。调用者提供独立设备身份与窗口的旧栈标识。越界返回 status=refused。只支持先短后长两个已打好的包和一个本地未命中。lag 是两路开始发送的计划偏移，local_at 为本地到达时刻。按对应请求的计划时刻计算首末词。所有时间单位为 ns。独立传输，接收后单 D 串行，释放前不能开下一项。在线 P、带宽竞争、实时 Future 唤醒顺序均不在此合同内。

ready 先就绪先服务，同刻按请求号。urgent 在派发时优先已就绪的长包。long 先等长包。时钟空闲时先跳至最早就绪时刻再选，包含全部同刻就绪。按同人双限失败数、短包末词加两倍长包末词加本地末词、ready/urgent/long 排序。rank 供实测，deploy 只在预测全员通过时非空。逐臂可查 order、events、ttft、e2e、bad、priority、release。

样例分段价提名 long，去长度同样本 pooled 提名 urgent。pooled 预测两包同时就绪，若长包发送晚 1 ns，urgent 即先处理短包，提名转为 long。这是决策边界，不能把 1 ns 当作硬件分辨率。原 V23 五个已知设备窗口中，staged 选中实测最优规则 3 次，固定 urgent 4 次。两次 staged 未中均和最优臂执行同序。以每窗前两名实测后选，staged、pooled 和固定 long 后 urgent 均 5 次命中，不能据此判定模型优于简单策略。
