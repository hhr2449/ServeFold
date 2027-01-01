# Host resource times · 主机服务重叠

~~~sh
"$S" overlap23 "$P/examples/f23" > resources.json
~~~

This is an offline analysis of the same 15 arms and 45 request records used by review23. The model and candidate paths are checked before opening observations. Communication lasts from sent through received. Decoder occupancy starts when the decoder accepts the work and ends at released. For each arm a timestamp scan counts each resource at most once. Every interval includes its left edge and excludes its right edge.

For an arm, divide transfer_ns, decoder_ns or overlap_ns by end_ns to get the occupied fraction of that window. active_ns equals transfer_ns plus decoder_ns minus overlap_ns. The remainder from the start of the window is idle_ns. The mean absolute error in ns is absolute_error_ns divided by measured_arms. Comparisons use the staged model.

两份预制 KV 经同机 AF_UNIX，单 D 串行服务并接收本地请求。后验分账以发送到收齐、解码端接手到释放为两个区间。服务同时在途包括等待、校验和清理环节，不能当作 GPU 核函数并发率。每窗每条策略独立核算，同一笔时间即使有两份传输也只算一次。同一组五窗设备记录不增加独立留出。
