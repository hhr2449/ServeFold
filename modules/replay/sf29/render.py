"""Offline HTML for replay and configuration evidence. Only summarized data is embedded."""
from html import escape
import json
from . import __version__
from .diff.report import scheduler_target


def text(value):
    if value is None:
        return "—"
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return escape(value)


def table(head, rows):
    cells = ''.join('<tr>'+''.join(f'<td>{text(x)}</td>' for x in r)+'</tr>' for r in rows)
    header = ''.join(f'<th>{text(h)}</th>' for h in head)
    return f'<div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{cells}</tbody></table></div>'


def panel(label, html):
    return '<section><h2>'+text(label)+'</h2>'+html+'</section>'


def detail(label, data):
    return '<details><summary>'+text(label)+'</summary><pre>'+escape(json.dumps(
        data,ensure_ascii=False,indent=2))+'</pre></details>'


def status(label):
    return '<b class="'+('ok' if label=='equal' else 'review')+'">'+text(label)+'</b>'


def timing_ns(n):
    return '—' if n is None else f'{n / 1000000:,.6f}'.rstrip('0').rstrip('.')


def pair(a,b,c):
    coverage = c['coverage']
    desc = status(c['status']) + (
        f' · {text(coverage["level"])} · {coverage["request_pairs"]} 对请求 · '
        f'{coverage["step_pairs"]} 对逻辑轮')
    if "identity" in c:
        identity = c["identity"]
        left = identity.get("left", {}).get("scheduler_target")
        right = identity.get("right", {}).get("scheduler_target")
        desc += '<p>调度目标　'+text(left)+' → '+text(right)+'</p>'
    if c["first"]:
        e = c['first']
        desc += '<p>最早可定位的差异　'+text(e['category'])+' / '+text(e['field'])+'</p>'
        desc += table(['时间 ns','轮次','请求 ID','位置',a,b],
                      [[e.get('at_ns'), e.get('step'),json.dumps(e['id'],ensure_ascii=False) if 'id' in e else None,
                        e.get('index'),e['left'],e['right']]])
    if c.get("problems") or c.get("missing"):
        desc += detail("不可比较或缺失字段",c.get("problems",[])+c["missing"])
    if c['changed']:
        desc += detail(f'前 20 个差异摘要，共 {len(c["changed"])} 项',c['changed'][:20])
    desc += detail('比较范围与两端指标', dict(coverage=coverage,metrics=c['metrics']))
    return panel(f'{a} ↔ {b}',desc)


def runs(results):
    summary=[]
    bars=[]
    for name,r in results.items():
        v,z = r['counters'],r['summary']
        logical = v.get('logical_steps')
        calls = v.get('schedule_calls')
        summary.append([name,r['backend'],scheduler_target(r),z['requests'],z['outputs'],logical,calls,
                         timing_ns(z['ttft_p90_ns']),timing_ns(z['e2e_p90_ns']),
                         timing_ns(r['invocation']['wall_ns']),r.get('fallback')])
        if logical and calls is not None:
            pct = (logical - calls) / logical * 100
            bars.append(f'<div class="bar"><span>{text(name)}</span><div><i style="width:{pct:.3f}%"></i></div><span>{pct:.1f}%</span></div>')
    view=table(['请求模式','实际后端','调度目标','请求','输出词','逻辑轮','调度调用','TTFT p90 ms','E2E p90 ms','运行 ms','回退原因'],summary)
    if bars:
        view += '<h3>各后端按自身计数口径省去的调度比例</h3>'+''.join(bars)
    view += '<p>时延采用虚拟时钟。运行时间包括该次调用的初始化与输入指纹，不含最终写盘。各后端可能采用不同统计方式。</p>'
    out = panel('执行概览',view)
    for name,r in results.items():
        rows=sorted(r['rows'],key=lambda x:x['finish_ns']-x['arrival_ns'], reverse=True)
        data=[[json.dumps(x['id'],ensure_ascii=False),timing_ns(x['arrival_ns']),timing_ns(x['first_ns']-x['arrival_ns']),
               timing_ns(x['finish_ns']-x['arrival_ns']), x.get('hit_tokens'), x.get('preemptions'), x.get('computed_tokens')]
              for x in rows[:20]]
        out += '<details><summary>'+text(name)+' · 完成延迟最高的 20 个请求</summary>'+table(
            ['ID','释放 ms','TTFT ms','E2E ms','报告命中词','抢占','计算词'],data)+'</details>'
    return out


def decision(r):
    head = '<p>状态　<strong>'+text(r['status'])+'</strong>　初筛　'+text(r['nomination'])+'　原生复核推荐　'+text(r['recommendation'])+'</p>'
    if "target" in r:
        head += '<p>目标版本　'+text(r['target'])+'　裁决后端　'+text(r.get('verification_backend'))+'</p>'
    def outcome(z):
        if z is None:return '未复核'
        if 'unsupported' in z:return z['unsupported']
        if 'unavailable' in z:return z['unavailable']
        return ('通过' if z['eligible'] else '超限')+' · '+timing_ns(z['workflow_ns'])
    lines=[]
    for key,c in r['candidates'].items():
        cfg=c['config']
        lines.append([key,cfg['pages'],cfg['max_seqs'],cfg['budget'],outcome(c['screen']),
                      outcome(c.get('native')),c.get('comparison',{}).get('status'),
                      c.get('screen',{}).get('missed_requests')])
    return panel('配置决策',head+table(
        ['候选','页数','批宽','预算','初筛 ms','原生 ms','行为比较','初筛超限请求'],lines)+
        detail('时限、选择顺序与复核范围',{k:r[k] for k in ('slo','rank','verify','native_complete','frozen') if k in r}))


def render(r):
    if 'cases' in r:
        view = table(['行号','输入','对照结果','三方核对','执行及比较 ms','详细记录'],
            [[c['line'], c['name'], c['checks'], c['triage'], timing_ns(c['compare_ns']), c.get('report')]
             for c in r['cases']])
        body = panel('批量核对', '<p>参考端　'+text(r['reference'])+'　级别　'+text(r['level'])+
                     '　各结果数量　'+text(r['counts'])+'</p>'+view)
    elif 'checks' in r:
        body=runs(r['results'])+''.join(pair(r['reference'],k,x) for k,x in r['checks'].items())
        if 'triage' in r:
            body+=panel('三路交叉核对',text(r['triage']['pattern'])+
                        detail('最早可见分歧',r['triage']['first']))
    elif 'candidates' in r:
        body=decision(r)
    elif 'rows' in r:
        body=runs({r["requested_backend"]:r})
    elif 'coverage' in r:
        body=pair("左侧记录","右侧记录",r)
    else:
        raise ValueError("expected run, compare, diff or scan output")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ServeFold · 模拟记录</title>
<style>
*{box-sizing:border-box}body{margin:auto;padding:36px 18px 64px;max-width:1150px;background:#f5f6f4;color:#162837;font:15px/1.65 system-ui,sans-serif}
header{border-bottom:3px solid #173345;overflow-wrap:anywhere;padding:8px 0 16px}h1,h2,h3{line-height:1.3}h1{font-size:clamp(23px,4vw,36px)}h2{font-size:21px;margin-top:0}h3{font-size:16px}
section,details{background:white;padding:20px;border:1px solid #d7e2df;border-radius:10px;margin:16px 0}section details{padding:12px 0 0;border:0;border-top:1px solid #d7e2df;border-radius:0}summary{cursor:pointer;color:#15605c;font-weight:600}
.scroll,pre{overflow:auto}pre{font-size:13px;max-height:460px}table{width:100%;border-collapse:collapse;margin:12px 0;font-size:14px;font-variant-numeric:tabular-nums}th,td{text-align:left;border-bottom:1px solid #e5ebe8;padding:9px;white-space:nowrap}th{background:#edf4f2;color:#274e53}tr:hover{background:#f4faf8}
.bar{display:grid;grid-template-columns:80px auto 62px;gap:12px;align-items:center}.bar div{background:#eff3f1}.bar i{display:block;height:12px;background:#17827c}
.ok{color:#036d59}.review{color:#a1491a}small,p{color:#445a66}
</style><header>ServeFold　/　报告工具 """+text(__version__)+"""<h1>推理模拟与配置复核</h1><small>输入指纹　"""+text(
        r.get("case_sha256",r.get("input_sha256")))+"</small></header>"+body+"</html>"
