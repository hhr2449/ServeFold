#pragma once
// Internal to pd_engine.cpp, after the native pd17 definitions.
namespace sf21 {

// A physical P page can back several outstanding PD commands. Only completed
// prompts are public. An unfinished suffix is charged as private storage.
struct PrefillKV {
    struct Lease {
        int pages;
        std::vector<Run> refs; // unit pages retained by this job, in prompt order
    };
    pd17::Prefixes kv;
    bool coalesce=false;
    std::unordered_map<int,Lease> leases;
    std::unordered_map<int,std::pair<int,int>> origins; // allocated only for observed pages

    void rebind() {
        for (auto it=kv.idle.begin();it!=kv.idle.end();++it) kv.active.at(*it).age=it;
    }

    void event(PdChanges& out,PdPrefillOp op,int id,int p,int pages,
               int found=0,int used=0,int shared=0,int evicted=0,int miss=-1) const {
        out.prefill.push_back({op,id,p,found,used,shared,evicted,kv.pinned,kv.kept,pages,miss});
    }

    // Prepare native jobs before System::launch grants the batch. Never
    // inspect a waiting request earlier than the engine's FIFO admission.
    void admit(pd17::System& s,int p,PdChanges& out,const PdPrefillObserver& observe) {
        auto& src=s.src[p];
        int budget=src.budget;
        // Only a producer that finishes in this batch can donate. Earlier
        // chunks are still private until then. Track the part already held
        // at entry to separate carried pages from this grant's new work.
        struct Producer { int id, prior; };
        std::unordered_map<int,Producer> produced;
        auto grant=[&](const pd17::Job& j) {
            const int count=std::min({budget,src.chunk,j.a.p-j.pos});
            budget-=count;
            if (!coalesce || !count || j.pos+count!=j.a.p) return;
            const auto& path=s.path(j.id);
            const int resident=int(leases.at(j.id).refs.size());
            for (int i=resident;i<j.a.p/P;++i)
                produced.try_emplace(path[i].key,Producer{j.id,j.pos/P});
        };
        for (auto* j:src.active) grant(*j);
        while (budget && !src.wait.empty() && int(src.active.size())<src.width) {
            const int id=src.wait.front();
            const auto a=s.get(id);
            const auto& path=s.path(id);
            const int need=pages(a.p);
            auto hit=kv.lookup(path);
            const int found=hit.pages;
            // Even an exact multiple of P requires a final compute position.
            // The native unit is a whole page, so recompute that final page.
            if (hit.pages*P==a.p) {
                if (kv.active.at(path.back().key).refs) --hit.shared;
                --hit.pages;
            }
            const int miss=found<int(path.size())?path[found].key:-1;
            if (need-hit.shared>src.cap-kv.pinned) {
                event(out,PdPrefillOp::Wait,id,p,0,found,0,hit.shared,0,miss);
                break;
            }
            const auto before=kv.evicted;
            // The native LRU drops idle pages after removing this admission's
            // hits. Snapshot just the keys about to leave, preserving that order.
            std::vector<int> victims;
            int excess=kv.pinned+kv.kept+need-hit.pages-src.cap;
            if (observe && excess>0) {
                for (int key:kv.idle) {
                    const int index=origins.at(key).second;
                    if (index<hit.pages && path[index].key==key) continue;
                    victims.push_back(key);
                    if (!--excess) break;
                }
            }
            kv.reserve(path,s.in.widths,hit,need,src.cap);
            if (observe) {
                pd17::Host20::require(std::int64_t(victims.size())==kv.evicted-before,"P eviction count");
                for (int key:victims) {
                    pd17::Host20::require(!kv.active.contains(key),"P eviction identity");
                    const auto [source,index]=origins.at(key);
                    origins.erase(key);
                    observe(s.now,p,source,index,false);
                }
            }
            auto [slot,fresh]=leases.emplace(id,Lease{need,{path.begin(),path.begin()+hit.pages}});
            pd17::Host20::require(fresh,"duplicate P lease");
            event(out,PdPrefillOp::Admit,id,p,need,found,hit.pages,hit.shared,int(kv.evicted-before),miss);
            int past=hit.pages;
            if (!produced.empty()) {
                while (past<(a.p-1)/P) {
                    auto it=produced.find(path[past].key);
                    if (it==produced.end()) break;
                    auto& spans=out.batch_shares;
                    const auto [source,prior]=it->second;
                    if (spans.empty() || spans.back().id!=id || spans.back().producer!=source)
                        spans.push_back({p,id,source,past,0,0});
                    ++spans.back().pages;
                    if (past<prior) ++spans.back().prior_pages;
                    ++past;
                }
                out.prefill.back().batch_pages=past-hit.pages;
            }
            src.wait.pop_front();
            pd17::Job* j;
            if (s.vacant.empty()) j=&s.slots.emplace_back();
            else { j=s.vacant.back(); s.vacant.pop_back(); }
            *j=pd17::Job{a,id,p,-1,past*P,0,s.now};
            src.active.push_back(j);
            src.used+=need; // logical leases, including multiple readers
            src.peak=std::max(src.peak,kv.pinned);
            grant(*j);
            out.admitted.push_back({id,p,need});
        }
    }

    void publish(pd17::System& s,const pd17::Job& j,PdChanges& out,const PdPrefillObserver& observe) {
        auto& lease=leases.at(j.id);
        const auto& path=s.path(j.id);
        kv.commit(path,s.in.widths,int(lease.refs.size()));
        if (observe) for (size_t i=lease.refs.size();i<path.size();++i)
            if (origins.try_emplace(path[i].key,j.id,int(i)).second)
                observe(s.now,j.p,j.id,int(i),true);
        lease.refs=path;
        event(out,PdPrefillOp::Publish,j.id,j.p,lease.pages);
    }

    // Hit pages and host-restored keys are not PD sources. The restored
    // subset may be sparse, so release by key, not simply by prefix length.
    void reserve(pd17::System& s,const pd17::Job& j,const std::vector<int>& restored,
                 int remaining,PdChanges& out) {
        auto& lease=leases.at(j.id);
        if (lease.pages!=remaining) {
            std::vector<Run> released;
            auto next=restored.begin();
            int keep=0;
            for (auto r:lease.refs) {
                if (r.end<=j.hit || (next!=restored.end() && r.key==*next)) {
                    if (r.end>j.hit) ++next;
                    released.push_back({r.key,int(released.size())+1});
                } else {
                    lease.refs[keep]={r.key,keep+1};
                    ++keep;
                }
            }
            pd17::Host20::require(next==restored.end() && int(released.size())==lease.pages-remaining,
                                  "P restore or hit not covered by the source lease");
            lease.refs.resize(keep);
            kv.release(released,s.in.widths,int(released.size()));
            lease.pages=remaining;
        }
        event(out,PdPrefillOp::Reserve,j.id,j.p,remaining);
    }

    void unlock(pd17::System& s,int id,int p,PdChanges& out,bool queued) {
        if (!queued) {
            const auto& lease=leases.at(id);
            kv.release(lease.refs,s.in.widths,lease.pages);
            leases.erase(id);
        }
        event(out,PdPrefillOp::Unlock,id,p,0);
    }

    void audit(const pd17::Source& src) const {
        auto require=pd17::Host20::require;
        std::unordered_map<int,int> refs;
        std::int64_t logical=0,private_pages=0;
        for (const auto& [id,x]:leases) {
            require(x.pages>=int(x.refs.size()),"short P lease");
            logical+=x.pages;
            private_pages+=x.pages-int(x.refs.size());
            for (auto r:x.refs) ++refs[r.key];
        }
        int idle=0;
        for (const auto& [key,b]:kv.active) {
            if (!b.refs) ++idle;
            else require(refs.at(key)==b.refs,"P page references");
        }
        require(logical==src.used && private_pages+std::int64_t(refs.size())==kv.pinned &&
                idle==kv.kept && int(kv.idle.size())==idle && idle+refs.size()==kv.active.size() &&
                kv.pinned+idle<=src.cap,"P physical ownership");
    }
};
} // namespace sf21
