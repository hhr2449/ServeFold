// One calendar for native PD ownership, asynchronous device work and actual wire receipts.
#include "v21/fabric/pd_engine.hpp"
#include "d23_stage.hpp"
#include <algorithm>
#include <climits>
#include <array>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <numeric>
#include <set>
#include <stdexcept>
using namespace std;
using namespace sf21;
using Ns=int64_t;

namespace {
void check(bool ok,const char* why){if (!ok) throw logic_error(why);}
ofstream table(const char* name,const char* header){
    ofstream f;
    f.exceptions(ios::badbit|ios::failbit);
    f.open(name);
    f<<setprecision(21)<<header<<'\n';
    return f;
}
Ns price(Ns base,Ns slope,Ns units){
    check(base>=0 && slope>=0 && units>=0 && (!slope || units<=(INT64_MAX-base)/slope),"invalid or overflowing price");
    return base+slope*units;
}
struct Config {
    int page,host,setup,rate,shared,policy,split,serial,hops,cache,budget,audit;
    array<Ns,2> fixed,per;
    vector<pair<int,int>> routes;
    vector<Ns> cancel;
    Config(){
        ifstream f("wire.cfg");
        f.exceptions(ios::failbit|ios::badbit);
        f>>page>>host>>setup>>rate>>shared>>policy>>split>>serial>>hops>>cache>>budget>>audit;
        for (int i=0;i<2;++i) f>>fixed[i]>>per[i];
        int n;
        f>>n;
        check(n>0 && hops>0 && hops<=16 && policy>=0 && policy<=2,"invalid job count, hops or policy");
        for (int j=0;j<n;++j){
            int p,d;
            Ns stop;
            f>>p>>d>>stop;
            routes.emplace_back(p,d);
            cancel.push_back(stop);
        }
    }
};
struct Batch {
    Ns id,start,compute_end,nbytes,ticket=-1,sent=-1,received=-1;
};
struct Device {
    Config& c;
    PdEngine* engine=nullptr;
    using Worker=pair<PdStage,int>;
    map<Worker,Batch> live;
    Ns next=0;
    ofstream grants=table("grants.csv","batch,stage,worker,start_ns,id,tokens,past,outputs");
    ofstream batches=table("batches.csv","batch,stage,worker,start_ns,compute_end_ns,bytes,ticket,send_ns,receive_ns,end_ns");
    explicit Device(Config& config):c(config){}
    void issue(Batch& b,Ns now){
        array<int,1> via={c.split?c.hops:0};
        b.ticket=engine->send_wire(via,b.nbytes);
        b.sent=now;
    }
    Ns start(const PdRound& r){
        int d=r.stage==PdStage::Decode;
        Ns units=0;
        for (auto g:r.grants){
            units+=g.tokens;
            grants<<next<<','<<d<<','<<r.worker<<','<<r.start_ns<<','<<g.id<<','<<g.tokens<<','<<g.past<<','<<g.outputs<<'\n';
        }
        Ns compute=price(r.launch_ns,r.token_ns,units);
        check(compute>0,"compute must advance time");
        auto [it,ok]=live.emplace(Worker{r.stage,r.worker},Batch{next++,r.start_ns,price(r.start_ns,1,compute),
                        price(c.fixed[d],c.per[d],units)});
        check(ok,"overlapping batches on one worker");
        if (it->second.nbytes && !c.serial) issue(it->second,r.start_ns);
        return compute;
    }
    Ns resume(PdStage s,int worker,Ns t,span<const Ns> ids){
        auto& b=live.at({s,worker});
        if (!ids.empty()){
            check(ids.size()==1 && ids.front()==b.ticket && b.received<0,"wrong or repeated device receipt");
            b.received=t;
        }
        if (t<b.compute_end) return b.compute_end-t;
        if (b.nbytes && b.sent<0) issue(b,t);
        if (b.nbytes && b.received<0) return -1;
        batches<<b.id<<','<<(s==PdStage::Decode)<<','<<worker<<','<<b.start<<','<<b.compute_end<<','
               <<b.nbytes<<','<<b.ticket<<','<<b.sent<<','<<b.received<<','<<t<<'\n';
        live.erase({s,worker});
        return 0;
    }
};
void run(bool grouped){
    Config c;
    Device dev(c);
    PdEngine e("requests.kvt","cluster.cfg",{c.host,c.page,true},[&](const PdRound& r){return dev.start(r);});
    dev.engine=&e;
    PdTopology net;
    vector<vector<int>> groups(e.prefillers(),vector<int>(e.decoders()));
    int aux=0;
    if (grouped) {
        // Each group owns one physical path. Migration and host traffic
        // retain a separate common bus in both comparison arms.
        ifstream f("paths.cfg");
        f.exceptions(ios::failbit|ios::badbit);
        int n;
        f>>n;
        check(n>0 && n<INT_MAX/c.hops && !c.split && !c.fixed[0] && !c.fixed[1] &&
              !c.per[0] && !c.per[1],"invalid grouped fabric");
        for (int j=0;j<n;++j) {
            Ns rate;
            f>>rate;
            check(rate>0,"nonpositive path price");
            net.links.insert(net.links.end(),c.hops,PdLink{c.setup,rate});
        }
        for (auto& row:groups) for(auto& g:row) {
            f>>g;
            check(g>=0 && g<n,"path group out of range");
        }
        aux=n*c.hops;
        net.links.push_back({c.setup,c.rate});
    } else net.links.assign(c.hops+c.split,PdLink{c.setup,c.rate});
    vector<int> route(c.hops);
    for (int d=0;d<e.decoders();++d){
        PdNode dst{PdPool::Decode,d},host{PdPool::Host,d};
        for (int p=0;p<e.prefillers();++p){
            iota(route.begin(),route.end(),groups[p][d]*c.hops);
            net.paths.push_back({{PdPool::Prefill,p},dst,route});
        }
        net.paths.push_back({dst,host,{aux}});
        net.paths.push_back({host,dst,{aux}});
        for (int i=0;i<e.decoders();++i) if (i!=d)
            net.paths.push_back({{PdPool::Decode,i},dst,{aux}});
    }
    e.topology(move(net));
    e.share_links(c.shared?PdSharing::Weighted:PdSharing::ReadyFIFO,PdPagePolicy(c.policy));
    e.progress([&](PdStage stage,int k,Ns t,span<const Ns> ids){return dev.resume(stage,k,t,ids);});
    if (c.cache) e.cache_policy({c.cache==1?PdCacheMode::Demand:PdCacheMode::Prefetch,c.budget});
    e.fix_routes(c.routes);
    for (int j=0;j<int(c.cancel.size());++j) if (c.cancel[j]>=0) e.cancel_at(j,c.cancel[j]);

    auto req=table("requests.csv","id,p,d,arrival_ns,admit_ns,first_ns,reserve_ns,start_ns,ready_ns,decode_ns,finish_ns,output");
    auto stop=table("cancelled.csv","id,p,d,cancel_ns,released_ns,first_ns,output");
    auto ev=table("events.csv","time_ns,event,id,worker,value");
    auto reserve=table("reservations.csv","time_ns,id,p,d,prompt_pages,full_pages,hit_pages,active_hit_pages,restored_pages,pd_pages");
    auto wire=table("commands.csv","serial,kind,id,d,lane,pages,bytes,queued_ns,start_ns,end_ns,key");
    auto service=table("service.csv","serial,part,hop,link,entered_ns,eligible_ns,first_service_ns,end_ns,queue_ns");
    auto slices=table("slices.csv","serial,part,hop,link,start_ns,end_ns,weight,total_weight,bytes,left");
    auto mem=table("resources.csv","time_ns,stage,worker,used,idle,writing,host,reading");
    auto move_log=table("moves.csv","time_ns,serial,id,src,dst,pages,prefetch,state,key");
    auto origins=table("origins.csv","time_ns,serial,id,d,key,pages,kind");
    set<Ns> flying;
    size_t completed=0;
    for (Ns t=e.next_ns();t>=0;t=e.next_ns()){
        auto& x=e.begin(t);
        while (auto r=e.pending()){
            e.assign(r->id,r->proposed_p);
            ev<<t<<",arrive,"<<r->id<<','<<r->proposed_p<<','<<r->prompt<<'\n';
        }
        e.schedule();
        if (c.audit) e.audit_owners();
        for (const auto& v:x.issued) check(flying.insert(v.serial).second,"duplicate DMA");
        for (const auto& v:x.delivered){
            check(flying.erase(v.serial)==1,"unmatched DMA");
            wire<<v.serial<<','<<int(v.kind)<<','<<v.id<<','<<v.d<<','<<v.lane<<','<<v.pages<<','<<v.bytes
                <<','<<v.queued_ns<<','<<v.start_ns<<','<<v.end_ns<<','<<v.key<<'\n';
        }
        for (const auto& v:x.hops){
            // Shared-flow PdHop::ready_ns records entry, before per-hop setup.
            const Ns eligible=v.ready_ns+c.setup;
            check(eligible<=v.start_ns && v.start_ns<v.end_ns,"invalid hop service interval");
            service<<v.serial<<','<<v.part<<','<<v.ordinal<<','<<v.link<<','<<v.ready_ns<<','<<eligible
                   <<','<<v.start_ns<<','<<v.end_ns<<','<<v.start_ns-eligible<<'\n';
        }
        for (auto v:x.slices)
            slices<<v.serial<<','<<v.part<<','<<v.ordinal<<','<<v.link<<','<<v.start_ns<<','<<v.end_ns<<','
                  <<v.weight<<','<<v.total_weight<<','<<v.served_bytes<<','<<v.remaining_bytes<<'\n';
        for (auto v:x.reserved)
            reserve<<t<<','<<v.id<<','<<v.p<<','<<v.d<<','<<v.prompt_pages<<','<<v.full_pages<<','<<v.hit_pages
                   <<','<<v.active_hit_pages<<','<<v.restored_pages<<','<<v.pd_pages<<'\n';
        for (auto v:x.unlocked) ev<<t<<",unlock,"<<v.id<<','<<v.p<<",0\n";
        for (auto id:x.published) ev<<t<<",publish,"<<id<<','<<c.routes.at(id).second<<",0\n";
        for (auto v:x.waits) ev<<t<<",wait,"<<v.id<<','<<v.d<<','<<int(v.reason)<<'\n';
        for (auto v:x.migration_hits) ev<<t<<",migrated_hit,"<<v.id<<','<<v.d<<','<<v.serial<<'\n';
        for (auto v:x.moves) move_log<<t<<','<<v.serial<<','<<v.id<<','<<v.from<<','<<v.to<<','<<v.pages
                                     <<','<<v.prefetch<<','<<int(v.state)<<','<<v.key<<'\n';
        for (auto v:x.migration_hits)
            origins<<t<<','<<v.serial<<','<<v.id<<','<<v.d<<','<<v.key<<','<<v.pages<<",3\n";
        for (auto v:x.restores)
            origins<<t<<','<<v.serial<<','<<v.id<<','<<v.d<<','<<v.key<<','<<v.pages<<",2\n";
        for (auto f:x.finished){
            req<<f.id<<','<<f.p<<','<<f.d<<','<<f.arrival_ns<<','<<f.admit_ns<<','<<f.first_ns<<','<<f.reserve_ns
               <<','<<f.start_ns<<','<<f.ready_ns<<','<<f.decode_ns<<','<<f.finish_ns<<','<<f.output<<'\n';
            ++completed;
        }
        for (auto v:x.cancelled){
            stop<<v.id<<','<<v.p<<','<<v.d<<','<<v.requested_ns<<','<<v.released_ns<<','<<v.first_ns<<','<<v.outputs<<'\n';
            ++completed;
        }
        for (int p=0;p<e.prefillers();++p) mem<<t<<",P,"<<p<<','<<e.used_p(p)<<",0,0,0,0\n";
        for (int d=0;d<e.decoders();++d){
            auto q=e.resources(d);
            mem<<t<<",D,"<<d<<','<<q.pinned<<','<<q.idle<<','<<q.write_locked<<','<<q.host_used<<','<<q.host_read_locked<<'\n';
        }
    }
    check(e.drained() && completed==c.routes.size() && flying.empty() && dev.live.empty(),"incomplete PD drain");
}
}
int main(int argc,char** argv){
    try {
        if (argc==2 && string(argv[1])=="--staging") sf23::Staging{}.run();
        else if (argc==2 && string(argv[1])=="--paths") run(true);
        else if (argc==1) run(false);
        else throw invalid_argument("invalid j2_23 mode");
    }
    catch (const std::exception& e){cerr<<"j2_23: "<<e.what()<<'\n'; return 1;}
}
