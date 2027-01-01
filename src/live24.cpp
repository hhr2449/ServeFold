// One calendar for native PD ownership, asynchronous device work and actual wire receipts.
#include "v21/fabric/pd_engine.hpp"
#include "live24_flow.hpp"
#if SF_TRACE24 || SF_ROWS24
#include "v21/fast/trace24.hpp"
#endif
#include <filesystem>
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
int option(const char* path,int limit=1){
    if (!filesystem::exists(path)) return 0;
    ifstream in(path);
    int mode;
    if (!(in>>mode) || mode<1 || mode>limit) throw invalid_argument(string(path)+" invalid option");
    return mode;
}
bool enabled(const char* path){ return option(path)!=0; }
ofstream table(const char* name,const char* header,bool emit=true){
    ofstream f;
    if (!emit) return f;
    f.exceptions(ios::badbit|ios::failbit);
    f.open(name);
    f<<setprecision(21)<<header<<'\n';
    return f;
}
Ns price(Ns base,Ns slope,Ns units){
    check(base>=0 && slope>=0 && units>=0 && (!slope || units<=(INT64_MAX-base)/slope),"invalid or overflowing price");
    return base+slope*units;
}
struct Numbers {
    ofstream out;
#if SF_ROWS24
    sf24::Rows24 buffer{out};
#endif
    Numbers(const char* path,const char* fields,bool emit):out(table(path,fields,emit)){}
    template<class First,class... Rest> void row(First first,Rest... rest){
#if SF_ROWS24
        buffer.ints(first,rest...);
#else
        out<<first;
        ((out<<','<<rest),...);
        out<<'\n';
#endif
    }
    void finish(){
#if SF_ROWS24
        buffer.finish();
#endif
        out.close();
    }
};
struct Config {
    const int request_mode=option("requests.cfg",2);
    const bool requests=request_mode!=0;
    const bool compact=requests || enabled("compact.cfg");
    const bool decode_first=enabled("first_token.cfg");
    Ns first_extra=0;
    map<Ns,Ns> p_prices;
    bool charged() const { return first_extra || !p_prices.empty(); }
    int page,host,setup,rate,shared,policy,split,serial,hops,cache,budget,audit;
    array<Ns,2> fixed,per;
    Config(){
        ifstream f("wire.cfg");
        f.exceptions(ios::failbit|ios::badbit);
        f>>page>>host>>setup>>rate>>shared>>policy>>split>>serial>>hops>>cache>>budget>>audit;
        for (int i=0;i<2;++i) f>>fixed[i]>>per[i];
        if (filesystem::exists("d_first_extra.cfg")){
            ifstream extra("d_first_extra.cfg");
            check(decode_first && (extra>>first_extra) && first_extra>0,
                  "d_first_extra.cfg needs a positive price and D first token");
        }
        if (filesystem::exists("p_prices.cfg")){
            ifstream prices("p_prices.cfg");
            int n;
            check((prices>>n) && n>0 && n<=65536,"invalid P price count");
            Ns previous=0;
            for (int i=0;i<n;++i){
                Ns width,ns;
                check((prices>>width>>ns) && previous<width && width<=65536 && ns>0,
                      "P prices require increasing positions and positive durations");
                p_prices.emplace_hint(p_prices.end(),width,ns);
                previous=width;
            }
        }
        check(hops>0 && hops<=16 && rate>0 && setup>=0 && policy>=0 && policy<=2 &&
              (shared || !policy) && cache>=0 && cache<=2,"invalid live wire options");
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
    // An uninterrupted compute ends on the native worker clock. Full
    // receipts and compute-side packets still require the progress hook.
    bool direct() const {
#if SF_CLOCK24
        return c.compact && !c.fixed[0] && !c.fixed[1] && !c.per[0] && !c.per[1];
#else
        return false;
#endif
    }
    Ns next=0;
    struct Work { Ns tokens[2]{},rounds[2]{},decode=-1; };
    vector<Work> work;
    Ns counts[2]{};
    Numbers grants{"grants.csv","batch,stage,worker,start_ns,id,tokens,past,outputs",!c.compact};
    Numbers batches{"batches.csv","batch,stage,worker,start_ns,compute_end_ns,bytes,ticket,send_ns,receive_ns,end_ns",!c.compact};
    Numbers charges{"charges.csv","batch,stage,worker,id,start_ns,positions,past,outputs,launch_ns,position_ns,first_extra_ns,compute_ns,compute_end_ns,p_quote_ns",c.charged()};
    explicit Device(Config& config):c(config){}
    void issue(Batch& b,Ns now){
        array<int,1> via={c.split?c.hops:0};
        b.ticket=engine->send_wire(via,b.nbytes);
        b.sent=now;
    }
    Ns start(const PdRound& r){
        int d=r.stage==PdStage::Decode;
        ++counts[d];
        Ns units=0;
        for (auto g:r.grants){
            units+=g.tokens;
            if (c.compact) {
                auto& a=work.at(g.id);
                if (d && !a.rounds[d]) a.decode=r.start_ns;
                a.tokens[d]+=g.tokens;
                ++a.rounds[d];
            } else grants.row(next,d,r.worker,r.start_ns,g.id,g.tokens,g.past,g.outputs);
        }
        Ns quote=0;
        if (!d && !c.p_prices.empty()){
            check(r.grants.size()==1,"P price requires one grant per round");
            auto it=c.p_prices.find(units);
            if (it==c.p_prices.end())
                throw invalid_argument("missing P price for "+to_string(units)+" executed positions at dispatch "+
                                       to_string(r.grants.front().id));
            quote=it->second;
        }
        Ns compute=quote?quote:price(r.launch_ns,r.token_ns,units);
        if (c.charged()) {
            const bool single=r.grants.size()==1;
            check(!d || !c.first_extra || single,"D first charge requires one grant per D round");
            const auto& g=r.grants.front();
            const Ns extra=d && g.outputs==0?c.first_extra:0;
            const Ns launch=quote?0:r.launch_ns;
            const Ns positions=compute-launch-quote;
            compute=price(compute,1,extra);
            charges.row(next,d,r.worker,single?g.id:-1,r.start_ns,units,single?g.past:-1,
                        single?g.outputs:-1,launch,positions,extra,compute,price(r.start_ns,1,compute),quote);
        }
        check(compute>0,"compute must advance time");
        if (direct()) {
            ++next;
            return compute;
        }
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
        if (!c.compact)
            batches.row(b.id,int(s==PdStage::Decode),worker,b.start,b.compute_end,b.nbytes,
                        b.ticket,b.sent,b.received,t);
        live.erase({s,worker});
        return 0;
    }
};
// Aggregate at the same points as the full tables. Success may precede a
// deferred source acknowledgement, so materialize only after global drain.
struct RequestRows {
    struct Attempt {
        int id,attempt;
        Ns arrival,start=-1,received=-1,ready=-1,first=-1,finish=-1,cancel=-1,released=-1,unlock=-1;
        int output=0,lookup=-1,reused=0,shared=0,hit=-1,active=-1,restored=-1;
    };
    vector<Attempt> rows;
    // Concurrent holds can sum to more than the last legal timestamp.
    using Sum=__uint128_t;
    Sum bytes[4]{},ack_wait=0,source_wait=0;
    Ns migrated=0,evicted=0;
    static string decimal(Sum n){
        string digits;
        do { digits.push_back(char('0'+n%10)); n/=10; } while (n);
        reverse(digits.begin(),digits.end());
        return digits;
    }
    void capture(const PdChanges& x){
        const Ns t=x.time_ns;
        for (auto v:x.acknowledged) ack_wait+=t-v.received_ns;
        for (const auto& v:x.prefill) if (v.op==PdPrefillOp::Admit) {
            auto& r=rows.at(v.id);
            r.lookup=v.lookup;
            r.reused=v.reused;
            r.shared=v.batch_pages;
            evicted+=v.evicted;
        }
        for (auto v:x.reserved) {
            auto& r=rows.at(v.id);
            r.hit=v.hit_pages;
            r.active=v.active_hit_pages;
            r.restored=v.restored_pages;
            // Host20 starts an all-local reservation at admission. No
            // inbound bytes arrive, so received_ns remains absent.
            if (!v.pd_pages && !v.restored_pages) r.start=t;
        }
        for (auto v:x.issued) if (v.kind==DmaKind::PD || v.kind==DmaKind::Read) {
            auto& r=rows.at(v.id);
            if (r.start<0) r.start=v.start_ns;
        }
        for (auto v:x.delivered) {
            bytes[int(v.kind)]+=v.bytes;
            if (v.kind==DmaKind::PD || v.kind==DmaKind::Read) rows.at(v.id).received=t;
        }
        for (int id:x.published) rows.at(id).ready=t;
        for (auto v:x.migration_hits) migrated+=v.pages;
        for (auto f:x.finished) {
            auto& r=rows.at(f.id);
            r.first=f.first_ns;
            r.finish=f.finish_ns;
            r.output=f.output;
        }
        for (auto v:x.cancelled) {
            auto& r=rows.at(v.id);
            r.first=v.first_ns;
            r.cancel=v.requested_ns;
            r.released=v.released_ns;
            r.output=v.outputs;
        }
    }
    template<class Jobs>
    void finish(const Jobs& jobs,const Device& dev,Ns last,size_t frames,size_t stopped) const {
        auto out=table("attempts.csv","dispatch_id,id,attempt,p,d,arrival_ns,admit_ns,p_end_ns,select_ns,reserve_ns,start_ns,received_ns,ready_ns,decode_ns,first_ns,finish_ns,cancel_ns,released_ns,unlock_ns,output,p_tokens,d_tokens,p_rounds,d_rounds,lookup_pages,reused_pages,batch_pages,hit_pages,active_hit_pages,restored_pages,pd_pages");
        for (size_t i=0;i<rows.size();++i) {
            const auto& r=rows[i];
            const auto& j=jobs[i];
            const auto& w=dev.work[i];
            const Ns p_end=j.d<0?r.finish:j.select;
            out<<i<<','<<r.id<<','<<r.attempt<<','<<j.p<<','<<j.d<<','<<r.arrival<<','<<j.admit<<','<<p_end
               <<','<<j.select<<','<<j.reserve<<','<<r.start<<','<<r.received<<','<<r.ready<<','<<w.decode
               <<','<<r.first<<','<<r.finish<<','<<r.cancel<<','<<r.released<<','<<r.unlock<<','<<r.output
               <<','<<w.tokens[0]<<','<<w.tokens[1]<<','<<w.rounds[0]<<','<<w.rounds[1]<<','<<r.lookup
               <<','<<r.reused<<','<<r.shared<<','<<r.hit<<','<<r.active<<','<<r.restored<<','<<j.pd<<'\n';
        }
        out.close();
        auto drain=table("drain.csv","time_ns,frames,p_batches,d_batches,submitted,completed,cancelled,pd_bytes,write_bytes,read_bytes,migration_bytes,migrated_hit_pages,prefill_evicted_pages,ack_wait_ns,source_wait_ns");
        drain<<last<<','<<frames<<','<<dev.counts[0]<<','<<dev.counts[1]<<','<<rows.size()
             <<','<<rows.size()-stopped<<','<<stopped;
        for (auto n:bytes) drain<<','<<decimal(n);
        drain<<','<<migrated<<','<<evicted<<','<<decimal(ack_wait)<<','<<decimal(source_wait)<<'\n';
        drain.close();
    }
};
void run(){
    const bool grouped=filesystem::exists("paths.cfg");
    Config c;
    Device dev(c);
    // Batch arms live in arms/NAME. Mode 2 shares only the immutable KVT;
    // each invocation still creates an independent engine and flow.
    const char* input=c.request_mode==2?"../../requests.kvt":"requests.kvt";
    PdEngine e(input,"cluster.cfg",{c.host,c.page,true},[&](const PdRound& r){return dev.start(r);});
    dev.engine=&e;
    check(c.p_prices.empty() || e.prefillers()==1,"P prices require one P worker");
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
    if (!dev.direct())
        e.progress([&](PdStage stage,int k,Ns t,span<const Ns> ids){return dev.resume(stage,k,t,ids);});
    if (c.cache) e.cache_policy({c.cache==1?PdCacheMode::Demand:PdCacheMode::Prefetch,c.budget});
    sf24::Flow flow(e);
    const bool prefill_cache=enabled("prefill_cache.cfg");
    const bool coalesce=enabled("prefill_coalesce.cfg");
    const auto reception=PdReception(option("d_slots.cfg",3));
    const bool source_step=enabled("p_release.cfg");
    const bool repeat=enabled("inflight_kv.cfg");
    Ns merged=0;
    e.live_terminals({.decode_first=c.decode_first,.prefill_cache=prefill_cache,
                      .coalesce=coalesce,.reception=reception,.source_step=source_step,
                      .repeat_inflight=repeat,.order=PdReadyOrder(option("d_order.cfg",2)),
                      .fractional=enabled("wire_clock.cfg")});
    RequestRows requests;
    const bool detail=!c.requests;
    ofstream acks;
    if (detail && (reception==PdReception::Step || reception==PdReception::Poll))
        acks=table("acknowledged.csv","serial,id,d,received_ns,ack_ns,cancelled");
    ofstream pending;
    if (detail && source_step)
        pending=table("source_ack.csv","serial,id,p,pages,ack_ns,unlock_ns");
    ofstream pc,shares;
    if (detail && prefill_cache) {
        const string header="time_ns,event,id,p,lookup_pages,reused_pages,shared_pages,evicted_pages,pinned,idle,lease_pages,miss_key";
        pc=table("prefill_cache.csv",(coalesce?header+",batch_pages":header).c_str());
        if (coalesce) shares=table("batch_share.csv","time_ns,p,id,producer,start_page,pages,prior_pages");
    }
    auto identities=table("identity.csv","dispatch_id,id,attempt",detail);
    Numbers frames{"frames.csv","time_ns,native_ns,submitted,finished,cancelled,unlocked,published,issued,delivered,inflight,live",!c.compact};
    auto leases=table("source.csv","id,p,d,admit_ns,select_ns,reserve_ns,unlock_ns,acquired_pages,pd_pages,unlock_pages",detail);
    auto issue=table("issued.csv","time_ns,serial,kind,id,d,pages,bytes,key",detail);
    auto req=table("requests.csv","id,p,d,arrival_ns,admit_ns,first_ns,reserve_ns,start_ns,ready_ns,decode_ns,finish_ns,output",detail);
    auto stop=table("cancelled.csv","id,p,d,cancel_ns,released_ns,first_ns,output",detail);
    auto ev=table("events.csv","time_ns,event,id,worker,value",detail);
    auto reserve=table("reservations.csv","time_ns,id,p,d,prompt_pages,full_pages,hit_pages,active_hit_pages,restored_pages,pd_pages",detail);
    auto wire=table("commands.csv","serial,kind,id,d,lane,pages,bytes,queued_ns,start_ns,end_ns,key",detail);
    auto service=table("service.csv","serial,part,hop,link,entered_ns,eligible_ns,first_service_ns,end_ns,queue_ns",!c.compact);
    auto slices=table("slices.csv","serial,part,hop,link,start_ns,end_ns,weight,total_weight,bytes,left",!c.compact);
    auto mem=table("resources.csv","time_ns,stage,worker,used,idle,writing,host,reading",!c.compact);
#if SF_TRACE24
    static_assert(SF_TRACE24>=1 && SF_TRACE24<=3);
    sf24::Resources24 monitor(mem,sf24::TraceMode(SF_TRACE24));
#endif
    auto move_log=table("moves.csv","time_ns,serial,id,src,dst,pages,prefetch,state,key",detail);
    auto origins=table("origins.csv","time_ns,serial,id,d,key,pages,kind",detail);
    set<Ns> flying;
    struct Placed {
        int p,hint,d=-1,pages=0,pd=-1;
        Ns admit=-1,select=-1,reserve=-1;
        bool unlocked=false,published=false,terminal=false;
        Ns parked=-1,serial=-1;
    };
    vector<Ns> held(e.prefillers());
    vector<Placed> jobs;
    size_t completed=0,stopped=0,frame_count=0,unlocks=0;
#if SF_QUIET24
    Quiet24 quiet;
    quiet.omit_waits=c.requests;
    // Only the affine, per-token price in Device::start is eligible.
    const bool fixed_decode=dev.direct() && !c.audit && !c.charged() && !c.cache && !enabled("no_skip.cfg");
#endif
    Ns last=-1;
    for (;;){
        const Ns native=e.next_ns(), t=flow.next_ns(native);
        if (t<0) break;
        check(t>last && (native<0 || t<=native),"nonmonotone live calendar or skipped event");
        last=t;
        ++frame_count;
        const auto& x=e.begin(t);
        flow.retire(x);
        const size_t before=jobs.size();
        while (flow.submit(e,t)){
            auto r=e.pending(false); // Flow owns the sole policy proposal.
            check(r && r->id==int(jobs.size()) && r->time_ns==t,"physical dispatch mismatch");
            const auto choice=flow.choose(*r);
            if (choice.d>=0) e.pin_decoder(r->id,choice.d);
            else check(choice.d==-2 || (choice.d==-1 && e.shape(choice.id).second==1),"invalid dynamic decoder");
            if (choice.cancel_ns!=-1) e.cancel_at(r->id,choice.cancel_ns);
            e.assign(r->id,choice.p);
            jobs.push_back({choice.p,choice.d});
            if (c.compact) dev.work.emplace_back();
            if (c.requests) requests.rows.push_back({choice.id,choice.attempt,t});
            else identities<<r->id<<','<<choice.id<<','<<choice.attempt<<'\n';
            if (detail) ev<<t<<",arrive,"<<r->id<<','<<choice.p<<','<<r->prompt<<'\n';
        }
        e.schedule();
        if (c.audit) e.audit_owners();
        if (c.requests) requests.capture(x);
        if (detail) for (auto v:x.acknowledged)
            acks<<v.serial<<','<<v.id<<','<<v.d<<','<<v.received_ns<<','<<t<<','<<v.cancelled<<'\n';
        if (detail && prefill_cache) {
            constexpr const char* labels[]={"admit","publish","reserve","unlock","wait"};
            for (auto v:x.prefill){
                pc<<t<<','<<labels[int(v.op)]<<','<<v.id<<','<<v.p<<','<<v.lookup<<','<<v.reused
                  <<','<<v.shared<<','<<v.evicted<<','<<v.pinned<<','<<v.idle<<','<<v.lease<<','<<v.miss;
                if (coalesce) pc<<','<<v.batch_pages;
                pc<<'\n';
            }
            for (auto v:x.batch_shares)
                shares<<t<<','<<v.p<<','<<v.id<<','<<v.producer<<','<<v.start_page<<','<<v.pages<<','<<v.prior_pages<<'\n';
        }
        for (const auto& v:x.issued){
            check(flying.insert(v.serial).second,"duplicate DMA");
            if (detail) issue<<t<<','<<v.serial<<','<<int(v.kind)<<','<<v.id<<','<<v.d<<','<<v.pages<<','<<v.bytes<<','<<v.key<<'\n';
        }
        for (const auto& v:x.delivered){
            check(flying.erase(v.serial)==1,"unmatched DMA");
            if (detail) wire<<v.serial<<','<<int(v.kind)<<','<<v.id<<','<<v.d<<','<<v.lane<<','<<v.pages<<','<<v.bytes
                <<','<<v.queued_ns<<','<<v.start_ns<<','<<v.end_ns<<','<<v.key<<'\n';
        }
        for (const auto& v:x.hops){
            // Shared-flow PdHop::ready_ns records entry, before per-hop setup.
            const Ns eligible=v.ready_ns+c.setup;
            check(eligible<=v.start_ns && v.start_ns<v.end_ns,"invalid hop service interval");
            if (!c.compact) service<<v.serial<<','<<v.part<<','<<v.ordinal<<','<<v.link<<','<<v.ready_ns<<','<<eligible
                   <<','<<v.start_ns<<','<<v.end_ns<<','<<v.start_ns-eligible<<'\n';
        }
        if (!c.compact) for (auto v:x.slices)
            slices<<v.serial<<','<<v.part<<','<<v.ordinal<<','<<v.link<<','<<v.start_ns<<','<<v.end_ns<<','
                  <<v.weight<<','<<v.total_weight<<','<<v.served_bytes<<','<<v.remaining_bytes<<'\n';
        for (auto v:x.admitted){
            auto& job=jobs.at(v.id);
            check(job.admit<0 && job.p==v.p && v.pages>0,"invalid source admission");
            job.admit=t;
            job.pages=v.pages;
            held[v.p]+=v.pages;
        }
        for (auto v:x.selected){
            auto& job=jobs.at(v.id);
            check(job.d<0 && job.p==v.p && job.admit>=0 && (job.hint<0 || job.hint==v.d),"wrong D placement");
            job.select=t;
            job.d=v.d;
        }
        for (auto v:x.reserved){
            auto& job=jobs.at(v.id);
            check(job.reserve<0 && job.p==v.p && job.d==v.d && job.pages==v.prompt_pages &&
                  v.pd_pages>=0 && v.pd_pages+v.hit_pages+v.restored_pages==job.pages,"invalid D reservation");
            job.reserve=t;
            job.pd=v.pd_pages;
            // Only the missing pages travel on PD. A host restore keeps no P page.
            held[v.p]-=job.pages-job.pd;
            if (detail) reserve<<t<<','<<v.id<<','<<v.p<<','<<v.d<<','<<v.prompt_pages<<','<<v.full_pages<<','<<v.hit_pages
                   <<','<<v.active_hit_pages<<','<<v.restored_pages<<','<<v.pd_pages<<'\n';
        }
        for (auto v:x.held_sources){
            auto& j=jobs.at(v.id);
            check(!j.unlocked && j.parked<0 && j.p==v.p && j.pd==v.pages,"unowned source acknowledgement");
            j.parked=t;
            j.serial=v.serial;
        }
        for (auto v:x.unlocked){
            auto& job=jobs.at(v.id);
            check(!job.unlocked && job.p==v.p,"wrong or duplicate source unlock");
            const int released=job.pd<0?job.pages:job.pd;
            if (c.requests) {
                requests.rows.at(v.id).unlock=t;
                if (job.parked>=0) requests.source_wait+=t-job.parked;
            } else if (job.parked>=0)
                pending<<job.serial<<','<<v.id<<','<<v.p<<','<<released<<','<<job.parked<<','<<t<<'\n';
            ++unlocks;
            held[v.p]-=released;
            if (detail) leases<<v.id<<','<<v.p<<','<<job.d<<','<<job.admit<<','<<job.select<<','<<job.reserve
                  <<','<<t<<','<<job.pages<<','<<job.pd<<','<<released<<'\n';
            job.unlocked=true;
            if (detail) ev<<t<<",unlock,"<<v.id<<','<<v.p<<",0\n";
        }
        for (int id:x.published){
            auto& job=jobs.at(id);
            check(job.d>=0 && !job.published,"publish without a unique destination");
            job.published=true;
            if (detail) ev<<t<<",publish,"<<id<<','<<job.d<<",0\n";
        }
        for (auto v:x.reconciled) {
            merged+=v.pages;
            if (detail) ev<<t<<",merge,"<<v.id<<','<<v.d<<','<<v.pages<<'\n';
        }
        if (detail) {
            for (auto v:x.waits) ev<<t<<",wait,"<<v.id<<','<<v.d<<','<<int(v.reason)<<'\n';
            for (auto v:x.migration_hits) ev<<t<<",migrated_hit,"<<v.id<<','<<v.d<<','<<v.serial<<'\n';
            for (auto v:x.moves) move_log<<t<<','<<v.serial<<','<<v.id<<','<<v.from<<','<<v.to<<','<<v.pages
                                         <<','<<v.prefetch<<','<<int(v.state)<<','<<v.key<<'\n';
            for (auto v:x.migration_hits)
                origins<<t<<','<<v.serial<<','<<v.id<<','<<v.d<<','<<v.key<<','<<v.pages<<",3\n";
            for (auto v:x.restores)
                origins<<t<<','<<v.serial<<','<<v.id<<','<<v.d<<','<<v.key<<','<<v.pages<<",2\n";
        }
        for (auto f:x.finished){
            auto& job=jobs.at(f.id);
            check(!job.terminal && (job.unlocked || job.parked>=0) && f.p==job.p && f.d==job.d &&
                  (job.published==(f.d>=0)) && !f.capacity,"unfinished or duplicate live result");
            job.terminal=true;
            if (detail) req<<f.id<<','<<f.p<<','<<f.d<<','<<f.arrival_ns<<','<<f.admit_ns<<','<<f.first_ns<<','<<f.reserve_ns
               <<','<<f.start_ns<<','<<f.ready_ns<<','<<f.decode_ns<<','<<f.finish_ns<<','<<f.output<<'\n';
            ++completed;
        }
        for (auto v:x.cancelled){
            ++stopped;
            auto& job=jobs.at(v.id);
            check(!job.terminal && job.unlocked && v.p==job.p && job.d==v.d,
                  "invalid cancellation ownership");
            job.terminal=true;
            if (detail) stop<<v.id<<','<<v.p<<','<<v.d<<','<<v.requested_ns<<','<<v.released_ns<<','<<v.first_ns<<','<<v.outputs<<'\n';
            ++completed;
        }
        if (c.audit) for (int p=0;p<e.prefillers();++p)
            check(held[p]==e.leased_p(p),"source page ledger disagrees with native leases");
#if SF_QUIET24
        if (fixed_decode && e.quiet_decode24(flow.next_ns(-1),quiet)) {
            frame_count+=quiet.frames;
            dev.next+=quiet.batches;
            dev.counts[1]+=quiet.batches;
            for (auto [id,n]:quiet.jobs) {
                auto& w=dev.work.at(id);
                w.tokens[1]+=n;
                w.rounds[1]+=n;
            }
        }
#endif
        if (c.compact) continue;
#if SF_TRACE24
        monitor.sample(t,e);
#else
        for (int p=0;p<e.prefillers();++p) mem<<t<<",P,"<<p<<','<<e.used_p(p)<<",0,0,0,0\n";
        for (int d=0;d<e.decoders();++d){
            auto q=e.resources(d);
            mem<<t<<",D,"<<d<<','<<q.pinned<<','<<q.idle<<','<<q.write_locked<<','<<q.host_used<<','<<q.host_read_locked<<'\n';
        }
#endif
        frames.row(t,native,jobs.size()-before,x.finished.size(),x.cancelled.size(),x.unlocked.size(),
                   x.published.size(),x.issued.size(),x.delivered.size(),flying.size(),jobs.size()-completed);
    }
    if (!c.compact) {
#if SF_TRACE24
        monitor.finish();
#endif
        mem.close();
        frames.finish();
        dev.grants.finish();
        dev.batches.finish();
    }
    if (c.charged()) dev.charges.finish();
    if (!flow.done() || !e.drained() || completed!=jobs.size() || unlocks!=jobs.size() ||
        !flying.empty() || !dev.live.empty()){
        auto blocked=table("blocked.csv","time_ns,graph_done,drained,submitted,terminal,inflight,batches");
        blocked<<last<<','<<flow.done()<<','<<e.drained()<<','<<jobs.size()<<','<<completed<<','<<flying.size()<<','<<dev.live.size()<<'\n';
        auto owners=table("blocked_jobs.csv","id,p,d,admit_ns,select_ns,reserve_ns,unlocked,published");
        for (size_t id=0;id<jobs.size();++id){
            const auto& j=jobs[id];
            if (!j.terminal || !j.unlocked) owners<<id<<','<<j.p<<','<<j.d<<','<<j.admit<<','<<j.select
                                 <<','<<j.reserve<<','<<j.unlocked<<','<<j.published<<'\n';
        }
        throw logic_error(c.requests?"unfinished live calendar: see blocked.csv and blocked_jobs.csv":
                                      "unfinished live calendar: see blocked.csv, blocked_jobs.csv and events.csv");
    }
    if (c.requests) requests.finish(jobs,dev,last,frame_count,stopped);
    else if (c.compact) {
        auto totals=table("work.csv","id,p_tokens,d_tokens,p_rounds,d_rounds");
        for (size_t id=0;id<dev.work.size();++id){
            auto& a=dev.work[id];
            totals<<id<<','<<a.tokens[0]<<','<<a.tokens[1]<<','<<a.rounds[0]<<','<<a.rounds[1]<<'\n';
        }
        auto drain=table("drain.csv","time_ns,frames,p_batches,d_batches,submitted,completed,cancelled");
        drain<<last<<','<<frame_count<<','<<dev.counts[0]<<','<<dev.counts[1]<<','<<jobs.size()
             <<','<<completed-stopped<<','<<stopped<<'\n';
    }
    flow.finish();
    if (repeat) {
        auto receipt=table("inflight.csv","policy,host_pages,merged_pages");
        receipt<<"repeat,"<<c.host<<','<<merged<<'\n';
        receipt.close();
    }
}
}
int main(){
    try { run(); }
    catch (const std::exception& e){cerr<<"live24: "<<e.what()<<'\n'; return 1;}
}
