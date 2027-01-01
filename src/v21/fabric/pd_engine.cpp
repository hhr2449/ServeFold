#include "pd_engine.hpp"
#if SF_CLAIMS24
#include "../fast/claims24.hpp"
#endif
#include "../cost/verification.hpp"
#include <map>
#include <set>
#include <array>

// H4 defines pd17::System in the CLI translation unit. Keep the unmodified
// implementation here, including its input interner and both batch schedulers.
// Only this translation unit includes it. Never invoke the embedded CLI.
#define main sf21_unused_pd17_main
#include "../../pd17.cpp"
#undef main
#include "prefill_kv.hpp"

namespace sf21 {
using pd17::Host20;
using pd17::Job;
static_assert(P == 16);

// Value-only state can be copied without carrying pointers to an old engine.
struct PdState {
    struct Destination { int index; bool migration; };
    struct Wire {
        deque<Host20::Command> queue;
        deque<Destination> destination;
    };
    vector<Wire> wires{2};
    optional<fabric_detail::Network> network;
    optional<PdFlowNetwork> flow;
    PdPagePolicy page_policy=PdPagePolicy::Whole;
    struct InFlight { Host20::Command cmd; Destination dest; int lane; };
    map<i64,InFlight> flying;
    map<i64,i64> queued_at; // FIFO commands whose first service starts later
    using Worker = pair<PdStage,int>;
    struct BatchState { i64 start; int pending; };
    map<Worker,BatchState> batches;
    map<i64,Worker> packets;
    i64 wire_end = -1;
    bool wire_clock = false;
    vector<PdWindow> p_windows, d_windows;
    map<pair<int,int>,vector<int>> decoder_pools;
    bool redirect = false, paired = false;
    map<int,PdMemory> pools;
    vector<i64> transitions;
    struct Stop { i64 requested, due; };
    unordered_map<int, Stop> stops;
    set<pair<i64, int>> deadlines;
    i64 cancelled = 0;
    struct Copy {
        PdMove move;
        vector<Run> path;
    };
    PdCachePolicy policy;
    vector<int> observed_load;
    i64 next_probe = -1;
    string input_path;
    vector<Row> templates;
    vector<bool> observed;
    struct Identity {
        int origin, tenant=0, model=0;
        bool capacity=false;
        int decoder=-1;
        int reservation=-1;
    };
    PdReadyOrder order=PdReadyOrder::Ready;
    int reservations=0;
    bool pinned_routes=false, live_terminals=false, decode_first=false;
    PdReception reception=PdReception::Pages;
    vector<deque<Host20::Command>> inbox;
    struct PollFrame {
        bool idle=false, received=false;
        int arrivals=0;
    };
    vector<PollFrame> polls;
    // First newly published edge of each path on an idle poll receiver.
    // Receipt-triggered retries and new P completions have different views.
    set<pair<int,int>> new_edges;
    bool step_receiver() const { return reception==PdReception::Step || reception==PdReception::Poll; }
    bool source_step=false,repeat_inflight=false;
    struct PendingRelease {
        int p,pages;
        optional<PdCancelled> cancellation;
    };
    map<int,PendingRelease> source_acks;
    vector<PrefillKV> p_cache;
    vector<Identity> identities;
    struct Sequence {
        PdStepKV kv;
        int width=0;
        vector<uint64_t> tail;
        bool labeled=false;
    };
    vector<Sequence> sequences;
    int context_limit = 524288;
    using ContentKey = tuple<int,int,int,int,array<uint64_t,P>>;
    map<ContentKey,int> contents;
    // Committed private suffixes whose leading page is locked by DMA.
    map<pair<int,int>,vector<int>> deferred_pages;
    map<tuple<int,int,int>,int> scoped_keys;
    unordered_map<uint64_t, int> page_keys;
    // Latest committed incarnation per (key,D). Delayed reports never
    // replace a newer registration. Recheck physical ownership on use.
    struct Location { i64 born, serial; };
    unordered_map<int, map<int, Location>> directory;
    unordered_map<i64, Copy> copying;
    unordered_set<int> attempted;
    i64 serial = 0;
    optional<PdSpan> span;
    bool enable_merge = false;
    bool feedback = false;
    ProgressFrontier frontier;
    WriteRetry retry;
    optional<PdMerge> merged;
    PdFoldStats fold_stats;
    int cursor = 0;
    bool open = false;
    PdChanges changes{};
};

struct PdEngine::Impl : PdState {
    pd17::System sys;
    // Host20 addresses a local decoder as dst[0]. Keep actual job.d, the
    // original prefix identities and the global source pool on every call.
    struct Endpoint {
        pd17::System& sys;
        pd17::Decoder* dst;
        Input& in = sys.in;
        vector<pd17::Source>& src = sys.src;
        pd17::Link& link = sys.link;
        i64& now = sys.now;
        i64& hits = sys.hits;
        i64& delayed = sys.delayed;
        ofstream& rows = sys.rows;
        const vector<Run>& path(int id) const { return sys.path(id); }
        void commit(Job& j) { sys.commit(j); }
        template<class... Args> void log(Args... args) { sys.log(args...); }
    };
    vector<unique_ptr<Host20>> hosts;
    optional<PdGeneration> generation;
    vector<Job*> candidates;
    PdClock clock;
    PdPrefillObserver observe_p;
    PdProgress progress;
    optional<Worker> pricing;
    vector<Grant> grants;

    Impl(const string& input, const string& config, PdHost spec, PdClock batch_clock)
        : clock(std::move(batch_clock)) {
        input_path = input;
        sys.configure(config, "step", "");
        if (!sys.reuse || !sys.link.atomic || sys.fair.channels != 1)
            throw invalid_argument("PD host requires reuse, command release and one channel");
        // A zero-page host discards evicted leaves instead of spilling.
        if (spec.pages < 0 || spec.pages > 1000000000 || spec.page_bytes < 1)
            throw invalid_argument("invalid PD host capacity or page size");
        // The single-host CLI hooks are disabled. Each retiring job is
        // forwarded to exactly one Host20 in collect().
        for (size_t i = 0; i < sys.dst.size(); ++i) {
            auto& h = *hosts.emplace_back(make_unique<Host20>());
            h.cap = spec.pages;
            h.page_bytes = spec.page_bytes;
            h.shared = spec.shared;
        }
        sys.load(input);
        if (input.ends_with(".kv5"))
            for (const auto& row : sys.in.rows) {
                int past = 0;
                for (auto [key, end] : row.runs) {
                    if (end - past != sys.in.widths.at(key))
                        throw invalid_argument("PD requires whole prefix runs, not partial KV5 keys");
                    past = end;
                }
            }
        sys.routes(config + ".routes");
        sys.ttft.start(sys.in.count(), false);
        sys.e2e.start(sys.in.count(), false);
    }

    // H4 owns its jobs in a deque. Every reference into that deque, and
    // every iterator into a residency list, must point inside this branch.
    Impl(const Impl& old, PdClock branch_clock, PdGeneration hooks, PdProgress resume)
        : PdState(old), clock(std::move(branch_clock)), progress(std::move(resume)) {
        if (old.wire_end >= 0 || old.pricing || !old.candidates.empty())
            throw logic_error("fork PD between API calls");
        if (bool(old.progress) != bool(progress) || bool(old.clock) != bool(clock) || bool(old.generation) != bool(hooks.width) ||
            bool(hooks.width) != bool(hooks.retire) ||
            bool(old.generation && old.generation->stop_first) != bool(hooks.stop_first))
            throw invalid_argument("rebind PD clock and generation on fork");
        if (old.generation) generation = std::move(hooks);
        const auto& s = old.sys;
        // Host20, not Link or Sharing, owns every transfer in this adapter.
        Host20::require(!s.host && !s.fees && s.link.queue.empty() && s.fair.lanes.empty(),
                        "unsupported native PD owner");
        sys.in = s.in;
        sys.mode = s.mode;
        sys.route = s.route;
        sys.reuse = s.reuse;
        sys.link = s.link;
        sys.fair = s.fair;
        sys.src = s.src;
        sys.dst = s.dst;
        sys.mapping = s.mapping;
        sys.slots = s.slots;
        sys.vacant = s.vacant;
        sys.ttft = s.ttft;
        sys.e2e = s.e2e;
        sys.ttft.v.reserve(s.ttft.v.capacity());
        sys.e2e.v.reserve(s.e2e.v.capacity());
        sys.now = s.now;
        sys.done = s.done;
        sys.delivered = s.delivered;
        sys.hits = s.hits;
        sys.delayed = s.delayed;
        sys.loops = s.loops;
        sys.source_wakes = s.source_wakes;
        sys.d_routes = s.d_routes;
        unordered_map<const Job*,Job*> relocated;
        for (size_t k=0; k<s.slots.size(); ++k) relocated.emplace(&s.slots[k], &sys.slots[k]);
        auto rebind = [&](Job*& j) { j = relocated.at(j); };
        for (auto& j : sys.vacant) rebind(j);
        for (auto& cache:p_cache) cache.rebind();
        for (auto& p : sys.src) for (auto& j : p.active) rebind(j);
        for (auto& d : sys.dst) {
            for (auto& j : d.blocked) rebind(j);
            for (auto& j : d.ready) rebind(j);
            for (auto& m : d.active) rebind(m.j);
            for (auto it=d.kv.idle.begin(); it!=d.kv.idle.end(); ++it)
                d.kv.active.at(*it).age = it;
        }
        for (auto& ptr : old.hosts) {
            const auto& src = *ptr;
            Host20::require(!src.pick && src.lanes[0].empty() && src.lanes[1].empty(),
                            "unsupported Host20 owner");
            auto& h = *hosts.emplace_back(make_unique<Host20>());
            h.cap = src.cap;
            h.page_bytes = src.page_bytes;
            h.shared = src.shared;
            h.serial = src.serial;
            h.last_inference = src.last_inference;
            h.deferred = src.deferred;
            h.refetch = src.refetch;
            h.discard = src.discard;
            h.host_evict = src.host_evict;
            h.choices = src.choices;
            h.used = src.used;
            h.writing = src.writing;
            h.reading = src.reading;
            h.peak = src.peak;
            h.peak_d = src.peak_d;
            copy_n(src.work, 3, h.work);
            h.host = src.host;
            h.lru = src.lru;
            h.tree = src.tree;
            h.owners = src.owners;
            h.pending = src.pending;
            for (auto it=h.lru.begin(); it!=h.lru.end(); ++it) h.host.at(*it).age = it;
            for (auto& entry : h.owners) rebind(entry.second.job);
        }
    }

    bool arriving() const {
        return cursor < sys.in.count() && sys.get(cursor).ts == sys.now;
    }

    bool closing(const PdWindow& w) const {
        return w.drain_ns >= 0 && sys.now >= w.drain_ns;
    }

    bool local_only(int d) const {
        return !d_windows.empty() &&
               (sys.now < d_windows[d].ready_ns || closing(d_windows[d]));
    }

    PdWorkerState status(PdStage stage, int index) const {
        const bool prefill = stage == PdStage::Prefill;
        const auto& windows = prefill ? p_windows : d_windows;
        const auto& w = windows.empty() ? PdWindow{} : windows.at(index);
        if (sys.now < w.ready_ns) return PdWorkerState::Starting;
        if (!closing(w)) return PdWorkerState::Serving;
        bool busy;
        if (prefill) busy = sys.src[index].outstanding != 0;
        else {
            const auto& d = sys.dst[index];
            const auto& h = *hosts[index];
            busy = d.outstanding || d.kv.pinned || h.writing || h.reading;
        }
        return busy ? PdWorkerState::Draining : PdWorkerState::Offline;
    }

    i64 next_transition() const {
        auto it = upper_bound(transitions.begin(), transitions.end(), sys.now);
        if (!deadlines.empty() && (it == transitions.end() || deadlines.begin()->first < *it))
            return deadlines.begin()->first;
        return it == transitions.end() ? -1 : *it;
    }

    int choose_p(int prompt) {
        if (p_windows.empty()) return sys.choose(sys.src, cursor, pages(prompt), cursor);
        struct Candidate { int cap, outstanding; };
        vector<Candidate> pool;
        pool.reserve(sys.src.size());
        for (size_t i = 0; i < sys.src.size(); ++i) {
            auto& p = sys.src[i];
            pool.push_back({closing(p_windows[i]) ? 0 : p.cap, p.outstanding});
        }
        return sys.choose(pool, cursor, pages(prompt), cursor);
    }

    void retire_prefills() {
        // System::retire(P) consults D capacity solely to select a new
        // destination. Mask draining workers for this decision only.
        vector<pair<int, int>> masked;
        for (int i = 0; i < int(d_windows.size()); ++i)
            if (closing(d_windows[i])) masked.emplace_back(i, exchange(sys.dst[i].cap, 0));
        for (auto& p : sys.src) if (p.end == sys.now) {
            if (generation || paired || redirect || pinned_routes || live_terminals || !decoder_pools.empty())
                retire_dynamic_prefill(p);
            else sys.retire(p);
            if (policy.mode == PdCacheMode::Prefetch)
                candidates.insert(candidates.end(), p.active.begin(), p.active.end());
        }
        for (auto [index, cap] : masked) sys.dst[index].cap = cap;
    }

    bool permitted(const Job& j, int d) const {
        if (paired && d != j.p) return false;
        if (pinned_routes && identities[j.id].decoder>=0 && identities[j.id].decoder!=d) return false;
        if (decoder_pools.empty()) return true;
        const auto& s = identities[j.id];
        const auto it = decoder_pools.find({s.tenant,s.model});
        return it != decoder_pools.end() && binary_search(it->second.begin(),it->second.end(),d);
    }

    // An already issued PD is guaranteed to release these P source pages,
    // even if cancelled. It can justify waiting, never admission or growth.
    bool after_unlock(int i,int need) const {
        auto pool=pools.find(i);
        if (pool==pools.end()) return false;
        const auto& m=pool->second;
        if (need>m.d_pages+m.limit) return false;
        int free=m.p_pages-sys.src[i].used;
        auto credit=[&](const Host20::Command& c,Destination dest) {
            if (dest.index==i && !dest.migration && c.kind==Host20::PD) free+=c.pages;
        };
        for (const auto& [serial,f]:flying) credit(f.cmd,f.dest);
        for (const auto& w:wires)
            for (size_t n=0;n<w.queue.size();++n) credit(w.queue[n],w.destination[n]);
        return need<=m.d_pages+free;
    }

    int target_for(const Job& j, bool early) const {
        if (early && live_terminals && !decode_first && j.a.d==1) return -1;
        int best = -1;
        const int need = generation || (early && decoder_pools.empty() && !redirect && !paired)
                         ? j.prompt() : j.full();
        for (int i=0; i<int(sys.dst.size()); ++i) {
            const auto& d = sys.dst[i];
            if (early && sys.route==pd17::Fixed && i!=sys.mapping.at(j.id).second) continue;
            if (!permitted(j,i)) continue;
            if (d.cap < need && (early || !after_unlock(i,need))) continue;
            if (early && (!d.blocked.empty() || local_only(i))) continue;
            if (!d_windows.empty() && closing(d_windows[i])) continue;
            if (best < 0 || d.outstanding < sys.dst[best].outstanding) best = i;
        }
        return best;
    }

    void enqueue_d(Job& j, int index) {
        j.d = index;
        if (live_terminals) changes.selected.push_back({j.id,j.p,index});
        auto& d = sys.dst[index];
        ++d.assigned;
        ++d.outstanding;
        if (!polls.empty() && polls[index].idle) ++polls[index].arrivals;
        if (d.blocked.empty() || reception==PdReception::Poll) d.retry = true;
        d.blocked.push_back(&j);
        d.peak_wait = max(d.peak_wait, i64(d.blocked.size()));
    }

    void redirect_waiters() {
        for (int i=0; i<int(d_windows.size()); ++i) {
            if (d_windows[i].drain_ns != sys.now) continue;
            auto& d = sys.dst[i];
            for (auto it=d.blocked.begin(); it!=d.blocked.end();) {
                auto& j = **it;
                const int next = target_for(j,false);
                if (next < 0) { ++it; continue; }
                // This queue owns only P. Any speculative DMA retains its
                // old destination and locks until its physical retirement.
                it = d.blocked.erase(it);
                --d.outstanding;
                changes.redirected.push_back({j.id,i,next});
                enqueue_d(j,next);
                d.retry = !d.blocked.empty();
            }
        }
    }

    // P's used includes DMA sources until their command actually retires.
    // D counts pending commands, active and staged pages, spill sources and
    // idle keys exactly once. Its capacity changes only at event boundaries.
    void resize_pools() {
        for (const auto& [i,m] : pools) {
            auto& d = sys.dst[i];
            const int cap = m.d_pages + min(m.limit,m.p_pages-sys.src[i].used);
            if (cap > d.cap && !d.blocked.empty()) d.retry = true;
            d.cap = cap;
        }
    }

    void settle_loans() {
        for (auto& [i,m] : pools) {
            auto& d = sys.dst[i];
            auto& h = *hosts[i];
            auto& kv = d.kv;
            auto used = [&]{ return kv.pinned+kv.kept+h.writing; };
            int discarded = 0;
            // Idle leaves have no floor on borrowed pages. Return them
            // without scheduling an extra DMA or revoking a live reference.
            while (used()>m.d_pages && kv.kept) {
                auto victim = find_if(kv.idle.begin(),kv.idle.end(),
                    [&](int key){return !h.tree.at(key).children;});
                Host20::require(victim!=kv.idle.end(),"no idle loan leaf");
                const int key=*victim, n=sys.in.widths[key], parent=h.tree.at(key).parent;
                Host20::require(!kv.active.at(key).refs,"busy loan leaf");
                kv.idle.erase(victim);
                kv.active.erase(key);
                kv.kept-=n;
                kv.evicted+=n;
                if (parent!=-1) --h.tree.at(parent).children;
                h.tree.erase(key);
                if (policy.mode!=PdCacheMode::Local) directory.at(key).erase(i);
                h.discard+=n;
                discarded+=n;
            }
            const int loan = max(0,used()-m.d_pages);
            Host20::require(loan<=m.limit && loan+sys.src[i].used<=m.p_pages,"physical loan capacity");
            if (loan!=m.borrowed || discarded)
                changes.loans.push_back({i,m.borrowed,loan,sys.src[i].used,kv.pinned,
                                         kv.kept,h.writing,discarded});
            m.borrowed=loan;
        }
    }

    void start_source(int i) {
        auto pool = pools.find(i);
        if (pool==pools.end()) return launch(i);
        const auto& m = pool->second;
        auto& p = sys.src[i];
        auto& d = sys.dst[i];
        // Protect previously accepted work if a full extent exceeds D's base.
        int protected_pages = m.borrowed;
        for (auto* j : d.blocked)
            protected_pages = max(protected_pages,j->full()-m.d_pages);
        p.cap = max(p.used,m.p_pages-protected_pages);
        if (!p.wait.empty() && pages(sys.get(p.wait.front()).p)>p.cap-p.used &&
            pages(sys.get(p.wait.front()).p)<=m.p_pages-p.used)
            changes.waits.push_back({p.wait.front(),i,PdWaitReason::Loan});
        launch(i);
        p.cap = m.p_pages;
    }

    void reclaim() {
        for (int i = 0; i < int(d_windows.size()); ++i) {
            if (status(PdStage::Decode, i) != PdWorkerState::Offline) continue;
            auto& kv = sys.dst[i].kv;
            auto& h = *hosts[i];
            if (!kv.kept && !h.used) continue;
            Host20::require(h.owners.empty() && h.pending.empty(), "retiring live decoder");
            if (policy.mode != PdCacheMode::Local)
                for (const auto& entry : kv.active) directory.at(entry.first).erase(i);
            kv.idle.clear();
            kv.active.clear();
            kv.kept = 0;
            h.tree.clear();
            h.lru.clear();
            h.host.clear();
            h.used = 0;
        }
    }

    // Native grouping depends on which later paths branch. Directory arms
    // use individual pages, numbered by first observation. Missing private
    // suffixes get distinct physical identities even when never reused.
    void prepare_pages() {
        auto& in = sys.in;
        // Native load drops a whole run crossing the prompt boundary. Only
        // in that case recover its complete prompt portion before assigning IDs.
        const bool cut = any_of(in.rows.begin(), in.rows.end(), [](const auto& r) {
            return r.shared > r.p / P && (r.runs.empty() ? 0 : r.runs.back().end) < r.p / P;
        });
        if (cut) in = Input(input_path, true, false);
        if (in.flat_count) {
            in.rows.resize(in.flat_count);
            for (int i = 0; i < in.flat_count; ++i) {
                auto& r = in.rows[i];
                const auto a = in.resident[i];
                r.ts = a.ts;
                r.p = a.p;
                r.d = a.d;
            }
            in.flat_count = 0;
            vector<Arrival16>().swap(in.resident);
        }
        in.widths.clear();
    }

    int fresh() {
        auto& w = sys.in.widths;
        if (w.size() == INT_MAX) throw overflow_error("PD page identity overflow");
        w.push_back(1);
        return int(w.size() - 1);
    }

    int intern(const Identity& s, int parent, int origin, const uint64_t* tokens) {
        array<uint64_t,P> block;
        copy_n(tokens, P, block.begin());
        auto [it, added] = contents.try_emplace(ContentKey{s.tenant,s.model,parent,origin,block});
        if (added) it->second = fresh();
        return it->second;
    }

    void observe_pages(int id) {
        auto& in = sys.in;
        auto& r = in.rows[id];
        vector<Run> original;
        original.swap(r.runs);
        const int count = r.p / P;
        r.runs.reserve(count);
        auto page = [&](uint64_t label) {
            auto [it, inserted] = page_keys.try_emplace(label);
            if (inserted) it->second = fresh();
            r.runs.push_back({it->second, int(r.runs.size()) + 1});
        };
        for (auto [key, end] : original) {
            const int length = end - int(r.runs.size());
            for (int j = 0; j < length; ++j) page((uint64_t(key) << 32) | unsigned(j));
        }
        for (int j = 0; j < min(count, int(r.path.size())); ++j) page(r.path[j]);
        while (int(r.runs.size()) < count) r.runs.push_back({fresh(), int(r.runs.size()) + 1});
        vector<u32>().swap(r.path);
        r.shared = count;
    }

    void published(const Job& j) {
        // receive() just appended this job. Order only confirmed jobs,
        // never stall for an in-flight predecessor or preempt active jobs.
        if (order!=PdReadyOrder::Ready) {
            auto& ready=sys.dst[j.d].ready;
            auto before=[&](const Job* x,const Job* y) {
                if (order==PdReadyOrder::Reserve)
                    return identities[x->id].reservation<identities[y->id].reservation;
                return tie(x->a.ts,x->id)<tie(y->a.ts,y->id);
            };
            if (ready.size()>1 && before(&j,ready[ready.size()-2])) {
                auto* last=ready.back();
                ready.pop_back();
                ready.insert(lower_bound(ready.begin(),ready.end(),last,before),last);
            }
        }
        changes.published.push_back(j.id);
        if (policy.mode != PdCacheMode::Local)
            for (auto [key, end] : sys.path(j.id))
                if (end > j.hit) directory[key][j.d] = {sys.now, -1};
    }

    int locate(int key, int target) {
        auto entry = directory.find(key);
        if (entry == directory.end()) return -1;
        auto& locations = entry->second;
        for (auto it = locations.begin(); it != locations.end();) {
            const auto& [index, location] = *it;
            auto& kv = sys.dst[index].kv;
            auto block = kv.active.find(key);
            const i64 age = sys.now - location.born;
            if (block == kv.active.end()) {
                it = locations.erase(it);
                continue;
            }
            ++it;
            // Expiry affects remote discovery only. A locally visible copy
            // still needs its original serial for later hit attribution.
            if (index == target || local_only(index) || age < policy.report_delay_ns ||
                (policy.ttl_ns && age >= policy.ttl_ns)) continue;
            if (policy.move_source && (block->second.refs || hosts[index]->tree.at(key).children))
                continue;
            return index;
        }
        if (locations.empty()) directory.erase(entry);
        return -1;
    }

    fabric_detail::Network::Booking book(PdNode from, PdNode to, int pages, i64 ticket, int prompt=0) {
        if (!flow) return network->book(from,to,pages,sys.now,ticket,changes.hops);
        const auto& path = network->path(from,to);
        if (from.pool==PdPool::Prefill && page_policy!=PdPagePolicy::Whole)
            flow->send_pages(ticket,path,pages,page_policy==PdPagePolicy::LongFirst?prompt:0);
        else flow->send(ticket,path,i64(pages)*hosts.front()->page_bytes);
        return {path.back(),sys.now,-1};
    }

    // No queue ordering on a shared link. Only actual completions enter
    // the native retirement queues, in global serial order.
    void enqueue(int lane, const Host20::Command& c, Destination dest) {
        if (flow) flying.emplace(c.serial, InFlight{c,dest,lane});
        else {
            wires[lane].queue.push_back(c);
            wires[lane].destination.push_back(dest);
        }
    }

    // Move one whole missing run. No speculative eviction or uncommitted
    // source can be used to create space. A demand miss retains its P lock.
    bool migrate(int id, int target, bool early) {
        if (policy.budget_pages == 0 || attempted.count(id) || local_only(target)) return false;
        const auto& path = sys.path(id);
        auto& dst = sys.dst[target];
        auto& h = *hosts[target];
        const auto hit = dst.kv.lookup(path);
        auto it = find_if(path.begin(), path.end(), [&](Run r) { return r.end > hit.pages; });
        if (it == path.end()) return false;
        const int key = it->key, n = sys.in.widths[key];
        if (n > policy.budget_pages || h.pending.count(key) || h.host.count(key) ||
            n > dst.cap - dst.kv.pinned - dst.kv.kept - h.writing) return false;
        const int source = locate(key, target);
        if (source < 0) return false;
        // A queued migration can strand the request's remaining PD behind
        // intervening bookings. Decline before taking references or budget.
        const PdNode from{PdPool::Decode, source}, to{PdPool::Decode, target};
        if (policy.idle_only && !(flow ? flow->idle(network->path(from,to)) :
                                 network ? network->idle(from, to, sys.now)
                                          : wires[0].queue.empty())) return false;
        auto& src = sys.dst[source];
        vector<Run> prefix(path.begin(), next(it));
        const int total = it->end;
        const auto available = src.kv.lookup(prefix);
        Host20::require(available.pages == total, "incomplete migration source");
        int lane = 0;
        i64 start, end;
        if (network) {
            auto b = book(from,to,n,serial);
            lane = b.lane;
            start = b.start;
            end = b.end;
        } else {
            start = wires[0].queue.empty() ? sys.now : wires[0].queue.back().end;
            end = time_after(start, sys.link.setup + sys.link.delta * n);
        }
        src.kv.reserve(prefix, sys.in.widths, available, total, src.cap);
        dst.kv.reserve(prefix, sys.in.widths, hit, total, dst.cap);
        h.pending.emplace(key, -1);
        PdMove move{serial++, id, source, target, key, n, early, PdMoveState::Queued};
        copying.emplace(move.serial, Copy{move, std::move(prefix)});
        // Share the real FIFO with native commands. Migration has its own
        // retirement path and never decrements a P outstanding count.
        enqueue(lane,{Host20::PD, id, key, n, move.serial, start, end, -1},{target,true});
        if (start > sys.now) queued_at.emplace(move.serial,sys.now);
        changes.issued.push_back({DmaKind::Migration, id, target, lane, key, n, move.serial,
                                  i64(n) * h.page_bytes, sys.now, start, end});
        changes.moves.push_back(move);
        attempted.insert(id);
        policy.budget_pages -= n;
        return true;
    }

    void retire_copy(i64 command) {
        auto& copy = copying.at(command);
        auto& m = copy.move;
        auto& path = copy.path;
        const int total = path.back().end;
        const int parent = path.size() == 1 ? -1 : path[path.size() - 2].key;
        auto& src = sys.dst[m.from];
        auto& dst = sys.dst[m.to];
        auto& from = *hosts[m.from];
        auto& to = *hosts[m.to];
        auto& block = src.kv.active.at(m.key);
        // A target closing at this very timestamp could otherwise discard
        // the new copy immediately after removing the live source.
        // A borrowed destination cannot promise residency after its last
        // pin drops. Do not destroy a primary on such a speculative move.
        const auto pool = pools.find(m.to);
        const bool transient = pool!=pools.end() &&
            dst.kv.pinned+dst.kv.kept+to.writing>pool->second.d_pages;
        if (m.state == PdMoveState::Queued && (local_only(m.to) ||
            (policy.move_source && (transient || block.refs != 1 || from.tree.at(m.key).children))))
            m.state = PdMoveState::Conflict;
        Host20::require(to.pending.at(m.key) == -1, "migration registration owner");
        to.pending.erase(m.key);
        if (m.state == PdMoveState::Queued) {
            dst.kv.commit(path, sys.in.widths, total - m.pages);
            Host20::require(to.tree.emplace(m.key, Host20::Node{parent, 0}).second,
                            "duplicate migration target");
            if (parent >= 0) ++to.tree.at(parent).children;
            directory[m.key][m.to] = {sys.now, m.serial};
            m.state = policy.move_source ? PdMoveState::Moved : PdMoveState::Copied;
        }
        src.kv.release(path, sys.in.widths, total);
        if (m.state == PdMoveState::Cancelled || m.state == PdMoveState::Conflict) {
            // Only the ancestors had references. The private missing suffix
            // is returned by release(total) without registering a new key.
            path.pop_back();
        }
        dst.kv.release(path, sys.in.widths, total);
        if (m.state == PdMoveState::Moved) {
            src.kv.idle.erase(block.age);
            src.kv.kept -= m.pages;
            src.kv.active.erase(m.key);
            if (parent >= 0) --from.tree.at(parent).children;
            from.tree.erase(m.key);
            directory.at(m.key).erase(m.from);
        }
        if (!src.blocked.empty()) src.retry = true;
        if (!dst.blocked.empty()) dst.retry = true;
        changes.moves.push_back(m);
        copying.erase(command);
    }

    void schedule_probe() {
        next_probe = -1;
        if (!policy.probe_ns || !policy.budget_pages) return;
        // Recompute from live admissions. Finished or cancelled prompts
        // leave no dangling timer, including on an in-flight fork.
        for (auto& p:sys.src) for (auto* j:p.active) {
            if (sys.now-j->admit>=policy.probe_ns) continue;
            const auto due = time_after(j->admit,policy.probe_ns);
            if (next_probe<0 || due<next_probe) next_probe=due;
        }
    }

    void prefetch() {
        // A retiring P batch already contributed all its remaining members.
        if (next_probe==sys.now)
            for (auto& p:sys.src) if (p.end>=0)
                for (auto* j:p.active) if (sys.now-j->admit==policy.probe_ns)
                    candidates.push_back(j);
        // An existing P grant already has its prompt, including its prefix.
        // Observe only net D load changes, not future grant end times.
        if (policy.watch_load && policy.budget_pages) {
            bool changed=false;
            for (size_t i=0; i<sys.dst.size(); ++i) {
                const int load=sys.dst[i].outstanding;
                changed |= exchange(observed_load[i],load)!=load;
            }
            if (changed) {
                candidates.clear();
                for (auto& p:sys.src) for (auto* j:p.active) candidates.push_back(j);
            }
        }
        for (auto* j : candidates) {
            if (!policy.budget_pages) break;
            if (sys.now-j->admit < policy.probe_ns) continue;
            if (auto it=stops.find(j->id); it!=stops.end() && it->second.requested<=sys.now) continue;
            const int target = target_for(*j,true);
            if (target >= 0) migrate(j->id, target, true);
        }
        candidates.clear();
    }

    i64 duration(PdStage stage, int index, const pd17::NodeConfig& worker) {
        if (progress) {
            pricing.emplace(stage,index);
            batches.emplace(*pricing,BatchState{sys.now,0});
        }
        wire_end = sys.now;
        const i64 ns = clock({stage, index, sys.now, worker.launch, worker.token, grants});
        if (progress) {
            const auto pending = batches.at(*pricing).pending;
            pricing.reset();
            wire_end = -1;
            if (ns == -1 && pending) return numeric_limits<i64>::max()-sys.now;
        }
        if (ns <= 0) throw invalid_argument("PD batch must advance or wait for a packet");
        if (ns < wire_end - sys.now) throw invalid_argument("PD batch ends before wire delivery");
        wire_end = -1;
        return ns;
    }

    // Use the native scheduler to decide grants. With an external clock, run
    // its provisional position arithmetic at a local origin so even a cheap
    // batch near INT64_MAX cannot overflow on a price that will be discarded.
    void launch(int index) {
        if (!clock) return sys.launch(index);
        auto& p = sys.src[index];
        if (!p_cache.empty()) p_cache[index].admit(sys,index,changes,observe_p);
        grants.clear();
        for (auto* j : p.active) grants.push_back({j->id, 0, j->pos, 0});
        const size_t old = grants.size();
        const i64 at = sys.now, busy = p.busy;
        sys.now = p.busy = 0;
        sys.launch(index);
        sys.now = at;
        p.busy = busy;
        if (!p_cache.empty()) Host20::require(p.active.size()==old,"uncached P admission");
        if (p.end < 0) return;
        size_t count = 0;
        for (size_t i = 0; i < p.active.size(); ++i) {
            auto& j = *p.active[i];
            if (i >= old) {
                j.admit = at;
                if (live_terminals) changes.admitted.push_back({j.id,index,j.prompt()});
            }
            const int past = i < old ? grants[i].past : 0;
            if (j.pos == past) continue; // budget exhausted before this member
            if (count == grants.size()) grants.emplace_back();
            grants[count++] = {j.id, j.pos - past, past, 0};
        }
        grants.resize(count);
        const i64 ns = duration(PdStage::Prefill, index, p);
        p.end = time_after(at, ns);
        if (!progress) p.busy += ns;
    }

    void dispatch(int index) {
        auto& d = sys.dst[index];
        if (generation) return launch_steps(index);
        if (!clock) return sys.dispatch(d);
        const size_t old = d.active.size();
        const i64 at = sys.now;
        if (decode_first) {
            // Native step-mode dispatch ordinarily schedules d-1 remaining
            // outputs. Admit this cohort with d instead. The KV extent and
            // the user's requested output count stay unchanged.
            while (!d.ready.empty() && int(d.active.size())<d.width) {
                auto* j=d.ready.front();
                d.ready.pop_front();
                d.active.push_back({j,d.round+j->a.d,int(d.joined++)});
            }
        }
        sys.now = 0;
        sys.dispatch(d);
        sys.now = at;
        if (d.end < 0) return;
        d.start = at;
        grants.clear();
        for (size_t i = 0; i < d.active.size(); ++i) {
            auto& m = d.active[i];
            auto& j = *m.j;
            if (i >= old) j.decode = at;
            const int outputs = j.a.d - int(m.due - d.round);
            grants.push_back({j.id, 1, j.a.p + max(0,outputs - 1), outputs});
        }
        d.first_cost = duration(PdStage::Decode, index, d);
        d.end = time_after(at, d.first_cost); // step, busy charged at retirement
    }

    void abandon(int id, int p, int d, Job* slot, int outputs) {
        if (!deferred_pages.empty()) deferred_pages.erase({d,id});
        if (slot) sys.vacant.push_back(slot);
        if (d >= 0) {
            auto& decoder = sys.dst[d];
            --decoder.outstanding;
            if (!decoder.blocked.empty()) decoder.retry = true;
        }
        PdCancelled record{id,p,d,outputs,stops.at(id).requested,sys.now,
                           slot && (!decode_first || outputs) ? slot->first : -1};
        auto held=source_acks.find(id);
        if (held!=source_acks.end()) held->second.cancellation=record;
        else changes.cancelled.push_back(record);
        attempted.erase(id);
        stops.erase(id);
        ++cancelled;
    }

    bool owns(int id) const {
        auto match = [id](const Job* j){ return j->id == id; };
        for (const auto& p : sys.src)
            if (find(p.wait.begin(),p.wait.end(),id)!=p.wait.end() ||
                any_of(p.active.begin(),p.active.end(),match)) return true;
        for (size_t d=0; d<hosts.size(); ++d) {
            const auto& wait = sys.dst[d].blocked;
            if (hosts[d]->owners.count(id) || any_of(wait.begin(),wait.end(),match)) return true;
        }
        return false;
    }

    void unlock(int id,int p,bool queued=false) {
        if (!p_cache.empty()) p_cache[p].unlock(sys,id,p,changes,queued);
        changes.unlocked.push_back({id,p});
    }

    // An acknowledgement arriving inside a non-preemptive P round waits for
    // that worker. The D-side job slot may already have been recycled.
    void flush_sources() {
        for (auto it=source_acks.begin();it!=source_acks.end();) {
            auto& release=it->second;
            auto& p=sys.src[release.p];
            if (p.end!=sys.now) { ++it; continue; }
            p.used-=release.pages;
            --p.outstanding;
            unlock(it->first,release.p);
            if (release.cancellation) {
                release.cancellation->released_ns=sys.now;
                changes.cancelled.push_back(*release.cancellation);
            }
            it=source_acks.erase(it);
        }
    }

    void stop_request(int id) {
        auto& stop = stops.at(id);
        if (stop.requested == sys.now)
            for (auto& entry : copying) {
                auto& m = entry.second.move;
                if (m.id == id) m.state = PdMoveState::Cancelled;
            }
        auto defer = [&](i64 until) {
            if (progress) { stop.due = -2; return; } // tied to actual batch retirement
            stop.due = until;
            deadlines.emplace(until, id);
        };
        auto release_p = [&](int p, Job* j) {
            auto& src = sys.src[p];
            if (j) src.used -= j->prompt();
            --src.outstanding;
            unlock(id,p,!j);
            abandon(id, p, j ? j->d : -1, j, !decode_first && j && j->first >= 0 ? 1 : 0);
        };
        auto matches = [id](const Job* j) { return j->id == id; };
        for (int i = 0; i < int(sys.src.size()); ++i) {
            auto& p = sys.src[i];
            auto wait = find(p.wait.begin(), p.wait.end(), id);
            if (wait != p.wait.end()) {
                p.wait.erase(wait);
                return release_p(i, nullptr);
            }
            auto it = find_if(p.active.begin(), p.active.end(), matches);
            if (it != p.active.end()) {
                if (p.end > sys.now) return defer(p.end);
                auto* j = *it;
                // A new stop at this exact boundary must not delete a completed
                // P-only request. retire_prefills and collect will retire its stop.
                if (live_terminals && !decode_first && stop.requested==sys.now && p.end==sys.now &&
                    j->a.d==1 && j->pos==j->a.p) return;
                p.active.erase(it);
                return release_p(i, j);
            }
        }
        for (int i = 0; i < int(sys.dst.size()); ++i) {
            auto& d = sys.dst[i];
            auto wait = find_if(d.blocked.begin(), d.blocked.end(), matches);
            if (wait != d.blocked.end()) {
                auto* j = *wait;
                d.blocked.erase(wait);
                return release_p(j->p, j);
            }
            auto& owners = hosts[i]->owners;
            auto owned = owners.find(id);
            if (owned == owners.end()) continue;
            // Keep both reservations until the last contributing command.
            if (owned->second.remaining) {
                stop.due = -1;
                return;
            }
            auto* j = owned->second.job;
            int outputs = generation ? sequences[id].kv.outputs() : int(!decode_first);
            auto ready = find(d.ready.begin(), d.ready.end(), j);
            if (ready != d.ready.end()) d.ready.erase(ready);
            else {
                if (d.end > sys.now) return defer(d.end);
                auto active = find_if(d.active.begin(), d.active.end(),
                                      [j](const auto& m) { return m.j == j; });
                Host20::require(active != d.active.end(), "cancelled D member");
                if (generation) {
                    d.computed += sequences[id].kv.staged();
                    complete_step(*j, true);
                } else outputs = j->a.d - int(active->due - d.round);
                // A stop requested inside this round owns its compute cost
                // but does not deliver the not-yet-retired token.
                if (!generation && d.end == sys.now) d.computed += d.span;
                d.active.erase(active);
            }
            d.kv.release(sys.path(id), sys.in.widths, generation ? sequences[id].kv.held() : j->full());
            owners.erase(owned);
            return abandon(id, j->p, i, j, outputs);
        }
        throw logic_error("missing PD cancellation owner");
    }

    void retire_pd(const Job& j,int pages) {
        auto& p=sys.src[j.p];
        p.used-=pages;
        --p.outstanding;
        ++sys.link.visits;
        ++sys.link.updates;
    }

    // Normal Host20::advance publishes at remaining==0. A cancelled inbound
    // command instead returns its source and rolls back the hidden suffix.
    void retire_cancelled(const Host20::Command& cmd, int index) {
        auto& h = *hosts[index];
        auto& d = sys.dst[index];
        auto& r = h.owners.at(cmd.id);
        auto& j = *r.job;
        if (cmd.kind == Host20::PD) retire_pd(j,cmd.pages);
        else {
            for (int key : r.keys) {
                auto& slot = h.host.at(key);
                Host20::require(slot.state == Host20::Reading, "cancelled host read");
                slot.state = Host20::Idle;
                h.lru.push_back(key);
                slot.age = prev(h.lru.end());
            }
            h.reading -= cmd.pages;
        }
        if (!d.blocked.empty()) d.retry = true;
        if (--r.remaining) return;
        vector<Run> hits;
        for (auto run : sys.path(j.id)) {
            if (run.end <= j.hit) hits.push_back(run);
            else if (!repeat_inflight) {
                Host20::require(h.pending.at(run.key) == j.id, "cancelled suffix owner");
                h.pending.erase(run.key);
            }
        }
        d.kv.release(hits, sys.in.widths, j.full());
        h.owners.erase(j.id);
        abandon(j.id, j.p, index, &j, int(!decode_first));
    }

    // System::finish returns its slot to vacant. Copy the record before
    // System::launch can reuse the same address for an unrelated request.
    void collect(size_t from) {
        for (size_t i = from; i < sys.vacant.size(); ++i) {
            auto& j = *sys.vacant[i];
            if (!deferred_pages.empty()) deferred_pages.erase({j.d,j.id});
            if (auto it = stops.find(j.id); it != stops.end()) {
                deadlines.erase({it->second.due, j.id});
                stops.erase(it);
            }
            attempted.erase(j.id);
            changes.finished.push_back({j.id, j.p, j.d, j.a.d, j.a.ts, j.admit, j.first,
                                        j.reserve, j.start, j.ready, j.decode, sys.now,
                                        !templates.empty() && identities[j.id].capacity});
            if (j.d < 0) unlock(j.id,j.p);
            else {
                Endpoint local{sys, &sys.dst[j.d]};
                hosts[j.d]->finish(local, j);
            }
        }
    }

    DeviceWake settle() {
        DeviceWake done;
        auto frame = flow->advance(sys.now);
        changes.slices = std::move(frame.slices);
        changes.hops = std::move(frame.hops);
        map<Worker,vector<i64>> receipts;
        for (auto ticket : frame.done) {
            if (auto packet = packets.find(ticket); packet != packets.end()) {
                receipts[packet->second].push_back(ticket);
                --batches.at(packet->second).pending;
                packets.erase(packet);
            } else {
                done.global = true;
                auto transfer = flying.extract(ticket);
                Host20::require(!transfer.empty(),"unowned DMA");
                auto& [cmd,dest,lane] = transfer.mapped();
                cmd.end = sys.now;
                wires[lane].queue.push_back(cmd);
                wires[lane].destination.push_back(dest);
            }
        }
        auto wake = [&](Job* j) {
            auto stop = stops.find(j->id);
            if (stop != stops.end() && stop->second.due == -2) {
                stop->second.due = sys.now;
                deadlines.emplace(sys.now,j->id);
            }
        };
        for (auto it=batches.begin(); it!=batches.end();) {
            auto& [worker,batch] = *it;
            auto [stage,k] = worker;
            const bool prefill = stage == PdStage::Prefill;
            auto& end = prefill ? sys.src[k].end : sys.dst[k].end;
            if (end != sys.now && !receipts.contains(worker)) { ++it; continue; }
            pricing = worker;
            const i64 delay = progress(stage,k,sys.now,receipts[worker]);
            pricing.reset();
            if (delay == 0) {
                Host20::require(!batch.pending,"batch completed with outstanding packets");
                if (prefill) done.global = true;
                else done.decoder(k);
                end = sys.now;
                if (prefill) {
                    sys.src[k].busy += sys.now-batch.start;
                    for (auto* j : sys.src[k].active) wake(j);
                } else {
                    sys.dst[k].first_cost = sys.now-batch.start;
                    for (auto m : sys.dst[k].active) wake(m.j);
                }
                it = batches.erase(it);
            } else {
                if (delay<0 && (delay!=-1 || !batch.pending))
                    throw logic_error("device wait without a packet");
                end = delay<0 ? numeric_limits<i64>::max() : time_after(sys.now,delay);
                ++it;
            }
        }
        return done;
    }

    // In repeat mode the hidden suffix belongs to a physical dispatch,
    // never to a global key. At acknowledgement keep existing published
    // nodes and attach only missing children. Prefixes::commit joins the
    // visible references and returns redundant pages, including idle hits.
    void publish_replica(const Host20::Command& cmd,int index) {
        auto& h=*hosts[index];
        auto& d=sys.dst[index];
        auto& owner=h.owners.at(cmd.id);
        auto& j=*owner.job;
        Host20::require(cmd.kind==Host20::PD && owner.remaining==1 && cmd.pages==j.prompt()-j.hit,
                        "invalid replica receipt");
        retire_pd(j,cmd.pages);
        owner.remaining=0;
        int parent=-1;
        bool fence=!polls.empty() && polls[index].idle;
        for (auto [key,end]:sys.path(j.id)) {
            if (end>j.hit) {
                auto [it,added]=h.tree.try_emplace(key,Host20::Node{parent,0});
                Host20::require(it->second.parent==parent,"different replica parent");
                if (added && parent!=-1) ++h.tree.at(parent).children;
                if (added && fence) {
                    new_edges.emplace(index,key);
                    fence=false;
                }
            }
            parent=key;
        }
        const auto before=d.kv.duplicate;
        sys.commit(j);
        if (d.kv.duplicate!=before)
            changes.reconciled.push_back({j.id,index,int(d.kv.duplicate-before)});
        if (!d.blocked.empty()) d.retry=true;
        published(j);
    }

    // Physical service has already ended. Deferred inbound commands keep
    // ownership of their source and hidden D reservation until this point.
    void acknowledge(Host20::Command cmd,int index,int lane) {
        auto& h=*hosts[index];
        auto& d=sys.dst[index];
        Endpoint local{sys,&d};
        if (cmd.kind!=Host20::Write) {
            if (cmd.kind==Host20::PD) {
                const int p=h.owners.at(cmd.id).job->p;
                auto& src=sys.src[p];
                if (source_step && src.end>sys.now) {
                    // Transfer the source claim to the pending ack before
                    // Host20 or retire_cancelled drops the command's claim.
                    source_acks.emplace(cmd.id,PendingRelease{p,cmd.pages,{}});
                    src.used+=cmd.pages;
                    ++src.outstanding;
                    changes.held_sources.push_back({cmd.serial,cmd.id,p,cmd.pages});
                } else unlock(cmd.id,p);
            }
            const auto stop=stops.find(cmd.id);
            const bool cancelled=stop!=stops.end() && stop->second.due<0;
            if (step_receiver())
                changes.acknowledged.push_back({cmd.serial,cmd.end,cmd.id,index,cancelled});
            if (cancelled) {
                if (!network) wires[lane].queue.pop_front();
                return retire_cancelled(cmd,index);
            }
            if (flow && h.owners.at(cmd.id).remaining==1) h.owners.at(cmd.id).job->ready=sys.now;
            if (repeat_inflight) return publish_replica(cmd,index);
        }
        const auto before=d.ready.size();
        if (network) {
            // Apply just this receipt; Host20's staging lane has no wire clock.
            cmd.end=sys.now;
            h.lanes[0].push_back(cmd);
            h.advance(local);
        } else {
            h.lanes[lane].swap(wires[lane].queue);
            h.advance(local);
            h.lanes[lane].swap(wires[lane].queue);
        }
        if (d.ready.size()>before) published(*d.ready.back());
    }

    void advance() {
        for (int i=0;i<int(inbox.size());++i) {
            auto& pending=inbox[i];
            if (sys.dst[i].end>sys.now) continue;
            while (!pending.empty()) {
                acknowledge(pending.front(),i,0);
                pending.pop_front();
            }
        }
        // A tie can belong to different D partitions. Expose only the
        // winning FIFO to Host20::advance, which also starts its successor.
        for (;;) {
            int lane = -1;
            for (int k = 0; k < int(wires.size()); ++k) {
                auto& q = wires[k].queue;
                if (!q.empty() && q.front().end == sys.now &&
                    (lane < 0 || q.front().serial < wires[lane].queue.front().serial)) lane = k;
            }
            if (lane < 0) return;
            auto& wire = wires[lane];
            const auto [index, migration] = wire.destination.front();
            const auto& cmd = wire.queue.front();
            changes.retired.push_back(cmd.serial);
            const auto kind = migration ? DmaKind::Migration : cmd.kind == Host20::PD ? DmaKind::PD :
                              cmd.kind == Host20::Read ? DmaKind::Read : DmaKind::Write;
            auto queued = queued_at.extract(cmd.serial);
            changes.delivered.push_back({kind,cmd.id,index,lane,cmd.key,cmd.pages,cmd.serial,
                i64(cmd.pages)*hosts[index]->page_bytes,queued.empty()?cmd.start:queued.mapped(),cmd.start,sys.now});
            if (migration) {
                retire_copy(cmd.serial);
                wire.queue.pop_front();
                wire.destination.pop_front();
                continue;
            }
            if (step_receiver() && cmd.kind!=Host20::Write && sys.dst[index].end>sys.now)
                inbox[index].push_back(cmd);
            else acknowledge(cmd,index,lane);
            if (network) wire.queue.pop_front();
            wire.destination.pop_front();
        }
    }

    void route_commands(Host20& h, Job& j) {
        const PdNode p{PdPool::Prefill, j.p}, d{PdPool::Decode, j.d}, host{PdPool::Host, j.d};
        bool incoming = false;
        for (auto& c : h.lanes[0]) {
            const auto from = c.kind == Host20::PD ? p : c.kind == Host20::Write ? d : host;
            const auto to = c.kind == Host20::Write ? host : d;
            const auto b = book(from,to,c.pages,c.serial,j.a.p);
            c.start = b.start;
            c.end = b.end;
            if (c.kind != Host20::Write) {
                if (!incoming) j.start = c.start;
                incoming = true;
                j.ready = flow ? -1 : max(j.ready, c.end);
            }
            enqueue(b.lane,c,{j.d,false});
            record(c, j.d, b.lane, h.page_bytes);
        }
        h.lanes[0].clear();
    }

    void record(const Host20::Command& c, int d, int lane, int page_bytes) {
        if (!network) wires[lane].destination.push_back({d, false});
        auto kind = c.kind == Host20::PD ? DmaKind::PD :
                    c.kind == Host20::Read ? DmaKind::Read : DmaKind::Write;
        if (c.start > sys.now) queued_at.emplace(c.serial,sys.now);
        changes.issued.push_back({kind, c.id, d, lane, c.key, c.pages, c.serial,
                                  i64(c.pages) * page_bytes, sys.now, c.start, c.end});
    }

    // An idle poll tied with a P completion may already return credit,
    // but that P's reservation only matched the preceding directory.
    // Do not hide an older prefix when an incoming replica rejoins it.
    pd17::Prefixes::Match reservation_match(const Job& j) const {
        const auto& kv=sys.dst[j.d].kv;
        const auto& path=sys.path(j.id);
        if (new_edges.empty() || j.first!=sys.now) return kv.lookup(path);
        pd17::Prefixes::Match m;
        for (auto [key,end]:path) {
            auto it=kv.active.find(key);
            if (it==kv.active.end() || new_edges.contains({j.d,key})) break;
            if (it->second.refs) m.shared+=end-m.pages;
            m.pages=end;
        }
        return m;
    }

    PdWaitReason wait_reason(const Job& j, const Host20& h, i64 deferred) const {
        const auto& d = sys.dst[j.d];
        const auto& path = sys.path(j.id);
        const auto m = reservation_match(j);
        if (h.deferred != deferred) {
            for (auto [key, end] : path) if (end > m.pages) {
                auto pending = h.pending.find(key);
                if (pending != h.pending.end())
                    return pending->second < 0 ? PdWaitReason::Migration : PdWaitReason::PendingKey;
                auto slot = h.host.find(key);
                if (slot != h.host.end() && slot->second.state == Host20::Writing)
                    return PdWaitReason::Writing;
            }
        }
        if (j.full() - m.shared > d.cap - d.kv.pinned) return PdWaitReason::Pinned;
        if (j.full() - m.pages > d.cap - d.kv.pinned - d.kv.kept) return PdWaitReason::HostLocked;
        return PdWaitReason::Writing;
    }

    template<class Attempt>
    bool issue(Job& j, Attempt attempt) {
        const int index = j.d;
        auto& h = *hosts[index];
        // Native submit() sees both real FIFO tails, including earlier
        // decoders' work and any previously booked migrations.
        if (!network)
            for (int k = 0; k < 2; ++k) h.lanes[k].swap(wires[k].queue);
        h.serial = serial;
        size_t old[2]{h.lanes[0].size(), h.lanes[1].size()};
        const bool admitted = attempt();
        // A failed attempt can still have issued several spill writes.
        if (network) route_commands(h, j);
        else for (int lane = 0; lane < 2; ++lane) {
            auto& q = h.lanes[lane];
            for (size_t k = old[lane]; k < q.size(); ++k)
                record(q[k], index, lane, h.page_bytes);
            q.swap(wires[lane].queue);
        }
        serial = h.serial;
        return admitted;
    }

    void retire_dynamic_prefill(pd17::Source& p) {
        p.end = -1;
        // All terminal P grants release their pages at this boundary.
        // Otherwise member order can change a peer's capacity outcome.
        const bool lending = !pools.empty();
        if (lending) {
            for (auto* j : p.active) if (j->pos==j->a.p) {
                if (j->a.d!=1 && generation && generation->stop_first && generation->stop_first(j->id))
                    j->a.d=1;
                if (!decode_first && j->a.d==1) p.used-=j->prompt();
            }
            resize_pools();
        }
        size_t keep = 0;
        for (auto* j : p.active) {
            if (j->pos < j->a.p) { p.active[keep++] = j; continue; }
            j->first = sys.now;
            if (!p_cache.empty()) p_cache[j->p].publish(sys,*j,changes,observe_p);
            const bool done = (!decode_first && j->a.d == 1) ||
                (!lending && generation && generation->stop_first && generation->stop_first(j->id));
            // Job::full tracks the physical extent. The template retains the limit.
            if (generation) j->a.d = 1;
            const int target = done ? -1 : target_for(*j,false);
            if (target < 0) {
                identities[j->id].capacity = !done;
                j->a.d = 1;
                if (!lending || !done) p.used -= j->prompt();
                --p.outstanding;
                sys.finish(*j);
                continue;
            }
            ++sys.d_routes;
            enqueue_d(*j,target);
        }
        p.active.resize(keep);
    }

    bool publish_key(int index, int id, int key) {
        auto& h = *hosts[index];
        if (h.pending.count(key)) return false;
        if (auto slot = h.host.find(key); slot != h.host.end()) {
            if (slot->second.state != Host20::Idle) return false;
            h.lru.erase(slot->second.age);
            h.host.erase(slot);
            --h.used;
        }
        auto& kv = sys.dst[index].kv;
        auto& path = sys.in.rows[id].runs;
        const int parent = path.empty() ? -1 : path.back().key;
        const bool reused = kv.active.count(key);
        const int end = int(path.size()) + 1;
        path.push_back({key,end});
        kv.commit(vector<Run>{{key,end}},sys.in.widths,0);
        if (!reused) {
            h.tree.emplace(key,Host20::Node{parent,0});
            if (parent >= 0) ++h.tree.at(parent).children;
            if (policy.mode != PdCacheMode::Local) directory[key][index] = {sys.now,-1};
        }
        changes.committed.push_back({id,index,key,end,reused});
        return true;
    }

    // One DMA publisher per key. After the command retires, alias its
    // resident page or use the private page if the transfer was cancelled.
    void resolve_pages() {
        for (auto it=deferred_pages.begin(); it!=deferred_pages.end();) {
            auto [d,id] = it->first;
            auto& pages = it->second;
            auto k = pages.begin();
            while (k!=pages.end() && publish_key(d,id,*k)) ++k;
            if (k==pages.end()) it = deferred_pages.erase(it);
            else {
                pages.erase(pages.begin(),k);
                ++it;
            }
        }
    }

    void publish_step(Job& j, const PdStep& step, const PdStepResult& result) {
        if (result.inputs.empty()) return;
        auto& s = sequences[j.id];
        const auto& path = sys.path(j.id);
        const auto owner = pair{j.d,j.id};
        auto wait = deferred_pages.find(owner);
        int extent = int(path.size()) + (wait==deferred_pages.end() ? 0 : int(wait->second.size()));
        if (extent * P + int(s.tail.size()) != step.past()) return;
        for (auto input : result.inputs) {
            s.tail.push_back(input);
            if (int(s.tail.size()) < P) continue;
            const int parent = wait!=deferred_pages.end() ? wait->second.back()
                                : path.empty() ? -1 : path.back().key;
            const bool partial = !s.labeled && j.a.p % P && extent == j.a.p / P;
            const auto& identity = identities[j.id];
            const int key = intern(identity, parent, partial ? identity.origin : -1, s.tail.data());
            s.tail.clear();
            ++extent;
            if (wait!=deferred_pages.end()) wait->second.push_back(key);
            else if (!publish_key(j.d,j.id,key))
                wait = deferred_pages.emplace(owner,vector<int>{key}).first;
        }
    }

    void complete_step(Job& j, bool cancel) {
        auto& s = sequences[j.id];
        const auto step = s.kv.step(j.d, sys.now);
        const auto result = generation->retire(step, s.kv.staged(), cancel);
        const auto event = s.kv.complete(step, result, cancel);
        changes.steps.push_back(event);
        sys.dst[j.d].kv.pinned -= event.held_peak - s.kv.held();
        j.a.d = s.kv.outputs();
        s.width = 0;
        if (event.emitted) publish_step(j, step, result);
    }

    void retire_steps(pd17::Decoder& d) {
        d.end = -1;
        d.busy += sys.now - d.start;
        ++d.round;
        vector<Job*> continuing;
        for (auto m : d.active) {
            auto& j = *m.j;
            auto& kv = sequences[j.id].kv;
            d.computed += kv.staged();
            complete_step(j, false);
            if (!kv.terminal()) continuing.push_back(&j);
            else {
                d.kv.release(sys.path(j.id), sys.in.widths, j.full());
                --d.outstanding;
                sys.finish(j);
            }
        }
        d.active.clear();
        d.ready.insert(d.ready.begin(), continuing.begin(), continuing.end());
        if (!d.blocked.empty()) d.retry = true;
    }

    void launch_steps(int index) {
        auto& d = sys.dst[index];
        if (d.active.empty()) return;
        d.start = sys.now;
        d.span = 1;
        grants.clear();
        for (auto m : d.active) {
            auto& kv = sequences[m.j->id].kv;
            grants.push_back({m.j->id, kv.staged(), kv.past(), kv.outputs()});
        }
        d.first_cost = clock ? duration(PdStage::Decode, index, d)
                             : verification_price(grants, d.launch, d.token, 0, 0).duration_ns();
        d.end = time_after(sys.now, d.first_cost);
    }

    // Local D memory only. Host20 still issues real PD
    // commands and owns every job through its final token. Unlike its
    // single-writer policy, the uncommitted suffix has no key registration.
    bool admit_replica(Endpoint& local,Host20& h,Job& j) {
        auto& d=*local.dst;
        const auto& path=sys.path(j.id);
        const auto m=reservation_match(j);
        auto& kv=d.kv;
        if (j.full()-m.shared>d.cap-kv.pinned) return false;
        // Repeat has no host, migration or external victim policy. Pin the
        // hit path once, then evict before exposing the reservation. An idle
        // ancestor follows all its children in LRU: every child pins the
        // entire prefix, and release visits descendants first. Removing
        // protected hits leaves exactly the old eligible victim at the head.
        // Defer Prefixes' own trimming so we can update the tree atomically.
        kv.reserve(path,sys.in.widths,m,j.full(),INT_MAX);
        while (kv.pinned+kv.kept>d.cap) {
            const int key=kv.idle.front(),pages=sys.in.widths[key];
            const auto& node=h.tree.at(key);
            Host20::require(!node.children && !kv.active.at(key).refs,"expected an idle leaf");
            if (node.parent>=0) --h.tree.at(node.parent).children;
            h.tree.erase(key);
            kv.idle.pop_front();
            kv.active.erase(key);
            kv.kept-=pages;
            kv.evicted+=pages;
            h.discard+=pages;
        }
        Host20::require(h.owners.emplace(j.id,Host20::Reservation{&j,{}}).second,"duplicate replica owner");
        d.blocked.pop_front();
        h.peak_d=max(h.peak_d,d.kv.pinned+d.kv.kept);
        j.reserve=sys.now;
        j.hit=m.pages;
        sys.hits+=m.pages;
        sys.delayed+=sys.now>j.first;
        auto& p=sys.src[j.p];
        p.used-=m.pages;
        const int pd=j.prompt()-m.pages;
        if (pd) h.submit(local,j,Host20::PD,pd,-1,-1);
        else {
            --p.outstanding;
            j.start=j.ready=sys.now;
            sys.commit(j);
        }
        return true;
    }

    void reserve(int index) {
        auto& d = sys.dst[index];
        auto& h = *hosts[index];
        Endpoint local{sys, &d};
        d.retry = false;
        i64 opportunities=d.width-int(d.active.size());
        // An idle D polls once per newly arriving P request, including
        // multiple retirements from one P batch. While busy those wakes
        // are coalesced. No unused credit carries across a timestamp.
        if (!polls.empty() && polls[index].arrivals>1)
            opportunities*=polls[index].arrivals;
        while (!d.blocked.empty()) {
            Job& j = *d.blocked.front();
            ++d.probes;
            // Host20 retains exactly one owner from D reservation through
            // the final token or physical cancellation, including hidden DMA.
            if (step_receiver() && d.end>sys.now) {
                changes.waits.push_back({j.id,index,PdWaitReason::Step});
                break;
            }
            // Poll limits this wake's new work. Older in-flight copies
            // still own physical pages but do not spend this wake's budget.
            const auto receiving=h.owners.size()-(reception==PdReception::Step?d.ready.size():0);
            if (reception==PdReception::Poll ? !opportunities :
                reception!=PdReception::Pages && receiving>=size_t(d.width)) {
                changes.waits.push_back({j.id,index,PdWaitReason::Slot});
                break;
            }
            if (policy.mode != PdCacheMode::Local && migrate(j.id, index, false)) {
                changes.waits.push_back({j.id, index, PdWaitReason::Migration});
                break;
            }
            if (retry.enabled && retry.waiting(index,j.id,h.writing,sys.now)) {
                changes.waits.push_back({j.id,index,PdWaitReason::Writing});
                break;
            }
            const int pinned = d.kv.pinned;
            const i64 deferred = h.deferred;
            const bool admitted = issue(j, [&]{ return repeat_inflight?admit_replica(local,h,j):h.admit(local,j); });
            if (!admitted) {
                const auto reason = wait_reason(j,h,deferred);
                changes.waits.push_back({j.id,index,reason});
                if (retry.enabled && reason==PdWaitReason::Writing && h.deferred==deferred) {
                    const int missing = j.full()-d.kv.lookup(sys.path(j.id)).pages;
                    const int free = d.cap-d.kv.pinned-d.kv.kept-missing;
                    if (free>=0 && h.writing>free) retry.certify(index,j.id,free,sys.now);
                }
                break;
            }
            if (reception==PdReception::Poll) --opportunities;
            if (order==PdReadyOrder::Reserve) identities[j.id].reservation=reservations++;
            const auto& owner = h.owners.at(j.id);
            const int restored = owner.restored;
            // Host20 aggregates every restored key into its last command.
            for (int key : owner.keys)
                changes.restores.push_back({serial - 1, j.id, index, key, sys.in.widths[key]});
            if (policy.mode != PdCacheMode::Local)
                for (auto [key, end] : sys.path(j.id)) {
                    if (end > j.hit) break;
                    const i64 origin = directory.at(key).at(index).serial;
                    if (origin >= 0)
                        changes.migration_hits.push_back({origin, j.id, index, key, sys.in.widths[key]});
                }
            const int pd = j.prompt() - j.hit - restored;
            changes.reserved.push_back({j.id, j.p, j.d, j.prompt(), j.full(), j.hit,
                                        j.full() - (d.kv.pinned - pinned), restored, pd});
            if (!p_cache.empty()) p_cache[j.p].reserve(sys,j,owner.keys,pd,changes);
            if (!pd) unlock(j.id,j.p);
            if (!owner.remaining) published(j);
        }
    }

    void prepare_steps(int index) {
        auto& d = sys.dst[index];
        if (d.end >= 0 || (paired && sys.src[index].end >= 0)) return;
        auto& h = *hosts[index];
        Endpoint local{sys, &d};
        while (!d.ready.empty()) {
            // A blocked grower must not prevent a smaller ready owner from
            // releasing its pages. Probe once per timestamp in ready order.
            for (auto it = d.ready.begin(); it != d.ready.end() && int(d.active.size()) < d.width;) {
                auto& j = **it;
                auto& s = sequences[j.id];
                auto step = s.kv.step(index, sys.now);
                step.free_pages = d.cap - d.kv.pinned - d.kv.kept - h.writing;
                step.contenders = int(d.ready.size()+d.active.size()+d.blocked.size())-1;
                step.held_pages = s.kv.held();
                if (!s.width) s.width = generation->width(step);
                const int extra = s.kv.extra(s.width), held = s.kv.held();
                j.a.d = s.kv.outputs() + s.width;
                if (extra && !issue(j, [&]{ return h.room(local,j,{held,held}); })) {
                    j.a.d = s.kv.outputs();
                    const auto reason = extra > d.cap - d.kv.pinned ? PdWaitReason::Pinned :
                        extra > d.cap - d.kv.pinned - d.kv.kept ? PdWaitReason::HostLocked :
                        PdWaitReason::Writing;
                    changes.waits.push_back({j.id,index,reason});
                    ++it;
                    continue;
                }
                const int free = d.cap - d.kv.pinned - d.kv.kept - h.writing;
                Host20::require(s.kv.stage(step,s.width,free), "generation staging space");
                d.kv.pinned += extra;
                d.kv.peak = max(d.kv.peak,d.kv.pinned);
                h.peak_d = max(h.peak_d,d.kv.pinned+d.kv.kept+h.writing);
                changes.staged.push_back({step,s.width,held,held+extra});
                if (j.decode < 0) j.decode = sys.now;
                d.active.push_back({&j,0,int(d.joined++)});
                it = d.ready.erase(it);
            }
            if (!d.active.empty() || h.writing || h.reading || h.owners.size() > d.ready.size()) return;
            for (const auto& entry : copying)
                if (entry.second.move.from == index || entry.second.move.to == index) return;
            if (pools.contains(index) && !sys.src[index].active.empty()) return;
            // Prefer a grant that cannot fit even in isolation. Otherwise
            // break cyclic hold-and-wait at the back of the ready queue.
            auto victim = find_if(d.ready.begin(),d.ready.end(),[&](Job* j) {
                const auto& s = sequences[j->id];
                return s.kv.held() + s.kv.extra(s.width) > d.cap;
            });
            if (victim == d.ready.end()) victim = prev(d.ready.end());
            auto& j = **victim;
            d.ready.erase(victim);
            identities[j.id].capacity = true;
            d.kv.release(sys.path(j.id), sys.in.widths, sequences[j.id].kv.held());
            --d.outstanding;
            const auto old = sys.vacant.size();
            sys.finish(j);
            collect(old);
            if (!d.blocked.empty()) reserve(index);
        }
    }
};

PdEngine::PdEngine(const string& input, const string& config, PdHost host, PdClock clock)
    : state_(make_unique<Impl>(input, config, host, std::move(clock))) {}
PdEngine::PdEngine(unique_ptr<Impl> state) : state_(std::move(state)) {}
PdEngine::~PdEngine() = default;

unique_ptr<PdEngine> PdEngine::fork(PdClock clock, PdGeneration hooks, PdProgress progress) const {
    auto branch = make_unique<Impl>(*state_,std::move(clock),std::move(hooks),std::move(progress));
    return unique_ptr<PdEngine>(new PdEngine(std::move(branch)));
}

int PdEngine::prefillers() const { return int(state_->sys.src.size()); }
int PdEngine::decoders() const { return int(state_->sys.dst.size()); }
bool PdEngine::fixed() const { return state_->sys.route == pd17::Fixed; }

void PdEngine::dynamic() {
    auto& a = *state_;
    auto& s = a.sys;
    if (s.loops || !a.templates.empty() || !a.stops.empty())
        throw logic_error("select dynamic PD once before events and cancellations");
    if (s.route != pd17::Least)
        throw invalid_argument("dynamic PD requires least routing");
    for (int i = 0; i < s.in.count(); ++i)
        if (s.get(i).ts != 0) throw invalid_argument("PD template timestamp must be zero");
    // Even local reuse must not depend on which *other* templates exist.
    // Split runs and materialize private pages only on first submission.
    if (a.policy.mode == PdCacheMode::Local) a.prepare_pages();
    a.templates = std::move(s.in.rows);
    a.observed.resize(a.templates.size());
    s.in = Input{};
    // The native CLI rank assumes a fixed population. The joint driver
    // computes ranks from actual completions, including repeated attempts.
    s.ttft.pivot = s.e2e.pivot = INT64_MAX;
}

int PdEngine::templates() const { return int(state_->templates.size()); }

void PdEngine::generation(PdGeneration hooks) {
    auto& a = *state_;
    if (a.sys.loops || a.generation) throw logic_error("select PD generation once before events");
    if (!hooks.width || !hooks.retire) throw invalid_argument("incomplete PD generation callbacks");
    a.generation = std::move(hooks);
}

void PdEngine::decoder_pool(int tenant, int model, vector<int> workers) {
    auto& a = *state_;
    if (a.sys.loops) throw logic_error("configure decoder pools before events");
    sort(workers.begin(),workers.end());
    if (tenant < 0 || model < 0 || workers.empty() || workers.front() < 0 ||
        workers.back() >= decoders() || adjacent_find(workers.begin(),workers.end()) != workers.end())
        throw invalid_argument("invalid PD decoder pool");
    if (!a.decoder_pools.emplace(pair{tenant,model},std::move(workers)).second)
        throw invalid_argument("duplicate PD decoder pool");
}

void PdEngine::redirect_on_drain() {
    if (state_->sys.loops) throw logic_error("configure redirection before events");
    state_->redirect = true;
}

void PdEngine::colocate() {
    if (state_->sys.loops || prefillers()!=decoders())
        throw logic_error("colocation requires paired P and D workers before events");
    state_->paired = true;
}

void PdEngine::borrow(int worker,int p_floor,int limit) {
    auto& a = *state_;
    if (!a.paired || a.sys.loops || a.templates.empty() || !a.p_cache.empty())
        throw logic_error("borrow requires dynamic colocated workers before begin");
    const int p=a.sys.src.at(worker).cap, d=a.sys.dst.at(worker).cap;
    if (p_floor<0 || p_floor>=p || limit<=0 || limit>p-p_floor)
        throw invalid_argument("invalid P floor or D loan limit");
    if (!a.pools.emplace(worker,PdMemory{p,d,p_floor,limit,0}).second)
        throw invalid_argument("duplicate loan policy");
    a.resize_pools();
}

PdMemory PdEngine::memory(int worker) const {
    const auto& a=*state_;
    if (!a.paired) throw logic_error("memory requires paired workers");
    if (auto it=a.pools.find(worker); it!=a.pools.end()) return it->second;
    const int p=a.sys.src.at(worker).cap;
    return {p,a.sys.dst.at(worker).cap,p,0,0};
}

pair<int, int> PdEngine::shape(int template_id) const {
    const auto& r = state_->templates.at(template_id);
    return {r.p, r.d};
}

int PdEngine::submit(int template_id) {
    auto& a = *state_;
    if (!a.open || a.templates.empty()) throw logic_error("submit outside dynamic PD timestamp");
    auto& in = a.sys.in;
    auto& original = a.templates.at(template_id);
    if (in.rows.size() == INT_MAX) throw overflow_error("PD dispatch ID overflow");
    const int id = in.count();
    // A retry has the same prompt (including its private suffix), but
    // independent arrival, cancellation, job ownership and completion.
    in.rows.push_back(original);
    if (!a.observed[template_id]) {
        a.observe_pages(id);
        // Retries start from the unscoped template, never an earlier attempt.
        original = in.rows.back();
        a.observed[template_id] = true;
    }
    a.identities.push_back({template_id});
    in.rows.back().ts = a.sys.now;
    if (a.generation) {
        const auto& r = in.rows.back();
        a.sequences.push_back({PdStepKV(id,r.p,r.d),0,vector<uint64_t>(r.p % P)});
    }
    return id;
}

void PdEngine::observe_prefill(PdPrefillObserver fn) {
    auto& a=*state_;
    if (a.sys.loops || a.observe_p || !fn || (a.live_terminals && a.p_cache.empty()))
        throw logic_error("observe P cache once before the first frame");
    a.observe_p=std::move(fn);
}

void PdEngine::live_terminals(PdLiveOptions options) {
    const auto [decode_first,prefill_cache,coalesce,reception,source_step,repeat,order,fractional]=options;
    auto& a=*state_;
    if (a.sys.loops || a.templates.empty() || a.generation || (decode_first && !a.clock))
        throw logic_error("live terminals require dynamic fixed outputs before the first frame");
    if ((a.observe_p || coalesce) && !prefill_cache)
        throw invalid_argument("resident routing and batch sharing require prefill_cache");
    a.live_terminals=true;
    a.decode_first=decode_first;
    a.reception=reception;
    a.source_step=source_step;
    if (repeat && (!a.flow || !a.network || a.paired || a.policy.mode!=PdCacheMode::Local ||
                   any_of(a.hosts.begin(),a.hosts.end(),[](const auto& h){return h->cap!=0;})))
        throw invalid_argument("repeat requires split, local D cache, explicit flow and zero host pages");
    a.repeat_inflight=repeat;
    a.order=order;
    if (fractional) {
        if (!a.flow) throw invalid_argument("fractional clock requires explicit flow links");
        a.flow->preserve_fractions();
    }
    if (source_step && !a.flow) throw invalid_argument("P step release requires explicit flow links");
    if (a.step_receiver()) {
        if (!a.flow) throw invalid_argument("D step reception requires explicit flow links");
        a.inbox.resize(decoders());
        if (reception==PdReception::Poll) a.polls.resize(decoders());
    }
    if (prefill_cache) {
        if (!a.clock || !a.pools.empty()) throw invalid_argument("P reuse requires a step clock and fixed partitions");
        a.p_cache.resize(prefillers());
        for (auto& cache:a.p_cache) cache.coalesce=coalesce;
    }
}

void PdEngine::pin_decoder(int physical,int decoder) {
    auto& a=*state_;
    if (!a.open || a.templates.empty() || physical!=a.cursor || !a.arriving())
        throw logic_error("pin decoder on the pending dynamic attempt only");
    const auto& r=a.sys.get(physical);
    if ((!a.decode_first && r.d==1) || decoder<0 || decoder>=decoders() ||
        a.sys.dst[decoder].cap<pages(r.p+r.d-1))
        throw invalid_argument("invalid live decoder placement");
    a.identities[physical].decoder=decoder;
    a.pinned_routes=true;
}

int PdEngine::submit_content(int template_id, span<const uint64_t> tokens, int model, int tenant) {
    auto& a = *state_;
    if (!a.open || !a.generation) throw logic_error("history requires dynamic PD generation");
    const int limit = a.templates.at(template_id).d;
    if (tokens.empty() || tokens.size() > size_t(524288-limit) ||
        int(tokens.size())+limit-1 > a.context_limit || model < 0 || tenant < 0)
        throw invalid_argument("invalid PD history length or identity");
    auto& in = a.sys.in;
    if (in.rows.size() == INT_MAX) throw overflow_error("PD dispatch ID overflow");
    const int id = in.count();
    auto& r = in.rows.emplace_back();
    r.ts = a.sys.now;
    r.p = int(tokens.size());
    r.d = limit;
    r.shared = r.p / P;
    a.identities.push_back({template_id});
    a.sequences.push_back({PdStepKV(id,r.p,r.d),0,{}});
    content(id,tenant,model,tokens);
    return id;
}

void PdEngine::content(int physical, int tenant, int model, span<const uint64_t> tokens) {
    auto& a = *state_;
    if (!a.open || a.templates.empty() || physical < a.cursor)
        throw logic_error("set PD content between submit and assign");
    auto& r = a.sys.in.rows.at(physical);
    if (tenant < 0 || model < 0 || tokens.size() > size_t(524288-r.d) ||
        (!tokens.empty() && int(tokens.size())+r.d-1 > a.context_limit))
        throw invalid_argument("invalid PD content identity or prompt length");
    auto& identity = a.identities[physical];
    if (a.generation && a.sequences[physical].labeled && tokens.empty())
        throw logic_error("cannot strip explicit PD history");
    if (!a.generation && !tokens.empty()) throw logic_error("explicit PD history requires generation");
    identity.tenant = tenant;
    identity.model = model;
    if (!tokens.empty()) {
        auto& s = a.sequences[physical];
        s.labeled = true;
        if (r.p != int(tokens.size())) {
            r.p = int(tokens.size());
            r.shared = r.p / P;
            s.kv = PdStepKV(physical,r.p,r.d);
        }
        r.runs.clear();
        int parent = -1;
        for (int pos=0; pos+P<=r.p; pos+=P) {
            parent = a.intern(identity,parent,-1,tokens.data()+pos);
            r.runs.push_back({parent,pos/P+1});
        }
        s.tail.assign(tokens.end()-r.p%P,tokens.end());
    } else {
        r.runs = a.templates[identity.origin].runs;
        if (tenant || model) for (auto& run : r.runs) {
            auto [it, added] = a.scoped_keys.try_emplace(tuple{tenant,model,run.key});
            if (added) it->second = a.fresh();
            run.key = it->second;
        }
    }
}

void PdEngine::require_context(int limit_tokens) const {
    const auto& s = state_->sys;
    if (s.loops) throw logic_error("check PD context before first begin");
    for (int id = 0; id < (templates() ? templates() : s.in.count()); ++id) {
        const auto [p, d] = templates() ? shape(id) : pair{s.get(id).p, s.get(id).d};
        if (p + d - 1 > limit_tokens)
            throw out_of_range("PD context exceeds " + to_string(limit_tokens) +
                               " tokens at ID " + to_string(id));
    }
    state_->context_limit = min(state_->context_limit, limit_tokens);
}

void PdEngine::cache_policy(PdCachePolicy policy) {
    if (state_->repeat_inflight && policy.mode!=PdCacheMode::Local)
        throw invalid_argument("repeat requires local D cache");
    if (state_->sys.loops || state_->policy.mode != PdCacheMode::Local)
        throw logic_error("configure PD cache once before first begin");
    if (policy.budget_pages < 0 || policy.report_delay_ns < 0 || policy.ttl_ns < 0)
        throw invalid_argument("negative PD cache budget, report delay or TTL");
    if (policy.probe_ns<0 || ((policy.watch_load || policy.probe_ns) && policy.mode!=PdCacheMode::Prefetch))
        throw invalid_argument("early lookup requires prefetch and nonnegative delay");
    if (policy.watch_load) state_->observed_load.resize(decoders());
    if (policy.mode != PdCacheMode::Local && !templates()) state_->prepare_pages();
    state_->policy = policy;
}

void PdEngine::topology(PdTopology paths) {
    auto& a = *state_;
    if (a.sys.loops || a.network) throw logic_error("configure PD topology once before first begin");
    const auto n = paths.links.size();
    a.network.emplace(std::move(paths), prefillers(), decoders());
    a.wires.resize(n);
    // Host20 still determines ownership and command order. Its single
    // staging queue has no clock; only the path scheduler prices service.
    for (auto& h : a.hosts) h->shared = true;
    a.sys.link.setup = a.sys.link.delta = 0;
}

void PdEngine::share_links(PdSharing mode,PdPagePolicy pages) {
    auto& a = *state_;
    if (a.sys.loops || !a.network || a.flow)
        throw logic_error("share links once after topology and before begin");
    if (mode!=PdSharing::Weighted && pages!=PdPagePolicy::Whole)
        throw invalid_argument("PD page queues require weighted sharing with other senders");
    a.page_policy=pages;
    a.flow.emplace(a.network->prices(),a.hosts.front()->page_bytes,mode);
}

void PdEngine::reroute(i64 serial,span<const int> remaining_path) {
    auto& a=*state_;
    if (!a.open || !a.flow) throw logic_error("reroute requires an open shared-link frame");
    a.flow->reroute(serial,remaining_path);
    if (auto it=a.flying.find(serial); it!=a.flying.end()) it->second.lane=remaining_path.back();
}

void PdEngine::progress(PdProgress hook) {
    auto& a = *state_;
    if (a.sys.loops || !a.flow || !a.clock || !hook || a.progress)
        throw logic_error("device progress requires a clock and shared links before begin");
    a.progress = std::move(hook);
}

i64 PdEngine::send_wire(span<const int> path, i64 bytes, int weight) {
    auto& a = *state_;
    if (!a.pricing) throw logic_error("send wire only from asynchronous device callbacks");
    const auto ticket = a.serial++;
    a.flow->send(ticket,path,bytes,weight);
    a.packets.emplace(ticket,*a.pricing);
    ++a.batches.at(*a.pricing).pending;
    return ticket;
}

PdWireSlot PdEngine::reserve_wire(span<const int> path, i64 ready_ns, i64 bytes) {
    auto& a = *state_;
    if (!a.network || a.flow || a.wire_end < 0 || ready_ns < a.sys.now)
        throw logic_error("wire reservation requires current PD batch and explicit topology");
    const auto serial = a.serial++;
    const auto b = a.network->transfer(path,bytes,a.hosts.front()->page_bytes,
                                       ready_ns,serial,a.changes.hops);
    a.wire_clock = true;
    a.wire_end = max(a.wire_end,b.end);
    return {b.start,b.end,serial};
}

void PdEngine::window(PdStage stage, int worker, PdWindow interval) {
    auto& a = *state_;
    if (a.sys.loops) throw logic_error("configure PD windows before first begin");
    if (interval.ready_ns < 0 || interval.drain_ns < -1 ||
        (interval.drain_ns >= 0 && interval.drain_ns < interval.ready_ns))
        throw invalid_argument("invalid PD worker window");
    auto& windows = stage == PdStage::Prefill ? a.p_windows : a.d_windows;
    if (windows.empty()) windows.resize(stage == PdStage::Prefill ? prefillers() : decoders());
    windows.at(worker) = interval;
    a.transitions.clear();
    for (const auto* pool : {&a.p_windows, &a.d_windows})
        for (auto w : *pool) {
            if (w.ready_ns > 0) a.transitions.push_back(w.ready_ns);
            if (w.drain_ns > 0) a.transitions.push_back(w.drain_ns);
        }
    sort(a.transitions.begin(), a.transitions.end());
}

PdWorkerState PdEngine::worker_state(PdStage stage, int worker) const {
    if (worker < 0 || worker >= (stage == PdStage::Prefill ? prefillers() : decoders()))
        throw out_of_range("invalid PD worker");
    return state_->status(stage, worker);
}

void PdEngine::cancel_migration(i64 serial) {
    auto& m = state_->copying.at(serial).move;
    if (m.state != PdMoveState::Queued) throw logic_error("migration already cancelled");
    m.state = PdMoveState::Cancelled;
}

void PdEngine::cancel_at(int id, i64 at_ns) {
    auto& a = *state_;
    if (id < 0 || id >= a.sys.in.count() || at_ns <= a.sys.get(id).ts ||
        (a.sys.loops && at_ns <= a.sys.now) || (id < a.cursor && !a.owns(id)))
        throw invalid_argument("PD cancellation requires a live or pending ID and a future time");
    if (!a.stops.emplace(id, Impl::Stop{at_ns, at_ns}).second)
        throw invalid_argument("duplicate PD cancellation");
    a.deadlines.emplace(at_ns, id);
    // An online stop can interrupt either the current prediction or a
    // successor that would otherwise reuse a farther calendar bound.
    if (a.frontier.worker >= 0) {
        a.frontier.bound = min(a.frontier.bound,at_ns);
        if (a.frontier.time >= at_ns) {
            a.frontier.time = a.frontier.worker = -1;
            ++a.frontier.invalidated;
        }
    }
    if (a.merged && at_ns <= a.merged->end_ns) a.merged.reset();
    if (a.span && a.span->rounds > 1 &&
        at_ns <= a.span->start_ns + a.span->elapsed(a.span->rounds))
        a.span->shorten(a.sys,at_ns);
}

void PdEngine::fix_routes(vector<pair<int, int>> mapping) {
    auto& s = state_->sys;
    if (s.loops || fixed() || templates()) throw logic_error("fix static PD routes once before first begin");
    if (mapping.size() != size_t(s.in.count())) throw invalid_argument("incomplete PD route table");
    for (int id = 0; id < s.in.count(); ++id) {
        const auto [p, d] = mapping[id];
        const auto a = s.get(id);
        if (p < 0 || p >= prefillers() || s.src[p].cap < pages(a.p) ||
            (a.d == 1 ? d != -1 :
             d < 0 || d >= decoders() || s.dst[d].cap < pages(a.p + a.d - 1)))
            throw invalid_argument("invalid fixed PD placement for ID " + to_string(id));
    }
    s.mapping = std::move(mapping);
    s.route = pd17::Fixed;
}

int PdEngine::outstanding(int p) const { return state_->sys.src.at(p).outstanding; }
int PdEngine::leased_p(int p) const { return state_->sys.src.at(p).used; }
int PdEngine::used_p(int p) const {
    return state_->p_cache.empty()?leased_p(p):state_->p_cache.at(p).kv.pinned;
}

PdResources PdEngine::resources(int d) const {
    auto& decoder = state_->sys.dst.at(d);
    auto& h = *state_->hosts[d];
    return {decoder.kv.pinned, decoder.kv.kept, h.writing, h.used, h.reading, decoder.round};
}

void PdEngine::audit_owners() const {
    const auto& a = *state_;
    const auto& s = a.sys;
    const auto& width = s.in.widths;
    const auto require = Host20::require;
    struct Claims {
#if SF_CLAIMS24
        sf24::RefCounts24 refs;
        unordered_map<int, int> pending, commands;
#else
        unordered_map<int, int> refs, pending, commands;
#endif
        i64 pinned = 0, writing = 0, reading = 0;
    };
    vector<Claims> claims(decoders());
#if SF_CLAIMS24
    static_assert(SF_CLAIMS24 == 1 || SF_CLAIMS24 == 2);
    for (int i = 0; i < decoders(); ++i)
        claims[i].refs.prepare(sf24::RefCounts24::Mode(SF_CLAIMS24),
                               width.size(), s.dst[i].kv.active.size());
#endif
    unordered_set<i64> migrations;
    vector<i64> pages_held(prefillers()), outstanding(prefillers());
    auto hold = [&](int p, int pages, int id) {
        if (!a.p_cache.empty()) require(a.p_cache[p].leases.at(id).pages==pages,"P source claim");
        pages_held[p] += pages;
        ++outstanding[p];
    };
    for (int i = 0; i < prefillers(); ++i) {
        outstanding[i] = s.src[i].wait.size();
        for (auto* j : s.src[i].active) hold(i, j->prompt(), j->id);
    }
    auto inspect = [&](const Host20::Command& cmd, PdState::Destination destination) {
        const auto [d,migration] = destination;
        if (migration) {
            const auto& m = a.copying.at(cmd.serial).move;
            require(migrations.insert(cmd.serial).second && m.id == cmd.id &&
                    m.to == d && m.key == cmd.key && m.pages == cmd.pages, "migration owner");
            return;
        }
        auto& c = claims[d];
        const auto& h = *a.hosts[d];
        if (cmd.kind == Host20::Write) {
            require(h.host.at(cmd.key).state == Host20::Writing, "spill writer");
            c.writing += cmd.pages;
            return;
        }
        const auto& owner = h.owners.at(cmd.id);
        ++c.commands[cmd.id];
        if (cmd.kind == Host20::PD) {
            if (a.repeat_inflight)
                require(owner.remaining==1 && cmd.pages==owner.job->prompt()-owner.job->hit,
                        "replica command extent");
            hold(owner.job->p, cmd.pages, cmd.id);
        }
        else {
            for (int key : owner.keys)
                require(h.host.at(key).state == Host20::Reading, "restore reader");
            require(cmd.pages == owner.restored, "restore size");
            c.reading += cmd.pages;
        }
    };
    for (const auto& wire : a.wires) {
        require(wire.queue.size() == wire.destination.size(), "physical command destinations");
        for (size_t i=0; i<wire.queue.size(); ++i) inspect(wire.queue[i],wire.destination[i]);
    }
    for (const auto& [id,release]:a.source_acks) {
        require(s.src[release.p].end>s.now,"deferred source acknowledgement");
        hold(release.p,release.pages,id);
    }
    for (int i=0;i<int(a.inbox.size());++i)
        for (const auto& cmd:a.inbox[i]) {
            require(cmd.end<=s.now && s.dst[i].end>s.now,"D acknowledgement boundary");
            inspect(cmd,{i,false});
        }
    if (a.flow) {
        require(a.flow->size()==a.flying.size()+a.packets.size(),"wire flow conservation");
        map<PdState::Worker,int> pending;
        for (const auto& [serial,worker] : a.packets) {
            require(a.flow->contains(serial) && a.batches.contains(worker),"device packet owner");
            ++pending[worker];
        }
        for (const auto& [worker,batch] : a.batches)
            require(pending[worker]==batch.pending,"pending device packets");
        for (const auto& [serial,f] : a.flying) {
            require(a.flow->contains(serial),"missing DMA service");
            inspect(f.cmd,f.dest);
        }
    }
    for (auto& [i,m] : a.pools) {
        const auto& d=s.dst[i];
        const auto total=d.kv.pinned+d.kv.kept+a.hosts[i]->writing;
        require(m.borrowed==max(0,total-m.d_pages) && m.borrowed<=m.limit &&
                m.p_pages-m.borrowed>=max(m.p_floor,s.src[i].used) &&
                d.cap==m.d_pages+min(m.limit,m.p_pages-s.src[i].used),"paired memory conservation");
    }
    require(migrations.size() == a.copying.size(), "missing migration command");
    for (auto& [owner,keys] : a.deferred_pages) {
        const auto [d,id] = owner;
        const auto& h = *a.hosts[d];
        require(!keys.empty() && h.owners.at(id).remaining == 0 &&
                int(s.path(id).size()+keys.size())*P <= a.sequences[id].kv.past(),
                "unowned deferred generation");
        const auto slot = h.host.find(keys.front());
        require(h.pending.count(keys.front()) ||
                (slot != h.host.end() && slot->second.state != Host20::Idle),
                "deferred publication missed DMA completion");
    }
    for (const auto& item : a.copying) {
        const auto& [m, path] = item.second;
        for (auto r : path) {
            ++claims[m.from].refs[r.key];
            if (r.key != m.key) ++claims[m.to].refs[r.key];
        }
        claims[m.to].pinned += m.pages;
        require(claims[m.to].pending.emplace(m.key, -1).second, "two migrations for one key");
    }
    for (int i = 0; i < decoders(); ++i) {
        const auto& d = s.dst[i];
        const auto& h = *a.hosts[i];
        auto& c = claims[i];
        require(!a.paired || s.src[i].end < 0 || d.end < 0, "overlapping colocated compute");
        for (auto* j : d.blocked) hold(j->p, j->prompt(), j->id);
        require(d.blocked.size() + h.owners.size() == size_t(d.outstanding), "D outstanding");
        require(a.reception!=PdReception::Slots || h.owners.size()<=size_t(d.width),"D receive slots");
        for (auto& [id, owner] : h.owners) {
            const auto& j = *owner.job;
            require(j.d == i && j.id == id && c.commands[id] == owner.remaining, "D command owner");
            int visible = 0;
            for (auto [key, end] : s.path(id)) {
                if (owner.remaining && end > j.hit) {
                    if (!a.repeat_inflight)
                        require(c.pending.emplace(key, id).second, "two registrations for one key");
                } else { ++c.refs[key]; visible = end; }
            }
            c.pinned += (a.generation ? a.sequences[id].kv.held() : j.full()) - visible;
        }
        require(c.pending == h.pending, "unpublished D keys");
        if (a.repeat_inflight) {
            require(h.tree.size()==d.kv.active.size(),"replica directory size");
            // Room can evict leaves and publication can add children.
            // Rebuild the counts independently at these two boundaries.
            if (!a.changes.reserved.empty() || !a.changes.published.empty()) {
                unordered_map<int,int> children;
                for (const auto& [key,node]:h.tree) if (node.parent>=0) {
                    require(h.tree.contains(node.parent),"missing replica ancestor");
                    ++children[node.parent];
                }
                for (const auto& [key,node]:h.tree) {
                    auto it=children.find(key);
                    require(node.children==(it==children.end()?0:it->second),"replica child count");
                }
            }
        }
        i64 idle = 0;
        for (auto& [key, block] : d.kv.active) {
            require(block.refs == c.refs[key] && h.tree.count(key), "D prefix references");
            (block.refs ? c.pinned : idle) += width[key];
        }
        require(c.refs.size() == d.kv.active.size() && c.pinned == d.kv.pinned &&
                idle == d.kv.kept && c.pinned + idle + c.writing <= d.cap, "D physical ownership");
        i64 stored = 0, reading = 0, writing = 0;
        for (auto& [key, slot] : h.host) {
            require(!d.kv.active.count(key), "duplicate local residency");
            stored += width[key];
            if (slot.state == Host20::Reading) reading += width[key];
            if (slot.state == Host20::Writing) writing += width[key];
        }
        require(stored == h.used && stored <= h.cap && writing == h.writing && writing == c.writing &&
                reading == h.reading && reading == c.reading, "host physical ownership");
    }
    for (int i = 0; i < prefillers(); ++i) {
        if (!a.p_cache.empty()) a.p_cache[i].audit(s.src[i]);
        require(pages_held[i] == s.src[i].used && used_p(i) <= s.src[i].cap &&
                outstanding[i] == s.src[i].outstanding, "P physical ownership");
    }
}

bool PdEngine::drained() const {
    auto& s = state_->sys;
    for (const auto& q:state_->inbox) if (!q.empty()) return false;
    if (!state_->source_acks.empty()) return false;
    for (const auto& cache:state_->p_cache)
        if (!cache.leases.empty() || cache.kv.pinned) return false;
    for (const auto& [i,m] : state_->pools) if (m.borrowed) return false;
    if ((state_->flow && !state_->flow->empty()) || !state_->flying.empty() ||
        !state_->packets.empty() || !state_->batches.empty() || !state_->queued_at.empty()) return false;
    if (state_->open || s.done + state_->cancelled != s.in.count() || s.vacant.size() != s.slots.size() ||
        !state_->stops.empty() || !state_->deadlines.empty() ||
        !state_->copying.empty() || !state_->attempted.empty() || !state_->deferred_pages.empty()) return false;
    for (auto& wire : state_->wires)
        if (!wire.queue.empty() || !wire.destination.empty()) return false;
    for (auto& h : state_->hosts)
        if (h->reading || h->writing || !h->pending.empty() || !h->owners.empty()) return false;
    for (auto& p : s.src)
        if (p.outstanding || p.used || !p.wait.empty() || !p.active.empty() || p.end >= 0) return false;
    for (auto& d : s.dst)
        if (d.outstanding || d.kv.pinned || !d.blocked.empty() || !d.ready.empty() ||
            !d.active.empty() || d.end >= 0) return false;
    return true;
}

void PdEngine::enable_write_retry() {
    auto& a=*state_;
    a.retry.enabled = !a.flow && !a.progress && a.pools.empty() && a.templates.empty() && !a.network && !a.generation && !a.paired &&
                      a.transitions.empty() && a.deadlines.empty() && a.hosts.front()->shared;
}
const WriteRetry& PdEngine::write_retry() const { return state_->retry; }
void PdEngine::enable_merge() { state_->enable_merge = true; }
void PdEngine::enable_feedback() {
    if (state_->sys.loops) throw logic_error("configure PD feedback before events");
    state_->feedback = true;
}
const ProgressFrontier& PdEngine::frontier() const { return state_->frontier; }
const PdMerge* PdEngine::merged() const { return state_->merged ? &*state_->merged : nullptr; }

i64 PdEngine::next_ns() const {
    auto& a = *state_;
    auto& s = a.sys;
    if (a.open) throw logic_error("PD timestamp still open");
    if (a.frontier.time >= 0) return a.frontier.time;
    if (a.merged) return a.merged->end_ns;
    i64 t = a.cursor < s.in.count() ? s.get(a.cursor).ts : -1;
    auto offer = [&](i64 end) { if (end >= 0 && (t < 0 || end < t)) t = end; };
    if (a.flow) offer(a.flow->next_ns());
    offer(a.next_probe);
    for (auto& p : s.src) offer(p.end);
    for (auto& d : s.dst) offer(d.end);
    for (auto& wire : a.wires) if (!wire.queue.empty()) offer(wire.queue.front().end);
    if ((!a.transitions.empty() || !a.deadlines.empty()) &&
        (s.done + a.cancelled < s.in.count() || t >= 0)) offer(a.next_transition());
    // Live dispatch owns the merged calendar and the final stall report.
    if (t < 0 && !a.live_terminals && !drained()) throw logic_error("PD stalled before drain");
    return t;
}

const PdChanges& PdEngine::begin(i64 now) {
    auto& a = *state_;
    auto& s = a.sys;
    if (a.templates.empty() && (a.generation || a.paired || a.redirect || !a.decoder_pools.empty()))
        throw logic_error("PD generation and decoder pools require dynamic templates");
    if (!a.generation && a.feedback) throw logic_error("local retirement requires PD generation");
    const auto next = next_ns();
    if (now < 0 || (s.loops && now <= s.now) ||
        (a.templates.empty() ? now != next : next >= 0 && now > next))
        throw logic_error("expected next PD timestamp");
    if (a.span && a.span->rounds > 1 && now < a.span->start_ns + a.span->elapsed(a.span->rounds))
        throw logic_error("shorten folded PD span before an earlier external event");
    if (a.merged) {
        a.merged->apply(s, now);
        a.merged.reset();
    }
    if (a.retry.enabled) a.retry.before(a,now);
    a.span.reset();
    a.open = true;
    s.now = now;
    ++s.loops;
    auto& c = a.changes;
    c.time_ns = now;
    c.finished.clear();
    c.retired.clear();
    c.delivered.clear();
    c.slices.clear();
    c.unlocked.clear();
    c.reserved.clear();
    c.issued.clear();
    c.published.clear();
    c.moves.clear();
    c.migration_hits.clear();
    c.waits.clear();
    c.restores.clear();
    c.hops.clear();
    c.cancelled.clear();
    c.staged.clear();
    c.steps.clear();
    c.committed.clear();
    c.redirected.clear();
    c.loans.clear();
    c.admitted.clear();
    c.selected.clear();
    c.prefill.clear();
    c.batch_shares.clear();
    c.acknowledged.clear();
    c.held_sources.clear();
    c.reconciled.clear();
    a.new_edges.clear();
    if (a.flow) {
        auto done=a.settle();
        // A D retirement may change the placement predicted by a running
        // prefill. Process that load observation even before the next grant.
        if (a.policy.watch_load && a.policy.budget_pages && done.first>=0) done.global=true;
        if (a.feedback && a.generation && a.progress && a.pools.empty() &&
            a.frontier.after(a,done)) return c;
    }
    else if (a.feedback && a.frontier.retire(a)) return c;

    for (size_t i=0;i<a.polls.size();++i) a.polls[i]={s.dst[i].end<0};
    if (!a.source_acks.empty()) a.flush_sources();
    // Deferred stops already observed inside an indivisible batch take
    // effect before that batch can announce a successful last token. A new
    // cancellation tied with retirement wins only for generation.
    for (auto it = a.deadlines.begin(); it != a.deadlines.end() && it->first == now;) {
        const int id = it->second;
        if (!a.generation && a.stops.at(id).requested == now) { ++it; continue; }
        it = a.deadlines.erase(it);
        a.stop_request(id);
    }
    auto old = s.vacant.size();
    for (auto& d : s.dst) if (d.end == now) {
        // Deferred stops already left the batch. Only surviving members
        // receive the output of this actual (possibly wire-delayed) step.
        if (a.decode_first) for (auto& m:d.active)
            if (m.due-d.round==m.j->a.d) m.j->first=now;
        if (a.generation) a.retire_steps(d);
        else s.retire(d);
        if (a.step_receiver() && !d.blocked.empty()) d.retry=true;
    }
    a.collect(old);
    while (!a.deadlines.empty() && a.deadlines.begin()->first == now) {
        const int id = a.deadlines.begin()->second;
        a.deadlines.erase(a.deadlines.begin());
        a.stop_request(id);
    }
    a.advance();
    if (!c.retired.empty() && !a.deferred_pages.empty()) a.resolve_pages();
    // An idle decoder can poll the old queue on receipt, then poll again
    // when this frame's prefills enqueue. A busy decoder instead drains its
    // inbox at its step boundary. Coalesce all receipts of one decoder.
    if (!a.polls.empty()) for (const auto& ack:c.acknowledged) {
        const int i=ack.d;
        auto& poll=a.polls[i];
        if (!poll.idle || exchange(poll.received,true) || s.dst[i].blocked.empty()) continue;
        if (a.d_windows.empty() || now>=a.d_windows[i].ready_ns) a.reserve(i);
    }
    old = s.vacant.size();
    a.resize_pools();
    a.retire_prefills();
    a.collect(old);
    a.resize_pools();
    if (a.redirect) a.redirect_waiters();
    a.reclaim();
    for (int i = 0; i < decoders(); ++i)
        if (s.dst[i].retry && (a.d_windows.empty() || now >= a.d_windows[i].ready_ns)) a.reserve(i);
    a.resize_pools();
    if (a.generation) {
        for (int i = 0; i < decoders(); ++i) a.prepare_steps(i);
        a.reclaim();
    }
    if (a.policy.watch_load || a.next_probe==now || !a.candidates.empty()) a.prefetch();
    a.resize_pools();
    a.settle_loans();
    // Lane traversal can encounter a PD before an older spill.
    sort(c.issued.begin(), c.issued.end(),
         [](auto& x, auto& y) { return x.serial < y.serial; });
    return c;
}

const PdChanges& PdEngine::current() const {
    if (!state_->sys.loops) throw logic_error("no PD frame before first begin");
    return state_->changes;
}

optional<PdArrival> PdEngine::pending(bool suggest) const {
    auto& a = *state_;
    auto& s = a.sys;
    if (!a.open) throw logic_error("PD arrival outside timestamp");
    if (!a.arriving()) return nullopt;
    const int prompt = s.get(a.cursor).p;
    const int proposed = suggest || s.route != pd17::Least ? a.choose_p(prompt) : -1;
    return PdArrival{a.cursor, prompt, proposed, s.now};
}

void PdEngine::assign(int id, int p) {
    auto& a = *state_;
    auto& s = a.sys;
    if (!a.open || !a.arriving() || id != a.cursor) throw logic_error("out of order PD dispatch");
    if (s.route == pd17::Fixed && p != s.mapping[id].first)
        throw invalid_argument("cannot override fixed PD placement");
    auto& source = s.src.at(p);
    if (!a.p_windows.empty() && a.closing(a.p_windows[p]))
        throw invalid_argument("PD source is draining");
    if (source.cap < pages(s.get(id).p)) throw invalid_argument("PD source too small");
    if (a.templates.empty() && a.policy.mode != PdCacheMode::Local) a.observe_pages(id);
    // Same admission as System::arrival, with the caller's actual placement.
    ++source.assigned;
    ++source.outstanding;
    source.wait.push_back(id);
    source.backlog = max(source.backlog, i64(source.wait.size()));
    ++a.cursor;
}

void PdEngine::schedule() { schedule(INT64_MAX, 0); }

#if SF_QUIET24
bool PdEngine::quiet_decode24(std::int64_t external, Quiet24& run) {
    if (state_->policy.mode != PdCacheMode::Local) return false;
    return quiet24(*state_, external, run);
}
#endif

const optional<PdSpan>& PdEngine::schedule(i64 external_ns, int quiet) {
    auto& a = *state_;
    auto& s = a.sys;
    if (!a.open || a.arriving()) throw logic_error("unfinished PD arrival phase");
    for (int i = 0; i < prefillers(); ++i) {
        if (a.paired && (s.dst[i].end >= 0 || !s.dst[i].active.empty() ||
                         (!a.generation && !s.dst[i].ready.empty()))) continue;
        if (s.src[i].end < 0 && (a.p_windows.empty() || s.now >= a.p_windows[i].ready_ns)) a.start_source(i);
    }
    for (int i = 0; i < decoders(); ++i)
        if (s.dst[i].end < 0 && (!a.paired || s.src[i].end < 0)) a.dispatch(i);
    a.resize_pools();
    a.schedule_probe();
    const bool local=a.feedback && a.generation && a.pools.empty();
    if (local && !a.flow && a.next_probe<0 && !(a.policy.watch_load && a.policy.budget_pages))
        a.frontier.schedule(a,external_ns);
    const bool observe=local && a.flow && a.progress;
    if (observe) {
        if (a.next_probe>=0) external_ns=min(external_ns,a.next_probe);
        a.frontier.limit(a,external_ns);
    }
    if (a.next_probe<0 && !a.flow && !a.generation && !a.paired && !a.wire_clock && quiet > 1 && external_ns > s.now) {
        const auto transition = a.next_transition();
        if (transition >= 0) external_ns = min(external_ns, transition);
        if (a.enable_merge) a.merged = merge_pd(a, external_ns, quiet);
        if (!a.merged) a.span = fold_pd(a, external_ns, quiet, &a.fold_stats);
    }
    for (int i = 0; i < decoders(); ++i) {
        Impl::Endpoint local{s, &s.dst[i]};
        a.hosts[i]->audit(local);
        if (observe) a.frontier.observe(s.dst[i]);
    }
    a.open = false;
    return a.span;
}

const PdFoldStats& PdEngine::fold_stats() const { return state_->fold_stats; }

void PdEngine::shorten(i64 earlier_ns) {
    auto& a = *state_;
    if (a.merged && earlier_ns >= a.sys.now) {
        // A proposal has not yet changed any native clocks. Dropping it
        // restores one-round scheduling for a newly announced event.
        if (earlier_ns <= a.merged->end_ns) a.merged.reset();
        return;
    }
    if (!a.span || earlier_ns < a.sys.now) throw logic_error("no current PD span to shorten");
    a.span->shorten(a.sys, earlier_ns);
}
} // namespace sf21
