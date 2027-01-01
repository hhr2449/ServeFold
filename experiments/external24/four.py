"""A redistributable AgentX tree. All ranks use the ordinary fixed-clock PD adapter."""
from pathlib import Path
import sys
from agent_pd import agent

MODEL='Qwen/Qwen3-32B-FP8'


def request(t, keys, d, seconds):
    return dict(t=t, model=MODEL, type='n', api_time=seconds, ttft=0.008, hash_ids=keys,
                **{'in':64*len(keys), 'out':d})


def tree():
    prefix = list(range(65))
    rows = [request(0.0, prefix, 2, 0.048)]
    for agent_id, last, d in [('left',65,3), ('right',66,5)]:
        rows.append(dict(t=0.050, type='subagent', agent_id=agent_id, subagent_type='Subagent',
                         duration_ms=18, total_tokens=4224+d, tool_use_count=None, status='completed',
                         models=[MODEL], requests=[request(0.050, prefix+[last], d, 0.018)]))
    rows.append(request(0.068, prefix+[67], 2, 0.030))
    return dict(id='synthetic-four', models=[MODEL], block_size=64, hash_id_scope='local', requests=rows)


if __name__=='__main__':
    agent(tree(), Path(sys.argv[1]).resolve(), [(1,1),(1,2),(2,1)], True)
