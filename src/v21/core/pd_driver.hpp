#pragma once
#include "billing.hpp"
#include "pd_flow.hpp"
#include "pd_replay.hpp"
#include "../fast/diagnostics.hpp"
#include "../fast/selection_output.hpp"
#include <iostream>

namespace sf21 {
inline std::deque<std::pair<Time, int>> windows(const Options& opt, PdEngine& pd) {
    std::deque<std::pair<Time, int>> closing;
    if (opt.windows.empty()) return closing;
    std::ifstream f(opt.windows);
    std::map<std::pair<PdStage, int>, PdWindow> plan;
    while (!(f >> std::ws).eof()) {
        char type;
        int worker;
        PdWindow window;
        if (!(f >> type >> worker >> window.ready_ns >> window.drain_ns) || (type != 'P' && type != 'D'))
            throw std::invalid_argument("expected P|D worker ready_ns drain_ns");
        const auto stage = type == 'P' ? PdStage::Prefill : PdStage::Decode;
        if (!plan.emplace(std::pair{stage, worker}, window).second)
            throw std::invalid_argument("duplicate PD worker window");
        if (type == 'P' && window.drain_ns >= 0) closing.emplace_back(window.drain_ns, worker);
        pd.window(stage, worker, window);
    }
    if (plan.empty()) throw std::invalid_argument("no PD windows");
    if (!closing.empty() && opt.route.policy.starts_with("so:"))
        throw std::invalid_argument("closing P requires builtin or so21:");
    std::sort(closing.begin(), closing.end());
    return closing;
}

inline const char* status_name(PdWorkerState s) {
    switch (s) {
    case PdWorkerState::Starting: return "starting";
    case PdWorkerState::Serving: return "serving";
    case PdWorkerState::Draining: return "draining";
    case PdWorkerState::Offline: return "offline";
    }
    throw std::logic_error("unknown PD worker state");
}

inline PdTopology topology(const std::string& file) {
    std::ifstream f(file);
    int n;
    PdTopology net;
    if (!(f >> n) || n < 1) throw std::invalid_argument("missing PD link count");
    for (int i = 0; i < n; ++i) {
        PdLink link;
        if (!(f >> link.setup_ns >> link.ns_per_page)) throw std::invalid_argument("missing link price");
        net.links.push_back(link);
    }
    auto node = [&]() {
        char type;
        int worker;
        if (!(f >> type >> worker) || (type != 'P' && type != 'D' && type != 'H'))
            throw std::invalid_argument("expected P, D or H and worker ID");
        return PdNode{type == 'P' ? PdPool::Prefill : type == 'D' ? PdPool::Decode : PdPool::Host, worker};
    };
    while (!(f >> std::ws).eof()) {
        PdPath path{node(), node(), {}};
        int hops;
        if (!(f >> hops) || hops <= 0) throw std::invalid_argument("invalid PD hop count");
        for (int i = 0; i < hops; ++i) {
            int link;
            if (!(f >> link)) throw std::invalid_argument("missing PD hop");
            path.links.push_back(link);
        }
        net.paths.push_back(std::move(path));
    }
    return net;
}

// Read only routing and capacity metadata. PdEngine owns config validation,
// the input trace, and the native V20 rank and transfer schedulers.
inline std::vector<int> pd_domain(const std::string& config, const PdEngine& pd) {
    std::ifstream f(config);
    int np, nd, setup, delta, atomic, reuse;
    std::string route;
    if (!(f >> np >> nd >> setup >> delta >> atomic >> reuse >> route)
        || (route != "least" && route != "fixed"))
        throw std::invalid_argument("online PD requires least or fixed");
    std::vector<int> capacities;
    for (int p = 0; p < pd.prefillers(); ++p) {
        int cap, width, launch, token, budget, chunk;
        if (!(f >> cap >> width >> launch >> token >> budget >> chunk))
            throw std::invalid_argument("missing PD source configuration");
        capacities.push_back(cap);
    }
    for (int d = 0; d < pd.decoders(); ++d) {
        int cap, width, launch, token;
        if (!(f >> cap >> width >> launch >> token)) throw std::invalid_argument("missing decoder configuration");
        capacities.push_back(cap);
    }
    return capacities;
}

inline std::vector<ReplicaBudget> layout(const std::string& path, const std::vector<int>& caps,
                                         int ranks, int bytes) {
    std::vector<ReplicaBudget> replicas;
    if (path.empty()) return replicas;
    std::ifstream file(path);
    for (int cap : caps) {
        int n;
        if (!(file >> n) || n < 1 || (ranks && n != ranks))
            throw std::invalid_argument("invalid replica or clock rank count");
        std::vector<RankMemory> memory;
        for (int i = 0; i < n; ++i) {
            RankMemory m;
            if (!(file >> m.total >> m.weights >> m.workspace >> m.reserve >> m.bytes_per_page >> m.reserved_pages))
                throw std::invalid_argument("invalid rank budget");
            memory.push_back(m);
        }
        const auto& b = replicas.emplace_back(memory);
        if (cap > b.pages || b.logical_page_bytes != bytes)
            throw std::invalid_argument("PD page capacity or wire page size incompatible with ranks");
    }
    if (!(file >> std::ws).eof()) throw std::invalid_argument("extra rank layout rows");
    return replicas;
}

struct PdLog {
    std::ofstream decisions, requests, commands, events, reserves, resources, moves, spans;
    std::ofstream hits, restores, waits, members, hops, cancelled, pool;
    CsvRows resource_rows{resources}, span_rows{spans}, member_rows{members};
    CsvRows command_rows{commands}, wait_rows{waits}, event_rows{events};
    std::uint64_t next_span = 0;
    SelectionOutput* selection;
    explicit PdLog(const std::filesystem::path& dir, bool append, bool masked, SelectionOutput* summary)
        : decisions(output(dir / "decisions.csv", append)), requests(output(dir / "requests.csv", append)),
          commands(output(dir / "commands.csv", append)), events(output(dir / "events.csv", append)),
          reserves(output(dir / "reservations.csv", append)), resources(summary ? std::ofstream{} : output(dir / "resources.csv", append)),
          moves(output(dir / "moves.csv", append)), spans(output(dir / "spans.csv", append)),
          hits(output(dir / "migration_hits.csv", append)), restores(output(dir / "restores.csv", append)),
          waits(output(dir / "waits.csv", append)), members(output(dir / "span_members.csv", append)),
          hops(output(dir / "hops.csv", append)), cancelled(output(dir / "cancelled.csv", append)), selection(summary) {
        if (masked) {
            pool = output(dir / "pool.csv", append);
            if (!append) pool << "dispatch_id,tenant,model,worker,unfinished\n";
        }
        if (append) return;
        decision_header(decisions);
        requests << "id,p,d,output,arrival_ns,admit_ns,first_ns,reserve_ns,start_ns,ready_ns,decode_ns,finish_ns\n";
        commands << "serial,kind,id,d,lane,key,pages,bytes,queued_ns,start_ns,end_ns\n";
        events << "time_ns,event,id,p,serial\n";
        reserves << "time_ns,id,p,d,prompt_pages,full_pages,hit_pages,active_hit_pages,restored_pages,pd_pages\n";
        if (!selection) resources << "time_ns,kind,worker,used_p,outstanding,pinned,idle,write_locked,host_used,host_read_locked,rounds,state\n";
        moves << "time_ns,serial,id,from_d,to_d,key,pages,prefetch,state\n";
        spans << "span,start_ns,end_ns,rounds,first_cost,width,member_count\n";
        members << "span,d,id,past,outputs,round_before\n";
        hits << "time_ns,serial,id,d,key,pages\n";
        restores << "time_ns,serial,id,d,key,pages\n";
        waits << "time_ns,id,d,reason\n";
        hops << "serial,ordinal,link,ready_ns,start_ns,end_ns,part\n";
        cancelled << "id,p,d,outputs,requested_ns,released_ns,first_ns\n";
    }
    void links(const PdChanges& c, std::size_t from) {
        for (std::size_t i = from; i < c.hops.size(); ++i) {
            const auto& h = c.hops[i];
            hops << h.serial << ',' << h.ordinal << ',' << h.link << ',' << h.ready_ns << ','
                 << h.start_ns << ',' << h.end_ns << ',' << h.part << '\n';
        }
    }
    void changes(const PdChanges& c, bool sharing) {
        const auto now = c.time_ns;
        for (auto r : c.cancelled)
            cancelled << r.id << ',' << r.p << ',' << r.d << ',' << r.outputs << ',' << r.requested_ns
                      << ',' << r.released_ns << ',' << r.first_ns << '\n';
        links(c, 0);
        auto keys = [&](std::ostream& out, const auto& entries) {
            for (auto k : entries)
                out << now << ',' << k.serial << ',' << k.id << ',' << k.d << ',' << k.key << ',' << k.pages << '\n';
        };
        keys(hits, c.migration_hits);
        keys(restores, c.restores);
        for (auto w : c.waits) {
            const char* reason = w.reason == PdWaitReason::PendingKey ? "pending_key" :
                                 w.reason == PdWaitReason::Loan ? "loan" :
                                 w.reason == PdWaitReason::Pinned ? "pinned" :
                                 w.reason == PdWaitReason::HostLocked ? "host_locked" :
                                 w.reason == PdWaitReason::Writing ? "writing" : "migration";
            wait_rows.row(now, ',', w.id, ',', w.d, ',', reason);
        }
        for (auto r : c.finished)
            requests << r.id << ',' << r.p << ',' << r.d << ',' << r.output << ',' << r.arrival_ns
                     << ',' << r.admit_ns << ',' << r.first_ns << ',' << r.reserve_ns << ','
                     << r.start_ns << ',' << r.ready_ns << ',' << r.decode_ns << ',' << r.finish_ns << '\n';
        // FIFO has final times at issue. Shared traffic only has them at retirement.
        for (auto r : sharing ? c.delivered : c.issued) {
            const char* kind = r.kind == DmaKind::PD ? "pd" : r.kind == DmaKind::Read ? "read" :
                               r.kind == DmaKind::Migration ? "migration" : "write";
            command_rows.row(r.serial, ',', kind, ',', r.id, ',', r.d, ',', r.lane, ',',
                             r.key, ',', r.pages, ',', r.bytes, ',', r.queued_ns, ',',
                             r.start_ns, ',', r.end_ns);
        }
        for (auto m : c.moves) {
            const char* state = m.state == PdMoveState::Queued ? "queued" :
                                m.state == PdMoveState::Copied ? "copied" :
                                m.state == PdMoveState::Moved ? "moved" :
                                m.state == PdMoveState::Cancelled ? "cancelled" : "conflict";
            moves << now << ',' << m.serial << ',' << m.id << ',' << m.from << ',' << m.to << ','
                  << m.key << ',' << m.pages << ',' << m.prefetch << ',' << state << '\n';
        }
        for (auto r : c.reserved)
            reserves << now << ',' << r.id << ',' << r.p << ',' << r.d << ',' << r.prompt_pages
                     << ',' << r.full_pages << ',' << r.hit_pages << ',' << r.active_hit_pages
                     << ',' << r.restored_pages << ',' << r.pd_pages << '\n';
        // Grouped projections of one timestamp. Cross-kind order is not exposed by PdChanges.
        for (auto s : c.retired) event_rows.row(now, ",retire,,,", s);
        for (auto r : c.unlocked) event_rows.row(now, ",unlock,", r.id, ',', r.p, ',');
        for (int id : c.published) event_rows.row(now, ",publish,", id, ",,");
    }
    template<class Delta>
    void snapshot(Time t, const PdEngine& pd, const Routing& router, Delta delta) {
        if (selection) ++selection->frames;
        for (int p = 0; p < pd.prefillers(); ++p) {
            if (pd.outstanding(p) != router.live(p)) throw std::logic_error("PD source count drift");
            if (!selection) resource_rows.row(t, ",P,", p, ',', pd.used_p(p), ',', pd.outstanding(p),
                              ",,,,,,,", status_name(pd.worker_state(PdStage::Prefill, p)));
        }
        for (int d = 0; d < pd.decoders(); ++d) {
            const auto r = pd.resources(d);
            if (selection) { selection->sample(r.pinned); continue; }
            resource_rows.row(t, ",D,", d, ",,,", r.pinned, ',', r.idle, ',',
                              r.write_locked, ',', r.host_used, ',', r.host_read_locked, ',',
                              r.rounds + delta(d), ',', status_name(pd.worker_state(PdStage::Decode, d)));
        }
    }
    void flush() {
        // Both a live fork and a replay cut must see the complete prefix.
        resource_rows.flush(); span_rows.flush(); member_rows.flush();
        command_rows.flush(); wait_rows.flush(); event_rows.flush();
        if (pool.is_open()) pool.flush();
        if (!selection) resources.flush();
        for (auto* file : {&decisions,&requests,&commands,&events,&reserves,&moves,&spans,
                           &hits,&restores,&waits,&members,&hops,&cancelled}) file->flush();
    }
    void close() {
        flush();
        if (pool.is_open()) pool.close();
        decisions.close(); requests.close(); commands.close();
        if (!selection) resources.close();
        events.close(); reserves.close(); moves.close(); spans.close();
        hits.close(); restores.close(); waits.close(); members.close(); hops.close(); cancelled.close();
    }
};

struct PdResult {
    SelectionOutput selected;
    std::vector<std::pair<int,int>> mapping;
    Time last = -1, drained = 0;
    std::int64_t tokens = 0, deviated = 0;
};

inline Time p90(std::vector<Time>& values) {
    auto rank = values.end() - 1 - values.size() / 10;
    std::nth_element(values.begin(), rank, values.end());
    return *rank;
}

// Own callback targets at stable addresses. A live child copies the
// application state before the base arm consumes the pending assignment.
struct PdSession {
    // Callbacks capture this session's members. Move the owning unique_ptr.
    PdSession(PdSession&&) = delete;
    PdSession& operator=(PdSession&&) = delete;
    Billing billing;
    std::unique_ptr<PdEngine> engine;
    std::optional<PdFlow> flow;
    std::deque<std::pair<Time,int>> closing;
    Routing router;
    std::vector<int> caps;
    std::vector<int> p_limits;
    std::vector<ReplicaBudget> replicas;
    PdResult result;
    bool cancelled = false;
    std::size_t cancelled_count = 0, capacity_count = 0;
    std::size_t native = 0, fixed_routes = 0, checked = 0;
    std::vector<Time> ttft, e2e;
    Time native_next = -1;
    std::vector<std::uint8_t> plugin_state;

    PdSession(const std::string& input, const std::string& config, PdHost host,
              const Options& opt, const std::filesystem::path& path, bool crossed,
              const PdResult* replay, bool branch)
        : engine(std::make_unique<PdEngine>(input, config, host, billing.configure(opt.clock, path, opt.select_output))),
          router(engine->prefillers(), opt.route) {
        auto& pd = *engine;
        if (opt.clock.starts_with("fpm:")) pd.require_context(FpmTable::context_limit);
        if (opt.clock.starts_with("4090-")) pd.require_context(Step4090::context_limit);
        caps = pd_domain(config, pd);
        const auto end_p = caps.begin() + pd.prefillers();
        if (*std::min_element(caps.begin(), end_p) != *std::max_element(caps.begin(), end_p))
            p_limits.assign(caps.begin(), end_p);
        if (opt.colocate) {
            pd.colocate();
            for (int i = 0; i < pd.prefillers(); ++i) {
                int d = caps[i + pd.prefillers()];
                if (caps[i] > INT_MAX - d) throw std::overflow_error("paired page budget too large");
                caps[i] += d;
            }
            caps.resize(pd.prefillers());
        }
        if (opt.redirect) pd.redirect_on_drain();
        if (opt.feedback && opt.loans.empty() && (opt.share_links ? !opt.wire_routes.empty() :
            !(opt.cache.watch_load && opt.cache.budget_pages)))
            pd.enable_feedback();
        replicas = layout(opt.memory, caps, billing.ranks(), host.page_bytes);
        billing.check_fleet(pd.prefillers(), pd.decoders(), opt.colocate, replicas);
        if (crossed && pd.fixed()) throw std::invalid_argument("cross requires a free least config");
        if ((pd.fixed() || (crossed && !branch)) && (opt.route.target_id >= 0 || opt.route.policy != "builtin"))
            throw std::invalid_argument("fixed/cross arms exclude external policies and single overrides");
        if (replay) pd.fix_routes(replay->mapping);
        if (!opt.pd_jobs.empty()) {
            auto local = opt;
            local.out = path;
            flow.emplace(pd, local, billing);
            if (flow->stable_ids().enabled() && opt.route.policy.starts_with("so:"))
                throw std::invalid_argument("stable-input requires builtin or so21: routing");
            router.stable_input(flow->stable_ids());
        }
        else for (auto [id, at] : opt.cancellations) pd.cancel_at(id, at);
        for (auto m : opt.loans) pd.borrow(m.worker, m.floor, m.limit);
        closing = windows(opt, pd);
        if (!opt.paths.empty()) pd.topology(topology(opt.paths));
        if (!opt.wire_routes.empty()) billing.route(pd, opt.wire_routes, path);
        if (opt.share_links) {
            if (opt.fold_pd || opt.merge_pd)
                throw std::invalid_argument("shared links exclude fixed fold or merge");
            pd.share_links(PdSharing::Weighted, opt.page_policy);
            if (!opt.wire_routes.empty()) billing.enable_async(pd,path);
        }
        if (opt.cache.mode != PdCacheMode::Local) pd.cache_policy(opt.cache);
        if (!opt.recheck_writes) pd.enable_write_retry();
    }

    PdSession(const PdSession& old, const Options& opt)
        : billing(old.billing), closing(old.closing), router(old.router), caps(old.caps), p_limits(old.p_limits),
          replicas(old.replicas), result(old.result), cancelled(old.cancelled),
          cancelled_count(old.cancelled_count), capacity_count(old.capacity_count),
          native(old.native), fixed_routes(old.fixed_routes), checked(old.checked),
          ttft(old.ttft), e2e(old.e2e), native_next(old.native_next), plugin_state(old.plugin_state) {
        if (old.flow) flow.emplace(*old.flow, billing);
        engine = old.engine->fork(opt.clock.empty() ? PdClock{} : billing.callback(),
                                  flow ? flow->hooks() : PdGeneration{},billing.progress());
        router.enable_override(opt.route);
    }
};

} // namespace sf21
#include "pd_sweep.hpp"

namespace sf21 {
inline PdResult pd_arm(const std::string& input, const std::string& config, PdHost host,
                       const Options& opt, const std::string& label,
                       const PdResult* replay = nullptr, PdReplay* branch = nullptr,
                       std::unique_ptr<PdSession>* saved = nullptr,
                       PdSweep* collecting = nullptr, std::unique_ptr<PdSession> seed = {}) {
    if ((saved != nullptr) != (branch && opt.native_fork))
        throw std::logic_error("PD fork needs its own snapshot slot");
    const bool rebound = seed || (saved && *saved);
    bool resume = rebound && opt.sweep_mode != "warm";
    if (branch) branch->start(opt,label,resume);
    std::unique_ptr<PdSession> staged;
    const bool crossed = label != "single";
    const auto path = opt.share_prefix && label=="changed" ? opt.out / label / "suffix"
                    : crossed ? opt.out / label : opt.out;
    if (!rebound) new_directory(path);
    auto session = seed ? std::move(seed) : resume ? std::move(*saved) :
        std::make_unique<PdSession>(input, config, host, opt, path, crossed, replay, branch != nullptr);
    auto& [billing, engine, flow, closing, router, caps, p_limits, replicas, result, cancelled,
           cancelled_count, capacity_count, native, fixed_routes, checked, ttft, e2e, native_next, plugin_state] = *session;
    auto& pd = *engine;
    if (rebound) {
        billing.resume(pd,path);
        if (flow) flow->resume(path);
    }
    if (branch && label == "base") router.disable_override();
    Plugin plugin(opt.route.policy);
    RouteReceipt receipt;
    if (opt.audit_g05) {
        receipt.begin(plugin, resume ? &plugin_state : nullptr,
                      result.mapping.size(), pd.prefillers());
    } else if (branch && plugin) {
        plugin.reset();
        if (resume) plugin.transfer(SF21_LOAD,plugin_state);
    }
    PdLog log(path, rebound, plugin.pool != nullptr, opt.select_output ? &result.selected : nullptr);
    std::ofstream slices, loans;
    if (!opt.loans.empty()) {
        loans = output(path / "loans.csv", rebound);
        if (!rebound) loans << "time_ns,worker,before,after,p_used,pinned,idle,write_locked,discarded\n";
    }
    if (opt.share_links) {
        slices = output(path / "slices.csv", rebound);
        if (!rebound) slices << "serial,ordinal,link,start_ns,end_ns,weight,total_weight,served_bytes,remaining_bytes,part\n";
        slices.precision(20);
    }
    std::ofstream merged;
    CsvRows merged_rows{merged};
    std::uint64_t plans = 0, skipped = 0, grants = 0;
    if (opt.merge_pd) {
        pd.enable_merge();
        merged = output(path / "merged.csv");
        merged << "proposal_ns,stop_ns,commit_ns,d,start_ns,end_ns,rounds,first_cost,width,id,past,outputs,round_before\n";
    }
    auto flush_prefix = [&] {
        log.flush();
        if (slices.is_open()) slices.flush();
        if (loans.is_open()) loans.flush();
        billing.flush();
        flow->flush();
    };
    if (collecting) collecting->initial(*session,flush_prefix);
    auto next_time = [&] { return flow ? flow->earliest(pd.next_ns()) : pd.next_ns(); };
    for (auto t = resume ? pd.current().time_ns : next_time(); t >= 0; t = next_time()) {
        if (branch && !resume) native_next = pd.next_ns();
        const auto& c = resume ? pd.current() : pd.begin(t);
        if (!resume) {
            log.changes(c, opt.share_links);
            for (const auto& l : c.loans)
                loans << t << ',' << l.worker << ',' << l.before << ',' << l.after << ',' << l.p_used
                      << ',' << l.pinned << ',' << l.idle << ',' << l.write_locked << ',' << l.discarded << '\n';
            for (const auto& s : c.slices)
                slices << s.serial << ',' << s.ordinal << ',' << s.link << ',' << s.start_ns << ','
                       << s.end_ns << ',' << s.weight << ',' << s.total_weight << ',' << s.served_bytes
                       << ',' << s.remaining_bytes << ',' << s.part << '\n';
            cancelled_count += c.cancelled.size();
            for (auto r : c.cancelled) result.tokens += r.outputs;
            for (auto m : c.moves)
                if (m.serial == opt.cancel_move && m.state == PdMoveState::Queued) {
                    pd.cancel_migration(m.serial);
                    cancelled = true;
                }
            for (auto r : c.finished) {
                result.mapping.at(r.id).second = r.d;
                result.tokens += r.output;
                if (r.capacity) {
                    ++capacity_count;
                    continue;
                }
                ttft.push_back(r.first_ns - r.arrival_ns);
                e2e.push_back(r.finish_ns - r.arrival_ns);
                result.last = r.finish_ns;
            }
            for (auto r : c.unlocked) router.release(t, r.p);
            if (flow) flow->retire(c);
            while (!closing.empty() && closing.front().first <= t) {
                router.drain(closing.front().second);
                closing.pop_front();
            }
        }
        while (resume || !flow || flow->submit(pd, t)) {
            const auto a = pd.pending(!opt.single_proposal);
            if (!a) {
                if (resume) throw std::logic_error("missing pending PD cut on resume");
                if (flow) throw std::logic_error("submitted PD request not ready");
                break;
            }
            int id = a->id, attempt = 0;
            PolicyCall policy{plugin.call, plugin.pool, -1, -1, &log.pool, opt.audit_g05 ? &receipt : nullptr};
            if (flow) {
                const auto& job = flow->input(a->id);
                if (a->prompt != job.prompt || a->time_ns != job.arrival_ns)
                    throw std::logic_error("native arrival differs from workflow");
                id = job.id;
                attempt = job.attempt;
                policy.tenant = job.tenant;
                policy.model = job.model;
                if (!resume) billing.bind_template(id, job.model);
            }
            const int target=opt.width_id>=0 ? opt.width_id : opt.route.target_id;
            if (resume && (id != target || attempt != opt.route.target_attempt))
                throw std::logic_error("resume would skip the pending PD cut");
            const int fixed = pd.fixed() ? a->proposed_p : -1;
            const auto* domain = flow ? flow->eligible(a->id) : nullptr;
            const auto* allowed = domain;
            std::vector<int> fitting;
            if (!p_limits.empty()) {
                const auto accept = [&](int p) {
                    if (p_limits[p] >= (a->prompt+15)/16) fitting.push_back(p);
                };
                if (domain) for (int p : *domain) accept(p);
                else for (int p = 0; p < pd.prefillers(); ++p) accept(p);
                if (fitting.empty()) throw std::invalid_argument("prompt exceeds eligible P page budgets");
                allowed = &fitting;
            }
            if (collecting) collecting->pending(id,attempt,a->id,t,*session,flush_prefix);
            if (id==opt.width_id && attempt==opt.route.target_attempt)
                flow->apply_width(a->id,t,opt.width_rule);
            if (branch && opt.route.target_id == id && opt.route.target_attempt == attempt) {
                branch->cut(path, id, attempt, a->id, t, [&](std::ostream& state) {
                    log.flush();
                    if (slices.is_open()) slices.flush();
                    if (loans.is_open()) loans.flush();
                    billing.flush();
                    pd.audit_owners();
                    state << "arrival " << native_next << ' ' << a->prompt << ' ' << a->proposed_p << '\n';
                    for (int p = 0; p < pd.prefillers(); ++p)
                        state << "P " << p << ' ' << pd.outstanding(p) << ' ' << pd.used_p(p) << '\n';
                    for (int d = 0; d < pd.decoders(); ++d) {
                        const auto r = pd.resources(d);
                        state << "D " << d << ' ' << r.pinned << ' ' << r.idle << ' ' << r.write_locked
                              << ' ' << r.host_used << ' ' << r.host_read_locked << ' ' << r.rounds << '\n';
                    }
                    router.checkpoint(state);
                    if (plugin) {
                        if (opt.audit_g05) receipt.cut(plugin,plugin_state,result.mapping.size());
                        else plugin.transfer(SF21_SAVE,plugin_state);
                        state << "plugin " << plugin_state.size() << '\n';
                        for (auto byte : plugin_state) state << unsigned(byte) << ' ';
                        state << '\n';
                    }
                    if (flow) flow->checkpoint(state);
                });
                if (saved && !resume) {
                    branch->fork(opt.out / "changed", [&] {
                        staged = std::make_unique<PdSession>(*session, opt);
                    });
                }
            }
            resume = false;
            const auto choice = router.choose(id, attempt, t, a->prompt, policy, &log.decisions, fixed, allowed);
            if (collecting) collecting->assigned(id,attempt,choice);
            if (pd.fixed()) ++fixed_routes;
            else if (a->proposed_p >= 0) {
                ++native;
                if (!domain && !plugin && !opt.route.period && !opt.route.delay) {
                    ++checked;
                    if (choice.proposed != a->proposed_p)
                        throw std::logic_error("native least mismatch at ID " + std::to_string(a->id));
                }
            }
            pd.assign(a->id, choice.actual);
            if (plugin.assigned) {
                const SFAssignment21 accepted{t, a->id, router.plugin_id(id), attempt,
                                              a->prompt, choice.proposed, choice.actual};
                if (opt.audit_g05) receipt.assigned(plugin,accepted,choice.proposed,choice.actual);
                else plugin.assigned(&accepted);
            }
            if (flow) flow->assigned(a->id, choice);
            result.mapping.emplace_back(choice.actual, -1);
            result.deviated += choice.proposed != choice.actual;
        }
        if (flow) flow->cancel_peers(pd, t);
        const Time external = flow ? flow->earliest(INT64_MAX) : INT64_MAX;
        const auto booked = c.hops.size(), waited = c.waits.size();
        const auto& span = pd.schedule(external, opt.fold_pd ? INT_MAX : 0);
        log.links(c, booked);
        for (auto i = waited; i < c.waits.size(); ++i) {
            const auto& w = c.waits[i];
            if (w.reason != PdWaitReason::Loan) throw std::logic_error("unexpected scheduling wait");
            log.wait_rows.row(t, ',', w.id, ',', w.d, ",loan");
        }
        if (opt.audit_owners) pd.audit_owners();
        log.snapshot(t, pd, router, [](int) { return 0; });
        if (span) {
            log.span_rows.row(log.next_span, ',', t, ',', t + span->elapsed(span->rounds), ',', span->rounds,
                              ',', span->first_cost, ',', span->width, ',', span->members.size());
            for (auto m : span->members)
                log.member_rows.row(log.next_span, ',', m.worker, ',', m.id, ',', m.past,
                                    ',', m.outputs, ',', m.round);
            ++log.next_span;
            if (opt.select_output) result.selected.frames += span->rounds-1;
            else span->skipped_snapshots([&](Time at, auto delta) { log.snapshot(at, pd, router, delta); });
        }
        if (opt.merge_pd) {
            if (const auto* batch = pd.merged()) {
                ++plans;
                for (const auto& piece : batch->pieces) {
                    const Time end = piece.start_ns + piece.elapsed(piece.rounds);
                    grants += piece.members.size() * piece.rounds;
                    for (auto m : piece.members)
                        merged_rows.row(t, ',', batch->stop_ns, ',', batch->end_ns, ',', m.worker,
                                        ',', piece.start_ns, ',', end, ',', piece.rounds, ',',
                                        piece.first_cost, ',', piece.width, ',', m.id, ',', m.past,
                                        ',', m.outputs, ',', m.round);
                }
                batch->skipped_snapshots(pd.decoders(), [&](Time at, auto delta) {
                    ++skipped;
                    if (opt.select_output) { ++result.selected.frames; return; }
                    log.snapshot(at, pd, router, delta);
                });
            }
        }
        result.drained = t;
    }
    if (opt.cancel_move >= 0 && !cancelled) throw std::logic_error("migration to cancel never issued");
    if (slices.is_open()) slices.close();
    if (loans.is_open()) loans.close();
    if (opt.retry_stats) {
        auto out = output(path / "retry_stats.csv");
        const auto& p = pd.write_retry();
        out << "enabled,probes,certified,cheap\n" << p.enabled << ',' << p.probes << ','
            << p.certified << ',' << p.cheap << '\n';
        out.close();
    }
    if (opt.feedback && !opt.no_feedback_stats && opt.share_links && !opt.wire_routes.empty() && opt.loans.empty()) {
        auto out = output(path / "progress_stats.csv");
        const auto& p = pd.frontier();
        out << "quiet,retired_ticks,two_d,boundary,mixed,busy\n" << p.quiet << ','
            << p.accepted - p.quiet << ',' << p.ties << ',' << p.boundary << ',' << p.mixed
            << ',' << p.busy << '\n';
        out.close();
    }
    if (opt.feedback && !opt.no_feedback_stats) {
        const auto& f = pd.frontier();
        auto out = output(path / "feedback_stats.csv");
        out << "attempts,accepted,reused,fallback,invalidated\n" << f.attempts << ',' << f.accepted
            << ',' << f.reused << ',' << f.fallback << ',' << f.invalidated << '\n';
        out.close();
    }
    billing.close();
    if (opt.audit_g05) receipt.finish(plugin,result.mapping.size());
    router.verify();
    auto stats = output(path / "selector.csv");
    router.counters(stats);
    stats.close();
    auto proposals = output(path / "proposals.csv");
    proposals << "dispatches,native_least,fixed_routes,compared\n" << result.mapping.size()
              << ',' << native << ',' << fixed_routes << ',' << checked << '\n';
    proposals.close();
    if (opt.fold_pd) {
        const auto& f = pd.fold_stats();
        auto folds = output(path / "fold_stats.csv");
        folds << "calls,no_bound,other_clock,idle,in_flight,unequal_clocks,due,interrupted,folded,rounds,skipped\n"
              << f.calls << ',' << f.no_bound << ',' << f.other_clock << ',' << f.idle << ','
              << f.in_flight << ',' << f.unequal_clocks << ',' << f.due << ',' << f.interrupted << ','
              << f.folded << ',' << f.rounds << ',' << f.skipped << '\n';
        folds.close();
        if (opt.merge_pd) {
            merged_rows.flush();
            merged.close();
            auto totals = output(path / "merge_stats.csv");
            totals << "schedules,plans,merged_grants,merged_skipped,fold_skipped,resource_timestamps\n"
                   << f.calls + plans << ',' << plans << ',' << grants << ',' << skipped << ','
                   << f.skipped << ',' << f.calls + plans + skipped + f.skipped << '\n';
            totals.close();
        }
    }
    if (!pd.drained() || ttft.size() + cancelled_count + capacity_count != result.mapping.size())
        throw std::logic_error("undrained native PD");
    if (flow) flow->save(path, result.drained);
    log.close();
    if (opt.select_output) {
        auto out = output(path / "selection.csv");
        result.selected.write(out, !opt.clock.empty(), !opt.steps.empty());
        out.close();
    }
    if (!replicas.empty()) {
        auto allocation = output(path / "allocation.csv");
        allocation << "stage,worker,ranks,configured_pages,usable_pages,logical_page_bytes,allocated_ns,card_ns\n";
        for (int i = 0; i < static_cast<int>(replicas.size()); ++i) {
            const auto& r = replicas[i];
            const bool p = i < pd.prefillers();
            allocation << (opt.colocate ? "PD" : p ? "P" : "D") << ',' << (p ? i : i - pd.prefillers()) << ',' << r.ranks
                       << ',' << caps[i] << ',' << r.pages << ',' << r.logical_page_bytes << ','
                       << result.drained << ',' << r.card_ns(result.drained) << '\n';
        }
        allocation.close();
    }
    Time rounds = 0;
    for (int d = 0; d < pd.decoders(); ++d) rounds = cost_detail::add(rounds, pd.resources(d).rounds);
    std::ostringstream summary_row;
    summary_row << label << ',' << ttft.size() << ',' << result.tokens << ',' << result.last << ','
              << result.drained << ',' << result.deviated << ',';
    if (ttft.empty()) summary_row << ',';
    else summary_row << p90(ttft) << ',' << p90(e2e);
    summary_row << ',' << rounds << ',' << cancelled_count << '\n';
    if (collecting) collecting->baseline_result(summary_row.str());
    std::cout << summary_row.str();
    if (branch) branch->finish();
    // On a failed copy, prefix write or base suffix, staged is destroyed
    // before the caller can observe any snapshot.
    if (staged) *saved = std::move(staged);
    return std::move(result);
}

inline void run_pd(int argc, char** argv) {
    if (argc < 8) throw std::invalid_argument(
        "--pd20 INPUT CONFIG HOST_PAGES PAGE_BYTES shared|separate|cross scan|index [ID P] --out DIR");
    auto opt = options(argc, argv, 7, true);
    std::string_view mode = argv[6];
    if (mode.starts_with("paths:") && mode.size() > 6) opt.paths = mode.substr(6);
    else if (mode != "shared" && mode != "separate" && mode != "cross")
        throw std::invalid_argument("expected shared, separate, cross or paths:FILE");
    if ((!opt.wire_routes.empty() || opt.share_links) && opt.paths.empty())
        throw std::invalid_argument("--wire-routes and --share-links need paths:TOPOLOGY");
    if (mode == "cross" && (opt.cancel_move >= 0 || !opt.cancellations.empty()))
        throw std::invalid_argument("cancellation requires a single PD arm");
    if (mode == "cross" && !opt.pd_jobs.empty())
        throw std::invalid_argument("dynamic workflow requires a single PD arm");
    PdHost host{number(argv[4]), number(argv[5]), mode != "separate"};
    std::cout << "arm,done,output_tokens,last_finish_ns,drained_ns,changed_p,p90_ttft_ns,p90_e2e_ns,d_rounds,cancelled\n";
    if (!opt.sweep_mode.empty()) {
        if (mode == "cross") throw std::invalid_argument("sweep needs one topology");
        PdSweep sweep(opt);
        sweep.run([&](const Options& next, PdSweep* collect, std::unique_ptr<PdSession> seed) {
            pd_arm(argv[2],argv[3],host,next,"single",nullptr,nullptr,nullptr,collect,std::move(seed));
        });
        return;
    }
    if (opt.branch) {
        if (mode == "cross") throw std::invalid_argument("native branch needs a single topology");
        new_directory(opt.out);
        PdReplay checkpoint(opt.out, opt.native_fork, opt.share_prefix);
        std::unique_ptr<PdSession> snapshot;
        auto* saved = opt.native_fork ? &snapshot : nullptr;
        pd_arm(argv[2], argv[3], host, opt, "base", nullptr, &checkpoint, saved);
        if (!opt.sibling_p.empty()) {
            // The original pending image has not resumed. Each sibling binds
            // its own progress, pricing, generation, routes and output handles.
            auto next = opt;
            for (int worker : opt.sibling_p) {
                next.route.target_p = worker;
                next.out = opt.out / ("p" + std::to_string(worker));
                new_directory(next.out);
                if (!opt.native_fork) {
                    checkpoint.replay_sibling(next.out);
                    pd_arm(argv[2], argv[3], host, next, "changed", nullptr, &checkpoint, nullptr);
                    continue;
                }
                std::unique_ptr<PdSession> child;
                checkpoint.fork(next.out / "changed", [&] {
                    child = std::make_unique<PdSession>(*snapshot, next);
                });
                pd_arm(argv[2], argv[3], host, next, "changed", nullptr, &checkpoint, &child);
            }
        }
        // The primary target runs last, consuming the seed without copying.
        pd_arm(argv[2], argv[3], host, opt, "changed", nullptr, &checkpoint, saved);
        return;
    }
    if (mode != "cross") {
        pd_arm(argv[2], argv[3], host, opt, "single");
        return;
    }
    new_directory(opt.out);
    const auto s = pd_arm(argv[2], argv[3], host, opt, "shared");
    host.shared = false;
    const auto d = pd_arm(argv[2], argv[3], host, opt, "separate");
    if (s.mapping.size() != d.mapping.size()) throw std::logic_error("cross input count changed");
    auto diff = output(opt.out / "first_p_difference.csv");
    diff << "stage,id,shared,separate\n";
    // P dispatch is in ID order. D selection can occur out of ID order.
    for (std::size_t i = 0; i < s.mapping.size(); ++i)
        if (s.mapping[i].first != d.mapping[i].first) {
            diff << "P," << i << ',' << s.mapping[i].first << ',' << d.mapping[i].first << '\n';
            break;
        }
    diff.close();
    auto destinations = output(opt.out / "d_differences_by_id.csv");
    destinations << "id,shared_d,separate_d\n";
    for (std::size_t i = 0; i < s.mapping.size(); ++i)
        if (s.mapping[i].second != d.mapping[i].second)
            destinations << i << ',' << s.mapping[i].second << ',' << d.mapping[i].second << '\n';
    destinations.close();
    pd_arm(argv[2], argv[3], host, opt, "separate-fixed-shared", &s);
    host.shared = true;
    pd_arm(argv[2], argv[3], host, opt, "shared-fixed-separate", &d);
}
} // namespace sf21
