#pragma once
#include <array>
#include <functional>
#include <charconv>
#include <string_view>
#include <deque>
#include <queue>
#include <algorithm>
#include <vector>
#include <map>
#include <fstream>
#include <filesystem>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include "router21.h"
#include "plugin_state.hpp"
#include <dlfcn.h>

namespace live22 {
using namespace std;
using Time=int64_t;
inline void check(bool ok,const char* reason) { if (!ok) throw runtime_error(reason); }
inline int resident_option(int argc,char** argv) {
    if (argc==5) return 0;
    check(argc==7 && string_view(argv[5])=="--resident","expected --resident COUNT");
    string_view value=argv[6];
    int limit=0;
    auto [ptr,err]=from_chars(value.data(),value.data()+value.size(),limit);
    check(err==errc{} && ptr==value.data()+value.size() && limit>0,"invalid resident count");
    return limit;
}
inline Time time_sum(Time start,Time base,Time count,Time slope,Time positions=0,Time weight=0) {
    __int128 cost=(__int128)start+base+(__int128)count*slope+(__int128)positions*weight;
    check(cost>start && cost<=INT64_MAX,"invalid live cost");
    return Time(cost);
}

struct Request {
    Time id,attempt,arrival,tenant,prompt,output,gate;
    Time step=0,done=0,pages=0,first=-1,finish=-1;
    int assigned=-1;
    Time waiting_since=-1,context=0;
};

// Use only the installed C/G route module beside the running binary.
// One proposal at first expert dispatch; the assignment sticks until EOS.
struct G05 {
    void* lib=nullptr;
    decltype(&sf_route21) propose=nullptr;
    decltype(&sf_route21_assigned) commit=nullptr;
    decltype(&sf_route21_state) state=nullptr;
    array<SFWorker21,2> workers={SFWorker21{0,0},SFWorker21{0,1}};
    ofstream log;
    int bytes=0,issued=0;
    void open(const filesystem::path& folder) {
        auto plugin=filesystem::canonical("/proc/self/exe").parent_path()/"residual.dll";
        lib=dlopen(plugin.c_str(),RTLD_NOW|RTLD_LOCAL);
        if (!lib) throw runtime_error(dlerror());
        propose=reinterpret_cast<decltype(propose)>(dlsym(lib,"sf_route21"));
        commit=reinterpret_cast<decltype(commit)>(dlsym(lib,"sf_route21_assigned"));
        state=reinterpret_cast<decltype(state)>(dlsym(lib,"sf_route21_state"));
        check(propose && commit && state,"C route ABI incomplete");
        bytes=state(SF21_RESET,nullptr,0);
        check(bytes==48,"expected two-worker G05 state");
        log.exceptions(ios::badbit|ios::failbit);
        log.open(folder/"assignments.csv");
        log<<"send_ns,dispatch_id,id,attempt,prompt,count0,count1,proposed,actual\n";
    }
    int choose(Time now,int j,const Request& r) {
        check(j==issued && r.id>=0 && r.id<=INT32_MAX && r.attempt>=0 && r.attempt<=INT32_MAX &&
              r.tenant>=0 && r.tenant<=INT32_MAX,"invalid assignment key");
        SFRoute21 view{now,now,j,int(r.id),int(r.attempt),int(r.prompt),int(r.tenant),0,2,workers.data()};
        int p=propose(&view);
        check(p==0 || p==1,"G05 rejected proposal");
        return p;
    }
    void accept(Time now,int j,Request& r,int p,int actual) {
        SFAssignment21 receipt{now,j,int(r.id),int(r.attempt),int(r.prompt),p,actual};
        commit(&receipt);
        log<<now<<','<<j<<','<<r.id<<','<<r.attempt<<','<<r.prompt<<','<<workers[0].unfinished<<','
           <<workers[1].unfinished<<','<<p<<','<<actual<<'\n';
        r.assigned=actual;
        ++issued;
        ++workers[actual].unfinished;
    }
    void finish(int total,const filesystem::path& folder) {
        vector<uint8_t> image(bytes);
        check(issued==total && !workers[0].unfinished && !workers[1].unfinished &&
              state(SF21_SAVE,image.data(),bytes)==bytes,"G05 failed final commit");
        ofstream saved;
        saved.exceptions(ios::badbit|ios::failbit);
        saved.open(folder/"route.bin",ios::binary);
        saved.write(reinterpret_cast<const char*>(image.data()),bytes);
        saved.close();
        log.close();
    }
    ~G05() { if (lib) dlclose(lib); }
};
struct Price { Time base,slope,position; };
struct Assignment {
    int j;
    Time units;
    int lane=-1;
    array<Time,6> wire{};
};
struct Batch {
    int id,waiting=0;
    vector<Assignment> members;
    Time units=0,positions=0;
    array<Time,6> stage{};
};
struct Op { int batch,index; Time at,due; };
struct Device {
    Time tail=0,busy=0;
    deque<Op> line;
};
struct Output {
    ofstream jobs,batches,grants,decisions,stats,paths,waits,restarts,estimates;
    bool detail;
    Output(filesystem::path root,bool full,bool priced):detail(full) {
        check(filesystem::create_directory(root),"new live directory required");
        auto open=[&](ofstream& s,const char* name,const char* header) {
            s.exceptions(ios::badbit|ios::failbit);
            s.open(root/name);
            s<<header<<'\n';
        };
        open(jobs,"jobs.csv","dispatch_id,id,attempt,tenant,arrival_ns,prompt,output,first_ns,finish_ns,steps");
        open(stats,"stats.csv","drain_ns,batches,grants,decisions,overrides,peak_pages,peak_batches,peak_pending,peak_ops,peak_return_tokens,p0_busy_ns,p1_busy_ns");
        open(waits,"waits.csv","dispatch_id,step,blocked_ns,resume_ns,pages,additional");
        open(restarts,"restarts.csv","time_ns,trigger,victim,step,released_pages,processed,new_prefill,remaining");
        if (detail) {
            if (priced) open(estimates,"estimates.csv","batch,dispatch_id,preferred_end_ns,alternative_end_ns,accepted_end_ns");
            open(batches,"batches.csv","batch,grant_ns,p0_start_ns,p0_end_ns,p1_ready_ns,p1_start_ns,end_ns,pages_after");
            open(grants,"grants.csv","batch,grant_ns,dispatch_id,step,units,end_position,pages");
            open(decisions,"decisions.csv","time_ns,batch,dispatch_id,id,attempt,step,preferred,alternative,preferred_tokens,alternative_tokens,proposed,actual");
            open(paths,"paths.csv","batch,dispatch_id,lane,send_start,send_end,expert_start,expert_end,return_start,return_end");
        }
    }
    void close() {
        if (estimates.is_open()) estimates.close();
        jobs.close();stats.close();waits.close();restarts.close();
        if (detail) { batches.close();grants.close();decisions.close();paths.close(); }
    }
};

class Engine {
    friend class Pool;
    function<void(Batch&,int)> shared_stage;
    G05 router;
    int n,width,chunk,credit,lanes,policy,force_job,force_step,force_lane,full,resident;
    Time capacity;
    array<Price,2> price;
    vector<array<Price,3>> services;
    vector<array<Time,3>> committed;
    vector<Request> requests;
    vector<Device> devices;
    vector<Time> load;
    map<int,Batch> active;
    using Key=pair<Time,int>;
    priority_queue<Key,vector<Key>,greater<Key>> calendar;
    bool heap,chain,fold,restart;
    using Record=tuple<Time,int,int,int>;
    priority_queue<Record,vector<Record>,greater<Record>> logs;
    int cursor=0,next=0,allocated=0,serial=0,finished=0,overrides=0;
    Time now=0,used=0,peak=0,grants=0,decisions=0,peak_pending=0,peak_active=0;
    Time pending_ops=0,peak_ops=0,peak_load=0;
    vector<int> feedback;
    deque<int> retry;
    Time reserve(int d,Time at,Time tokens,Price p,Time pos=0) {
        auto& v=devices[d];
        Time start=max(at,v.tail);
        v.tail=time_sum(start,p.base,tokens,p.slope,pos,p.position);
        v.busy+=v.tail-start;
        return start;
    }
    void put(int d,Op op) {
        auto& q=devices[d].line;
        if (q.empty() && heap) calendar.emplace(op.due,d);
        q.push_back(op);
        peak_ops=max(peak_ops,++pending_ops);
    }
    void stage(Batch& b,int phase) {
        if (shared_stage) {
            shared_stage(b,phase);
            return;
        }
        int t=3*phase;
        b.stage[t]=now;
        b.stage[t+1]=reserve(phase,now,b.units,price[phase],b.positions);
        b.stage[t+2]=devices[phase].tail;
        put(phase,{b.id,-1,now,b.stage[t+2]});
        if (fold && phase==0) peak_ops=max(peak_ops,occupancy(false));
    }
    // In FIFO pipelines all phase times within one replica are ordered.
    // At a P0 tie, egress events have not retired yet. At grant they have.
    Time occupancy(bool before_egress) {
        Time total=0;
        for (const auto& [id,b]:active) {
            if (b.stage[4] || b.stage[2]>=now) { ++total; continue; }
            for (auto& m:b.members) if (m.wire[5]>now || (before_egress && m.wire[5]==now)) {
                ++total;
                if (before_egress) load[m.lane]+=m.units;
            }
        }
        return total;
    }
    void submit(Batch& b,int i,int phase) {
        auto& m=b.members[i];
        Time at=now;
        int d=0;
        do {
            d=2+3*m.lane+phase;
            m.wire[2*phase]=reserve(d,at,m.units,services[m.lane][phase]);
            at=m.wire[2*phase+1]=devices[d].tail;
        } while (chain && ++phase<3);
        if (!fold) put(d,{b.id,i,now,at});
    }
    // Predict from prior dispatch receipts, never from the event calendar.
    array<Time,3> quote(int lane,Time units) const {
        auto end=committed[lane];
        Time at=now;
        for (int k=0;k<3;++k) {
            const auto& p=services[lane][k];
            at=end[k]=time_sum(max(at,end[k]),p.base,units,p.slope);
        }
        return end;
    }
    void route(Batch& b,Output& out) {
        b.waiting=int(b.members.size());
        if (fold) peak_ops=max(peak_ops,occupancy(true)-1+b.waiting);
        Key last={-1,-1};
        for (int i=0;i<b.waiting;++i) {
            auto& m=b.members[i];
            auto& r=requests[m.j];
            int a=int(r.gate),alt=(a+1)%lanes;
            int proposed=policy==1 && load[alt]<load[a] ? alt : a;
            if (policy==2) proposed=r.step ? r.assigned : router.choose(now,m.j,r);
            array<Time,3> primary{},other{};
            if (policy==3) {
                primary=quote(a,m.units);
                other=quote(alt,m.units);
                proposed=other[2]<primary[2]?alt:a;
            }
            m.lane=proposed;
            if (m.j==force_job && r.step==force_step) {
                m.lane=force_lane;
                ++overrides;
            }
            if (policy==2 && !r.step) router.accept(now,m.j,r,proposed,m.lane);
            if (policy==3) {
                auto& actual=committed[m.lane];
                actual=m.lane==a?primary:(m.lane==alt?other:quote(m.lane,m.units));
                if (out.detail) out.estimates<<b.id<<','<<m.j<<','<<primary[2]<<','<<other[2]<<','<<actual[2]<<'\n';
            }
            if (out.detail)
                out.decisions<<now<<','<<b.id<<','<<m.j<<','<<r.id<<','<<r.attempt<<','<<r.step<<','
                    <<a<<','<<alt<<','<<load[a]<<','<<load[alt]<<','<<proposed<<','<<m.lane<<'\n';
            ++decisions;
            load[m.lane]+=m.units;
            peak_load=max(peak_load,load[m.lane]);
            submit(b,i,0);
            if (fold) {
                last=max(last,Key{m.wire[5],m.lane});
                if (out.detail) logs.emplace(m.wire[5],m.lane,b.id,i);
            }
        }
        if (fold) {
            // One observable join event per batch. No future end time enters
            // the policy; outstanding tokens are sampled on its next call.
            fill(load.begin(),load.end(),0);
            put(4+3*last.second,{b.id,-1,now,last.first});
        }
    }
    void write_path(const Batch& b,const Assignment& m,Output& out) {
        out.paths<<b.id<<','<<m.j<<','<<m.lane;
        for (auto t:m.wire) out.paths<<','<<t;
        out.paths<<'\n';
    }
    void returned(Batch& b,Output& out) {
        for (const auto& m:b.members) {
            auto& r=requests[m.j];
            r.done+=m.units;
            ++r.step;
            if (r.done==r.context) {
                if (r.first<0) r.first=now;
                ++r.done;
            }
            if (r.done==r.prompt+r.output) {
                if (policy==2) --router.workers[r.assigned].unfinished;
                r.finish=now;
                used-=r.pages;
                r.pages=0;
                --allocated;
                ++finished;
            } else feedback.push_back(m.j);
        }
        if (out.detail) {
            out.batches<<b.id;
            for (auto t:b.stage) out.batches<<','<<t;
            out.batches<<','<<used<<'\n';
        }
        active.erase(b.id);
    }
    void retire(int d,Output& out) {
        auto& q=devices[d].line;
        auto op=q.front();
        q.pop_front();
        --pending_ops;
        if (!q.empty() && heap) calendar.emplace(q.front().due,d);
        auto& b=active.at(op.batch);
        if (d==1) returned(b,out);
        else if (d==0) {
            if (lanes) route(b,out);
            else stage(b,1);
        } else if (fold) {
            stage(b,1);
        } else {
            int phase=(d-2)%3;
            if (phase!=2) submit(b,op.index,phase+1);
            else {
                auto& m=b.members[op.index];
                load[m.lane]-=m.units;
                if (out.detail) write_path(b,m,out);
                if (!--b.waiting) stage(b,1);
            }
        }
    }
    Key earliest() const {
        if (heap && !calendar.empty()) return calendar.top();
        Key best={INT64_MAX,-1};
        if (!heap) for (int d=0;d<int(devices.size());++d) {
            const auto& q=devices[d].line;
            if (!q.empty() && q.front().due<best.first) best={q.front().due,d};
        }
        return best;
    }
    static Time pages(Time count) { return 1+(count-1)/16; }
    void append(Batch& b,int j,Time amount,Output& out) {
        auto& r=requests[j];
        Time end=r.done-(r.done>r.context)+amount;
        b.members.push_back({j,amount});
        b.units+=amount;
        b.positions+=amount*(2*end-amount+1)/2;
        ++grants;
        peak=max(peak,used);
        if (out.detail) out.grants<<b.id<<','<<now<<','<<j<<','<<r.step<<','<<amount<<','<<end<<','<<used<<'\n';
    }
    void preempt(int trigger,int j,Output& out) {
        auto& r=requests[j];
        // Keep the unprocessed suffix if the victim was still prefilling.
        r.context=max(r.context,r.done);
        out.restarts<<now<<','<<trigger<<','<<j<<','<<r.step<<','<<r.pages<<','<<r.done<<','
                    <<r.context<<','<<r.prompt+r.output-r.context<<'\n';
        used-=r.pages;
        --allocated;
        r.pages=r.done=0;
        retry.push_front(j);
        peak_pending=max(peak_pending,Time(cursor-next+retry.size()));
    }
    bool dispatch(Output& out) {
        Batch b{serial,0,{}};
        vector<int> partial,rest;
        bool waiting=false;
        size_t index=0;
        while (index<feedback.size() && int(b.members.size())<width) {
            int j=feedback[index++];
            auto& r=requests[j];
            if (r.done<r.context) partial.push_back(j);
            else {
                // Sarathi requires one free block even when the next token fits.
                if (restart && used==capacity) {
                    if (index==feedback.size()) {
                        preempt(j,j,out);
                        continue;
                    }
                    preempt(j,feedback.back(),out);
                    feedback.pop_back();
                }
                Time extra=pages(r.done)-r.pages;
                if (extra>capacity-used) {
                    if (r.waiting_since<0) r.waiting_since=now;
                    waiting=true;
                    rest.push_back(j);
                    continue;
                }
                if (r.waiting_since>=0) {
                    out.waits<<j<<','<<r.step<<','<<r.waiting_since<<','<<now<<','<<r.pages<<','<<extra<<'\n';
                    r.waiting_since=-1;
                }
                used+=extra;
                r.pages+=extra;
                append(b,j,1,out);
            }
        }
        for (int j:partial) {
            auto& r=requests[j];
            Time count=min(r.context-r.done,chunk-b.units);
            if (count<=0 || int(b.members.size())==width) rest.push_back(j);
            else append(b,j,count,out);
        }
        rest.insert(rest.end(),feedback.begin()+index,feedback.end());
        stable_sort(rest.begin(),rest.end(),[&](int a,int z){return requests[a].arrival<requests[z].arrival;});
        feedback.swap(rest);
        while (!waiting && (!retry.empty() || next<cursor) && allocated<resident && int(b.members.size())<width && b.units<chunk) {
            int j=retry.empty()?next:retry.front();
            auto& r=requests[j];
            Time need=pages(r.context);
            if (used+need>capacity) break;
            if (retry.empty()) ++next;
            else retry.pop_front();
            ++allocated;
            used+=need;
            r.pages=need;
            append(b,j,min(r.context,chunk-b.units),out);
        }
        if (b.members.empty()) return false;
        auto& started=active.emplace(serial++,move(b)).first->second;
        peak_active=max(peak_active,Time(active.size()));
        stage(started,0);
        return true;
    }

public:
    Engine(istream& in,string mode,int limit=0) {
        restart=mode.ends_with("+restart");
        if (restart) mode.resize(mode.size()-8);
        heap=mode!="scan";
        fold=mode=="fold";
        chain=mode=="chain" || fold;
        in.exceptions(ios::failbit|ios::badbit);
        in>>n>>width>>chunk>>credit>>capacity>>lanes>>policy>>force_job>>force_step>>force_lane>>full;
        check(n>0 && width>0 && width<=100000 && chunk>=width && credit>=1 && capacity>0 &&
              lanes>=0 && lanes<=65536 && (policy==0 || policy==1 || (policy==3 && lanes>0) ||
              (policy==2 && lanes==2 && (force_job<0 || force_step==0))),"invalid live configuration");
        check(force_job==-1 || (force_job>=0 && force_job<n && force_step>=0 &&
              force_lane>=0 && force_lane<lanes),"invalid intervention");
        resident=limit?limit:2*width;
        auto read=[&](Price& p){
            in>>p.base>>p.slope>>p.position;
            check(p.base>=0 && p.slope>=0 && p.position>=0,"negative cost");
        };
        for (auto& p:price) read(p);
        services.resize(lanes);
        for (auto& row:services) for (auto& p:row) {
            read(p);
            check(!p.position,"expert price must be per token");
        }
        requests.resize(n);
        Time at=0;
        for (auto& r:requests) {
            in>>r.id>>r.attempt>>r.arrival>>r.tenant>>r.prompt>>r.output>>r.gate;
            r.context=r.prompt;
            check(r.arrival>=at && r.arrival<INT64_MAX && r.prompt>=1 && r.prompt<=10000000 &&
                  r.output>=1 && r.output<=10000000 && r.gate>=0 && (!lanes || r.gate<lanes),"invalid arrival");
            at=r.arrival;
        }
        check(mode=="scan" || mode=="heap" || mode=="chain" || mode=="fold" || mode=="auto","unknown live calendar");
        if (mode=="auto") {
            fold=!full && lanes>=4 && width>=4 && n>=512;
            chain=fold || (lanes>0 && width>=4 && n>=512);
            heap=lanes>2 || (lanes && width==1);
        }
        load.resize(lanes);
        if (policy==3) committed.resize(lanes);
        devices.resize(2+3*lanes);
    }
    void run(filesystem::path path) {
        Output out(path,full,policy==3);
        if (policy==2) router.open(path);
        while (finished<n) {
            auto due=earliest();
            Time arrival=cursor<n ? requests[cursor].arrival : INT64_MAX;
            if (min(due.first,arrival)==INT64_MAX) {
                for (int j:feedback) {
                    auto& r=requests[j];
                    if (r.waiting_since>=0)
                        out.waits<<j<<','<<r.step<<','<<r.waiting_since<<",-1,"<<r.pages<<','<<pages(r.done)-r.pages<<'\n';
                }
                out.waits.close();
                throw logic_error("KV capacity deadlock at "+to_string(now)+" ns, used "+
                                  to_string(used)+" of "+to_string(capacity));
            }
            now=min(due.first,arrival);
            while (!logs.empty() && get<0>(logs.top())<=now) {
                auto [end,lane,id,i]=logs.top();
                logs.pop();
                const auto& b=active.at(id);
                write_path(b,b.members[i],out);
            }
            bool update=arrival==now;
            while (due.first==now) {
                if (heap) calendar.pop();
                if (due.second==1) update=true;
                retire(due.second,out);
                due=earliest();
            }
            while (cursor<n && requests[cursor].arrival==now) ++cursor;
            peak_pending=max(peak_pending,Time(cursor-next+retry.size()));
            if (update) while (int(active.size())<credit && dispatch(out)) {}
        }
        close(out,path);
    }
    void close(Output& out,const filesystem::path& path) {
        check(!allocated && !used && !pending_ops && active.empty() && feedback.empty() && retry.empty() && logs.empty() &&
              all_of(load.begin(),load.end(),[](Time x){return x==0;}),"live drain");
        check(overrides==(force_job>=0),"unreached intervention");
        if (policy==2) router.finish(n,path);
        for (int j=0;j<n;++j) {
            auto& r=requests[j];
            out.jobs<<j<<','<<r.id<<','<<r.attempt<<','<<r.tenant<<','<<r.arrival<<','<<r.prompt
                    <<','<<r.output<<','<<r.first<<','<<r.finish<<','<<r.step<<'\n';
        }
        out.stats<<now<<','<<serial<<','<<grants<<','<<decisions<<','<<overrides<<','<<peak<<','<<peak_active
                 <<','<<peak_pending<<','<<peak_ops<<','<<peak_load<<','<<devices[0].busy<<','<<devices[1].busy<<'\n';
        out.close();
    }
};
}
