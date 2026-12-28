"""A held page, a full hit, an EOS, a competing parent and a retry in one PD workload."""
import argparse
import json
from pathlib import Path


def prepare(dest):
    dest.mkdir()
    def write(name,lines):
        (dest/name).write_text("\n".join(lines)+"\n",encoding="ascii")
    conflict=[16]*3+[994,442,998]+[16]*8
    cycle=[71,72,73]*5
    # Final row is appended to the first model's committed history after retry.
    jobs=[(conflict,6,16,[16]*6),(cycle,14,71,[72,73,71]*6),
          ([83,84],2,284,[1946]),([3,4,5]*3,8,3,[4,5,3,4,5,3,4,5,3,4]),
          ([71,72,73]*3,15,71,[72,73,71,72,73,71,99,72,73,71])]
    times=[0,9000000,15000000,24500000]
    write("cluster.cfg",["2 1 10000 20000 1 1 least","256 4 5000000 40000 512 512",
                         "256 4 5000000 40000 512 512","32 8 5000000 40000","1"])
    write("jobs.pd",["1 1 0 1"]+[f"{i} -1 {t} {len(jobs[i][0])} {jobs[i][1]}" for i,t in enumerate(times)])
    write("templates.txt",[f"-1 0 {len(p)} {n} 0 0" for p,n,_,_ in jobs])
    write("rules.flow",["1",*[f"task {i} {i} 0 0" for i in range(4)],"tool 0 0 1000000 500000 0",
                        "tool 0 0 1000000 -1 100000","follow 0 0 9 15 0 0","slo 0 4 100000000 100000000"])
    write("rank.memory",["1","268435456 0 0 0 1048576 0"]*3)
    write("net.paths",["2","10000 50000","10000 15000","P0 D0 1 0","P1 D0 2 0 1","D0 H0 1 0","H0 D0 1 0"])
    steps=["response 0 0 0 3","response 0 0 1 2"]
    for i,(prompt,n,first,answer) in enumerate(jobs):
        steps.extend([f"tokens {i} "+" ".join(map(str,prompt)),f"plan {i} 0 4 0 0 714 {first}",
                      f"ngram {i} 0 99 prefix hold "+" ".join(map(str,answer))])
    write("input.steps",steps)
    write("choices.plan",["0 0 width once","1 0 width scalar","1 0 width adaptive",
                          "3 0 width scalar","4 0 width fixed","0 0 1"])
    common=dict(templates="templates.txt",cluster="cluster.cfg",rules="rules.flow",jobs="jobs.pd",
                steps="input.steps",memory="rank.memory",audit=True,online=["builtin",500000,100000],
                topology="paths:net.paths",share_links=True,draft_ns=1000,execution="step")
    config=dict(common=common,runs=dict(live={}),rates=dict(live=dict(P0=2,P1=2,D0=3)),
                budget=dict(cards=3,pages=768,cost_nano=14000000000))
    write("study.json",[json.dumps(config,indent=2)])
    return dest/"study.json"


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest",type=Path)
    print(prepare(**vars(p.parse_args())))
