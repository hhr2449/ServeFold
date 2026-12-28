#pragma once
#include "shared.hpp"
#include <memory>

namespace live22 {
class Pool {
    enum State { Off, Loading, Open, Drain, Closed };
    enum Kind { P0, P1, Expert, Boot, Stop, Forward, Return, Weights };
    struct Replica {
        int gate,card;
        Time base,slope,threshold,bytes,warm,lease;
        vector<int> forward,back,load;
        State state=Off;
        Time pending=0;
    };
    struct Model {
        int card[2],bytes,weight;
        map<Time,pair<Time,int>> urgency;
        vector<Replica> experts;
        unique_ptr<Engine> engine;
        unique_ptr<Output> out;
        filesystem::path dir;
    };
    struct Card {
        int dynamic;
        Time rate,tail=0,busy=0,on=-1,off=-1;
    };
    struct Item {
        Kind type;
        int m,b,i,r;
        Time bytes=0;
        int weight=1;
    };
    struct Event {
        Time time,serial;
        Item item;
        bool operator>(const Event& z) const {
            auto priority=[](Kind k){ return k==Stop?0:k==Boot?1:2; };
            return tuple(time,priority(item.type),serial)>tuple(z.time,priority(z.item.type),z.serial);
        }
    };
    vector<Card> cards;
    vector<sf21::PdLink> rates;
    vector<Time> en_route;
    int page_size=0,policy=0;
    Time alternatives=0,reroutes=0;
    ofstream feedback;
    filesystem::path root_dir;
    // Per-card work already assigned but not yet delivered. A prediction
    // cannot reserve link time or change the actual network's grant order.
    Time arrival(Time t, const vector<int>& path,Time payload) const {
        for (int k:path) {
            auto& p=rates[k];
            __int128 dt=((__int128)payload*p.ns_per_page+page_size-1)/page_size;
            check(dt>0 && dt<=INT64_MAX,"hop cost");
            t=time_sum(t,p.setup_ns,1,Time(dt));
        }
        return t;
    }
    Time projected(const Replica& x,Time units,Time payload,bool queueing) const {
        Time t=arrival(now,x.forward,payload);
        if (queueing) {
            t=max(t,cards[x.card].tail);
            if (en_route[x.card]) t=time_sum(t,0,1,en_route[x.card]);
        }
        return arrival(time_sum(t,x.base,units,x.slope),x.back,payload);
    }
    vector<Model> models;
    unique_ptr<Network> net;
    map<Time,Item> work;
    priority_queue<Event,vector<Event>,greater<Event>> queue;
    int full,target,job,step,lane,forced=0;
    Time now=0,serial=0,longest=0,shared=0,bytes=0,retired=0,launched=0,closed=0,boosted=0;
    ofstream gpu,flows,hops,states,choices,usage,stats;
    static void open(ofstream& f,filesystem::path path,const char* header) {
        f.exceptions(ios::failbit|ios::badbit);
        f.open(path);
        f<<header<<'\n';
    }
    void schedule(Time at,Item x) { queue.push({at,serial++,x}); }
    void transmit(Item x,const vector<int>& path) {
        auto id=net->send(now,path,x.bytes,x.weight);
        work.emplace(id,x);
        bytes+=x.bytes;
        if (full) flows<<id<<','<<now<<','<<x.type<<','<<x.m<<','<<x.b<<','<<x.i<<','<<x.r<<','<<x.bytes<<','<<x.weight<<'\n';
    }
    Time compute(Item x,int device,Price p,Time units,Time pos=0) {
        auto& d=cards.at(device);
        Time start=max(now,d.tail);
        longest=max(longest,start-now);
        d.tail=time_sum(start,p.base,units,p.slope,pos,p.position);
        d.busy+=d.tail-start;
        schedule(d.tail,x);
        if (full) gpu<<device<<','<<x.type<<','<<x.m<<','<<x.b<<','<<x.i<<','<<x.r<<','<<units<<','
                     <<now<<','<<start<<','<<d.tail<<'\n';
        return start;
    }
    void pp(int m,Batch& b,int phase) {
        auto& v=models[m];
        auto& e=*v.engine;
        auto c=v.card[phase];
        auto start=compute({phase?P1:P0,m,b.id,-1,-1},c,e.price[phase],b.units,b.positions);
        e.devices[phase].busy+=cards[c].tail-start;
        b.stage[3*phase]=now;
        b.stage[3*phase+1]=start;
        b.stage[3*phase+2]=cards[c].tail;
        e.peak_ops=max(e.peak_ops,Time(e.active.size()));
    }
    void change(int m,int r,State state) {
        auto& a=models[m].experts[r];
        auto& d=cards[a.card];
        if (state==Loading) { d.on=now; ++launched; }
        if (state==Closed) { d.off=now; ++closed; }
        a.state=state;
        states<<now<<','<<m<<','<<r<<','<<a.card<<','<<state<<','<<a.pending<<'\n';
    }
    void forward(int m,Batch& b) {
        auto& v=models[m];
        auto& e=*v.engine;
        b.waiting=int(b.members.size());
        for (int i=0;i<b.waiting;++i) {
            auto& a=b.members[i];
            auto& q=e.requests[a.j];
            int proposal=-1;
            Time load=0;
            for (int k=0;k<int(v.experts.size());++k) {
                const auto& x=v.experts[k];
                if (x.gate!=q.gate || x.state!=Open) continue;
                load+=x.pending;
                if (proposal<0 || x.pending<v.experts[proposal].pending) proposal=k;
            }
            check(proposal>=0,"no live expert");
            if (policy) {
                int fastest=-1,adaptive=-1;
                Time flat=0,estimate=0;
                for (int k=0;k<int(v.experts.size());++k) {
                    const auto& x=v.experts[k];
                    if (x.gate!=q.gate || x.state!=Open) continue;
                    Time pure=projected(x,a.units,a.units*v.bytes,false);
                    Time with_queue=projected(x,a.units,a.units*v.bytes,true);
                    if (fastest<0 || pure<flat) { fastest=k; flat=pure; }
                    if (adaptive<0 || with_queue<estimate) { adaptive=k; estimate=with_queue; }
                }
                int k=policy==1?fastest:adaptive;
                alternatives+=k!=proposal;
                reroutes+=k!=fastest;
                if (full || (k!=fastest && reroutes==1))
                    feedback<<now<<','<<m<<','<<a.j<<','<<q.step<<','<<proposal<<','<<fastest<<','<<k<<','
                            <<projected(v.experts[fastest],a.units,a.units*v.bytes,true)<<','<<estimate<<'\n';
                proposal=k;
            }
            for (int k=0;k<int(v.experts.size());++k) {
                auto& x=v.experts[k];
                if (x.gate==q.gate && x.state==Off && load+a.units>=x.threshold) {
                    change(m,k,Loading);
                    transmit({Weights,m,-1,-1,k,x.bytes,1},x.load);
                }
            }
            int actual=proposal;
            if (target==m && a.j==job && q.step==step) {
                actual=lane;
                ++forced;
            }
            auto& x=v.experts.at(actual);
            check(x.gate==q.gate && x.state==Open,"forced replica unavailable");
            if (full || actual!=proposal) choices<<now<<','<<m<<','<<b.id<<','<<i<<','<<a.j<<','<<q.id<<','<<q.attempt
                <<','<<q.step<<','<<q.tenant<<','<<q.gate<<','<<a.units<<','<<load<<','<<proposal<<','<<actual<<'\n';
            ++e.decisions;
            a.lane=actual;
            x.pending+=a.units;
            if (policy) en_route[x.card]=time_sum(en_route[x.card],x.base,a.units,x.slope);
            e.peak_load=max(e.peak_load,x.pending);
            int weight=v.weight;
            auto rule=v.urgency.find(q.tenant);
            if (q.first<0 && rule!=v.urgency.end() && now-q.arrival>=rule->second.first) {
                weight=rule->second.second;
                ++boosted;
            }
            transmit({Forward,m,b.id,i,actual,a.units*v.bytes,weight},x.forward);
        }
    }
    void receive(Time id) {
        auto x=work.at(id);
        work.erase(id);
        auto& v=models[x.m];
        auto& r=v.experts[x.r];
        if (x.type==Weights) {
            x.type=Boot;
            compute(x,r.card,{r.warm,0,0},1);
            return;
        }
        auto& b=v.engine->active.at(x.b);
        auto& a=b.members[x.i];
        if (x.type==Forward) {
            if (policy) {
                en_route[r.card]-=time_sum(0,r.base,a.units,r.slope);
                check(en_route[r.card]>=0,"negative assigned work");
            }
            x.type=Expert;
            compute(x,r.card,{r.base,r.slope,0},a.units);
        } else {
            r.pending-=a.units;
            if (r.state==Drain && !r.pending) change(x.m,x.r,Closed);
            if (!--b.waiting) pp(x.m,b,1);
        }
    }
    void complete(Item x) {
        auto& v=models[x.m];
        auto& e=*v.engine;
        if (x.type==P0) forward(x.m,e.active.at(x.b));
        else if (x.type==P1) {
            e.now=now;
            e.returned(e.active.at(x.b),*v.out);
            ++retired;
        } else {
            auto& r=v.experts[x.r];
            if (x.type==Expert) {
                x.type=Return;
                transmit(x,r.back);
            } else if (x.type==Boot) {
                change(x.m,x.r,Open);
                x.type=Stop;
                schedule(time_sum(now,r.lease,0,0),x);
            } else {
                change(x.m,x.r,Drain);
                if (!r.pending) change(x.m,x.r,Closed);
            }
        }
    }

public:
    Pool(istream& in,filesystem::path root,const string& mode) {
        check(mode=="direct" || mode=="split" || mode=="sweep" || mode=="lazy" || mode=="compact","unknown pool calendar");
        in.exceptions(ios::failbit|ios::badbit);
        int page,count,fifo,devices,n;
        in>>page;
        if (page==-3) {
            in>>policy>>page;
            check(policy==1 || policy==2,"invalid route policy");
        }
        bool rules=page==-2;
        if (rules) in>>page;
        in>>count>>fifo>>full>>devices>>n>>target>>job>>step>>lane;
        check(count>0 && devices>0 && n>0 && target>=-1 && target<n,"invalid pool size");
        vector<sf21::PdLink> links(count);
        for (auto& x:links) in>>x.setup_ns>>x.ns_per_page;
        net=make_unique<Network>(links,page,fifo,mode=="split" || mode=="lazy",mode=="sweep" || mode=="lazy" || mode=="compact");
        net->compact=mode=="compact";
        net->detail=full;
        if (policy) {
            rates=links;
            page_size=page;
            en_route.resize(devices);
        }
        cards.resize(devices);
        for (auto& d:cards) {
            in>>d.rate>>d.dynamic;
            check(d.rate>=0,"negative rate");
            if (!d.dynamic) d.on=0;
        }
        check(filesystem::create_directory(root),"new pool directory required");
        root_dir=root;
        if (policy) open(feedback,root/"feedback.csv","time_ns,model,dispatch_id,step,least,static,chosen,static_eta_ns,chosen_eta_ns");
        open(gpu,root/"gpu.csv","card,kind,model,batch,member,replica,units,ready_ns,start_ns,end_ns");
        open(flows,root/"flows.csv","serial,send_ns,kind,model,batch,member,replica,bytes,weight");
        open(hops,root/"hops.csv","serial,hop,link,entered_ns,start_ns,end_ns,shared");
        open(states,root/"replicas.csv","time_ns,model,replica,card,state,pending");
        open(choices,root/"decisions.csv","time_ns,model,batch,member,dispatch_id,id,attempt,step,tenant,gate,units,load,proposed,actual");
        open(usage,root/"cards.csv","card,on_ns,off_ns,busy_ns,rate");
        open(stats,root/"pool.csv","drain_ns,retired,flows,bytes,peak_flows,shared_hops,max_queue_ns,launches,overrides,boosted");
        auto path=[&](vector<int>& p){
            int len;
            in>>len;
            check(len>0 && len<=count,"invalid path length");
            p.resize(len);
            for (int& i:p) { in>>i; check(i>=0 && i<count,"unknown link"); }
        };
        models.resize(n);
        set<int> dynamic;
        for (int m=0;m<n;++m) {
            auto& v=models[m];
            int size,resident,restart;
            in>>v.card[0]>>v.card[1]>>v.bytes>>v.weight>>size>>resident>>restart;
            if (rules) {
                int k;
                in>>k;
                check(k>=0,"invalid tenant count");
                for (int i=0;i<k;++i) {
                    Time tenant,age;
                    int weight;
                    in>>tenant>>age>>weight;
                    check(age>=0 && weight>v.weight && v.urgency.emplace(tenant,pair{age,weight}).second,"invalid age rule");
                }
            }
            check(v.bytes>=1 && v.weight>=1 && size>=1 && resident>0,"invalid model");
            for (int c:v.card) check(!cards.at(c).dynamic,"dynamic PP not supported");
            v.experts.resize(size);
            for (auto& x:v.experts) {
                in>>x.gate>>x.card>>x.base>>x.slope>>x.threshold;
                check(x.gate>=0 && x.base>=0 && x.slope>=0 && x.threshold>=0,"invalid expert");
                path(x.forward);
                path(x.back);
                if (x.threshold>0) {
                    check(cards.at(x.card).dynamic && dynamic.insert(x.card).second,"dedicate one card to each cold replica");
                    in>>x.bytes>>x.warm>>x.lease;
                    check(x.bytes>0 && x.warm>0 && x.lease>0,"invalid activation");
                    path(x.load);
                } else {
                    check(!cards.at(x.card).dynamic,"missing activation");
                    x.state=Open;
                }
            }
            v.dir=root/("m"+to_string(m));
            v.engine=make_unique<Engine>(in,restart?"scan+restart":"scan",resident);
            auto& e=*v.engine;
            check(!e.lanes && e.policy==0 && e.force_job<0 && e.full==full,"nested route disabled");
            e.shared_stage=[this,m](Batch& b,int phase){pp(m,b,phase);};
            v.out=make_unique<Output>(v.dir,full,false);
        }
    }

    void run() {
        vector<int> wake;
        while (true) {
            Time t=net->next();
            if (!queue.empty()) t=min(t,queue.top().time);
            for (auto& m:models) {
                auto& e=*m.engine;
                if (e.cursor<e.n) t=min(t,e.requests[e.cursor].arrival);
            }
            if (t==INT64_MAX) break;
            now=t;
            net->advance(t,work);
            for (auto& h:net->hops) {
                if (!net->compact) shared+=h.shared;
                if (full) hops<<h.serial<<','<<h.ordinal<<','<<h.link<<','<<h.entered<<','<<h.start<<','<<h.end<<','<<h.shared<<'\n';
            }
            for (auto id:net->done) receive(id);
            wake.assign(models.size(),0);
            while (!queue.empty() && queue.top().time==now) {
                auto x=queue.top().item;
                queue.pop();
                complete(x);
                if (x.type==P1) wake[x.m]=1;
            }
            for (int m=0;m<int(models.size());++m) {
                auto& e=*models[m].engine;
                if (e.cursor<e.n && e.requests[e.cursor].arrival==now) {
                    wake[m]=1;
                    while (e.cursor<e.n && e.requests[e.cursor].arrival==now) ++e.cursor;
                }
                if (!wake[m]) continue;
                e.now=now;
                e.peak_pending=max(e.peak_pending,Time(e.cursor-e.next+e.retry.size()));
                while (int(e.active.size())<e.credit && e.dispatch(*models[m].out)) {}
            }
        }
        check(work.empty() && net->active.empty() && launched==closed,"unretired transfers or replicas");
        check(forced==(target>=0),"unreached pool intervention");
        for (auto& v:models) {
            auto& e=*v.engine;
            check(e.finished==e.n,"pool KV deadlock");
            for (auto& x:v.experts) check(!x.pending,"unretired expert");
            e.close(*v.out,v.dir);
        }
        for (int i=0;i<int(cards.size());++i) {
            auto& c=cards[i];
            if (!c.dynamic) c.off=now;
            check(c.off-c.on>=c.busy,"invalid rental interval");
            usage<<i<<','<<c.on<<','<<c.off<<','<<c.busy<<','<<c.rate<<'\n';
        }
        if (net->compact) shared=net->shared_count;
        if (policy) {
            for (auto t:en_route) check(!t,"delivery outstanding");
            ofstream counts;
            open(counts,root_dir/"changes.csv","vs_pending,vs_static");
            counts<<alternatives<<','<<reroutes<<'\n';
            counts.close(); feedback.close();
        }
        stats<<now<<','<<retired<<','<<net->serial<<','<<bytes<<','<<net->peak<<','<<shared<<','<<longest<<','<<launched<<','<<forced<<','<<boosted<<'\n';
        gpu.close();flows.close();hops.close();states.close();choices.close();usage.close();stats.close();
    }
};
}
