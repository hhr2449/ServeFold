"""Compact user-facing explanation. The complete evidence remains available as JSON."""


def ns(value):
    return "未知" if value is None else f"{value:+d}"


def moment(row):
    return "未见差异" if row is None else str(row["time_ns"])


def names(keys):
    return "、".join(keys) or "无"


def brief(result):
    tx = result["intervention"]
    f, o, s = result["first"], result["objectives"], result["samples"]
    lines = [f"{tx['control']} → {tx['treated']}，时间单位 ns。差值取改动臂减对照臂。"]
    if not tx["effective"]:
        lines.append("策略看到的输入有差异，未改变实际分配。" if tx["classification"]=="view_only"
                     else "空干预。未改变实际分配或取消结果。")
    if o["count"]:
        lines.append(f"目标达标 {o['control']}/{o['count']} → {o['treated']}/{o['count']}，"
                     f"新增 {o['gains']}，失去 {o['losses']}。重复声明各占一项。")
    else:
        lines.append("未声明用户目标，无法判断达标率。")
    for claim in o["claims"]:
        x,y = claim["control"],claim["treated"]
        if x==y:
            continue
        label = f"{claim['root']}→{claim['terminal']} 限额 {claim['model_limit_ns']}/{claim['end_limit_ns']}"
        d = claim["delta"]["delivery_ns"]
        lines.append(f"  {label} 序号 {claim['occurrence']}，达标 {x['joint_ok']}→{y['joint_ok']}，"
                     f"模型用时差 {ns(claim['delta']['model_ns'])}，交付用时差 {ns(d)}。")
    if s["count"]:
        lines.append(f"有效样本 {s['control']}/{s['count']} → {s['treated']}/{s['count']}。")
        for k,m in s["members"].items():
            x,y = m["control"],m["treated"]
            if (x["at_cutoff"],x["effective"],x["released_ns"])!=(y["at_cutoff"],y["effective"],y["released_ns"]):
                lines.append(f"  {k} 截点 {x['at_cutoff']}→{y['at_cutoff']}，"
                             f"组内未达成员 {names(x['blocked_by'])}→{names(y['blocked_by'])}。")
    lines.append(f"按时刻比较，策略输入首差 {moment(f['view'])}，提案事件首差 {moment(f['proposed'])}，"
                 f"分配事件首差 {moment(f['actual'])}，物理与工作流事件首差 {moment(f['events'])}。")
    if "unavailable" in f["worker_views"].values():
        lines.append("至少一臂没有记录完整工人视图。首差仅覆盖可核对的字段。")
    for item in result["attempts"]:
        x,y,d = item["control"],item["treated"],item["delta"]
        prefix = f"{item['key']} 尝试 {item['attempt']}"
        if d is None:
            lines.append(f"  {prefix} 仅{'对照' if x else '改动'}臂实际派发。")
            continue
        if not (d["actual_changed"] or d["result_changed"] or any(d["spans"].values())
                or x["d"]!=y["d"] or x["requested_ns"]!=y["requested_ns"]):
            continue
        z = d["spans"]
        lines.append(f"  {prefix}，P{x['actual']}→P{y['actual']}，{x['result']}→{y['result']}，"
                     f"P 排队差 {ns(z['p_queue_ns'])}，首词延迟差 {ns(z['ttft_ns'])}，"
                     f"首词后差 {ns(z['after_first_ns'])}，模型总差 {ns(z['model_ns'])}。")
    for item in result["tools"]:
        x,y,d = item["control"],item["treated"],item["delta"]
        label = f"{item['key']} 尝试 {item['attempt']} 工具 {item['tool_attempt']}"
        if d is None:
            lines.append(f"  {label} 仅{'对照' if x else '改动'}臂调用。")
        elif any(d.values()) or x["wait_coverage"]!=y["wait_coverage"]:
            owners = [names([f"{p['owner'][0]}/{p['owner'][1]}/{p['owner'][2]}"
                             for p in side["wait_coverage"]]) for side in (x,y)]
            lines.append(f"  {label} 等待 {x['wait_ns']}→{y['wait_ns']}，等待期占用者 {owners[0]}→{owners[1]}，"
                         f"超时 {x['timeout']}→{y['timeout']}。")
    for k,n in result["nodes"].items():
        x,y,d = n["control"],n["treated"],n["delta"]
        if not (d["resolution_ns"] or d["gate_ns"] or d["arrival_ns"] or x["result"]!=y["result"]
                or x["tied"]!=y["tied"] or x["blocked_by"]!=y["blocked_by"]):
            continue
        if x["parents"]:
            lines.append(f"  {k} 最晚父集合 {names(x['tied'])}→{names(y['tied'])}，"
                         f"未满足条件 {names(x['blocked_by'])}→{names(y['blocked_by'])}，"
                         f"门控时刻差 {ns(d['gate_ns'])}。")
        lines.append(f"  {k} {x['result']}→{y['result']}，终态时刻差 {ns(d['resolution_ns'])}，"
                     f"双成功结束时刻差 {ns(d['success_end_ns'])}。")
    w = result["work"]["delta"]
    lines.append(f"排空时刻差 {ns(w['drained_ns'])}，实际派发数差 {w['dispatches']:+d}，"
                 f"工具超时次数差 {w['tool_timeouts']:+d}，核验位置数差 {w['verified']:+d}。")
    if f["missing_physical_stamps"]:
        lines.append("取消记录缺少部分物理时钟，首差已排除双方对应时刻。")
    lines.append("同刻父节点保留并列。资源窗口重叠只提供可能的竞争解释，不能单独确定原因。")
    return "\n".join(lines)
