#pragma once
#include "scenario.hpp"
#include "../fabric/fabric.hpp"
#include "../cost/model.hpp"
#include "../fast/decode.hpp"
#include "../fast/serial_reuse.hpp"
#include <iostream>
#include <optional>

namespace sf21 {

// All mutable state, including the as-yet unprocessed head event, belongs
// to the simulation. A copy made just before dispatch owns the whole suffix.
class Serial {
    struct Row {
        Decision choice;
        int d, link;
        Time ready, reserved, tx_start, delivered, decode_start, done, first = -1;
    };
    struct Span { std::size_t dispatch; DecodeSpan span; };
    Calendar events_;
    Workload work_;
    Cost cost_;
    Fabric fabric_;
    CapacityBand capacities_;
    Routing router_;
    int cap_, nd_;
    bool trace_, fold_, detailed_;
    Controls controls_;
    std::optional<Prefill> pool_;
    std::optional<SerialDecode> decode_;
    std::optional<Generation> generation_;
    std::vector<Time> p_tail_, d_tail_;
    std::vector<Row> rows_;
    std::vector<std::size_t> current_;
    std::vector<Span> spans_;
    std::deque<int> waiting_;
    std::size_t complete_ = 0;
    Time retry_at_ = -1;
    std::uint64_t seq_ = 0;

    void record(const char* kind, int id, int worker, int value) {
        if (!trace_) return;
        std::cerr << seq_++ << ',' << events_.now() << ',' << kind << ',' << id
                  << ',' << worker << ',' << value;
        if (detailed_) {
            if (id < 0) std::cerr << ",,";
            else std::cerr << ',' << current_[id] << ',' << work_.models()[current_[id]].input.attempt;
        }
        std::cerr << '\n';
    }
    int pages(int id) const { return (work_.graph().at(id).prompt - 1) / 16 + 1; }
    Row& active(int id) { return rows_[current_[id]]; }

    void reserve(Time now) {
        while (!waiting_.empty()) {
            const int id = waiting_.front(), size = pages(id);
            const int dest = capacities_.choose(fabric_, nd_, size, id, now);
            if (dest < 0) return;
            auto& r = active(id);
            auto tx = fabric_.send(id, r.choice.actual, dest, size, now);
            r.d = dest;
            r.link = tx.link;
            r.reserved = now;
            r.tx_start = tx.start_ns;
            record("reserve", id, dest, fabric_.used(dest));
            events_.push({tx.end_ns, Phase::Delivered, id, dest});
            waiting_.pop_front();
        }
    }

    void step(Callback plugin) {
        const auto event = events_.pop();
        const auto [now, phase, id, worker] = event;
        auto span = [&](DecodeSpan s) { spans_.push_back({current_[s.id], s}); };
        if (decode_) {
            if (fold_) decode_->advance_to<true>(now, span);
            else decode_->advance_to<false>(now, span);
        }
        if (work_.handle(events_, event)) {
            record(worker == -2 ? "tool_return" : "tool_retry", id, worker, -1);
            return;
        }
        switch (phase) {
        case Phase::Control:
            pool_->control(events_, router_, id);
            break;
        case Phase::Arrival: {
            if (pages(id) > cap_) throw std::invalid_argument("prompt exceeds decoder capacity");
            const auto a = work_.dispatch(id, now);
            current_[id] = a.dispatch_id;
            auto& r = rows_.emplace_back();
            const auto* allowed = controls_.eligible.empty() ? nullptr : &controls_.eligible.at({a.tenant, a.model});
            r.choice = router_.choose(id, a.attempt, now, a.prompt, {plugin}, nullptr, -1, allowed);
            const int p = r.choice.actual;
            record(r.choice.action == std::string_view("policy") ? "dispatch" : r.choice.action,
                   id, p, router_.live(p));
            if (pool_) {
                pool_->submit(events_, p, a.dispatch_id, id, a.prompt);
                break;
            }
            r.ready = flow_after(std::max(now, p_tail_[p]), cost_.prefill(a.prompt));
            p_tail_[p] = r.ready;
            events_.push({r.ready, Phase::Schedule, id, p});
            break;
        }
        case Phase::Schedule: {
            auto ready = [&](int request) {
                active(request).ready = now;
                record("ready", request, worker, router_.live(worker));
                waiting_.push_back(request);
                if (waiting_.size() == 1) reserve(now);
            };
            if (worker == -1) reserve(now);
            else if (id == Prefill::launch_tag) pool_->launch(events_, cost_, worker);
            else if (id == Prefill::retire_tag) pool_->retire(events_, worker, ready);
            else ready(id);
            break;
        }
        case Phase::Delivered: {
            const auto& job = work_.graph().at(id);
            auto& r = active(id);
            const int p = r.choice.actual;
            fabric_.deliver(id, now);
            router_.release(now, p);
            if (pool_) pool_->released(now, p, router_.live(p));
            record("deliver", id, p, router_.live(p));
            r.delivered = now;
            if (generation_) {
                generation_->deliver(events_, worker, work_.models()[current_[id]].input, job.output);
                break;
            } else if (decode_) {
                const auto service = decode_->deliver(id, worker, job.output);
                r.decode_start = service.start_ns;
                r.done = service.end_ns;
            } else {
                r.decode_start = std::max(now, d_tail_[worker]);
                d_tail_[worker] = r.done = flow_after(r.decode_start, cost_.decode(job.output));
            }
            events_.push({r.done, Phase::Finish, id, worker});
            break;
        }
        case Phase::Finish: {
            auto result = Outcome::Success;
            int generated = work_.graph().at(id).output;
            if (generation_) {
                const auto done = generation_->finish(events_, id, worker);
                if (!done) break;
                auto& r = active(id);
                r.first = done->first_ns;
                r.decode_start = done->start_ns;
                r.done = now;
                result = done->result;
                generated = done->generated;
            }
            if (decode_) span(decode_->finish(id, worker));
            fabric_.release(id);
            record("finish", id, worker, fabric_.used(worker));
            ++complete_;
            work_.finish(events_, id, generated, result);
            // Retry only after every same-time release has become visible.
            if (!waiting_.empty() && retry_at_ != now) {
                retry_at_ = now;
                events_.push({now, Phase::Schedule, id, -1});
            }
            break;
        }
        }
    }

public:
    const CapacityBand& capacity_band() const { return capacities_; }
    Time drained_ns() const { return work_.flow_end_ns(); }

    Serial(Scenario scenario, int np, int nd, int cap, int links, const Options& opt)
        : work_(std::move(scenario.work)), cost_(scenario.pf, scenario.dec),
          fabric_(np, nd, cap, links, scenario.setup, scenario.per_page), router_(np, opt.route),
          cap_(cap), nd_(nd), trace_(opt.trace), fold_(opt.decode == "fold"), detailed_(!opt.flow.empty()),
          controls_(std::move(scenario.controls)),
          p_tail_(np), d_tail_(nd), current_(work_.graph().size(), SIZE_MAX) {
        if (!controls_.eligible.empty()) {
            if (opt.route.policy != "builtin") throw std::invalid_argument("SFRoute20 lacks tenant/model fields");
            for (const auto& entry : controls_.eligible)
                for (int p : entry.second)
                    if (p >= np) throw std::invalid_argument("worker outside P pool");
        }
        if (controls_.pool.width) {
            for (auto change : controls_.pool.changes)
                if (change.kind == PoolPlan::Kind::Drain && opt.route.policy != "builtin")
                    throw std::invalid_argument("SFRoute20 has no draining-worker mask");
            pool_.emplace(events_, np, std::move(controls_.pool));
        }
        if (controls_.slots) {
            if (!opt.decode.empty()) throw std::invalid_argument("generation excludes --decode");
            generation_.emplace(nd, controls_.slots, cost_, std::move(controls_.generation), controls_.seed);
        }
        if (!opt.decode.empty()) decode_.emplace(nd, cost_.decode(1));
        work_.begin(events_);
        if (trace_) std::cerr << "seq,time_ns,event,id,worker,load_or_pages"
                              << (detailed_ ? ",dispatch_id,attempt\n" : "\n");
    }

    void until_target(const RouteOptions& opt) {
        while (!events_.empty()) {
            auto e = events_.peek();
            if (e.phase == Phase::Arrival && e.id == opt.target_id) {
                auto prev = current_[e.id];
                if ((prev == SIZE_MAX ? 0 : work_.models()[prev].input.attempt + 1) == opt.target_attempt)
                    return;
            }
            step(nullptr);
        }
        throw std::logic_error("branch target never dispatched");
    }
    void disable_override() { router_.disable_override(); }
    bool reuse_output(Serial& completed, LeastMode mode, int links) {
        const auto k = rows_.size();
        step(nullptr);
        router_.verify_override();
        return reuse_serial_result(completed.rows_, k, rows_[k], mode, nd_, links);
    }

    void finish(Callback plugin) {
        while (!events_.empty()) step(plugin);
        if (pool_) pool_->verify();
        if (complete_ != rows_.size() || !work_.drained() || !waiting_.empty() ||
            !fabric_.drained() || (decode_ && !decode_->drained()) ||
            (generation_ && !generation_->drained()))
            throw std::logic_error("undrained workload or fabric");
        router_.verify();
        record(events_.now() == work_.flow_end_ns() ? "drained" : "calendar_end", -1, -1, 0);
        if (trace_ && !std::cerr) throw std::runtime_error("trace write failed");
    }

    void requests(std::ostream& out, bool attempts) const {
        if (attempts) out << "dispatch_id,attempt,";
        out << "id,parent,arrival_ns,proposed_p,actual_p,p_ready_ns,d,reserve_ns,link,"
               "tx_start_ns,delivered_ns,decode_start_ns,done_ns"
            << (generation_ ? ",first_ns\n" : "\n");
        for (std::size_t i = 0; i < rows_.size(); ++i) {
            const auto k = attempts ? i : current_[i];
            const auto& a = work_.models()[k].input;
            const auto& r = rows_[k];
            if (attempts) out << k << ',' << a.attempt << ',';
            out << a.id << ',' << work_.graph().at(a.id).parent << ',' << a.arrival_ns << ','
                << r.choice.proposed << ',' << r.choice.actual << ',' << r.ready << ',' << r.d << ','
                << r.reserved << ',' << r.link << ',' << r.tx_start << ',' << r.delivered
                << ',' << r.decode_start << ',' << r.done;
            if (generation_) out << ',' << r.first;
            out << '\n';
        }
    }

    void save(const std::filesystem::path& dir, bool attempts) const {
        auto req = output(dir / "requests.csv");
        requests(req, attempts);
        req.close();
        auto log = output(dir / "decisions.csv");
        decision_header(log);
        for (const auto& m : work_.models()) {
            const auto& a = m.input;
            decision_row(log, a.dispatch_id, a.id, a.attempt, a.arrival_ns, rows_[a.dispatch_id].choice);
        }
        log.close();
        auto stats = output(dir / "selector.csv");
        router_.counters(stats);
        stats.close();
        if (!attempts) {
            auto bounds = output(dir / "capacity.csv");
            bounds << "min_pages,max_pages\n" << capacities_.lower() << ',' << capacities_.upper() << '\n';
            bounds.close();
        }
        if (attempts) save_flow(dir, work_, controls_);
        if (pool_) {
            auto grants = output(dir / "prefill.csv");
            auto workers = output(dir / "workers.csv");
            pool_->save(grants, workers);
            grants.close();
            workers.close();
        }
        if (controls_.waves) {
            std::vector<FlowPlacement> bills(rows_.size());
            for (const auto& m : work_.models()) {
                const auto k = m.input.dispatch_id;
                bills[k].prefill_ns = cost_.prefill(m.input.prompt);
                bills[k].decode_ns = rows_[k].done - rows_[k].decode_start;
            }
            const auto samples = controls_.waves->report(work_, bills, controls_.cutoff, controls_.policy);
            save_samples(dir, controls_, samples);
        }
        if (generation_) {
            auto out = output(dir / "generation.csv");
            out << "dispatch_id,id,attempt,d,round,before,start_ns,drafted,verified,accepted,corrected,"
                   "emitted,rolled_back,unused_slots,final_release,draft_ns,verify_ns,end_ns,stop\n";
            for (const auto& r : generation_->rounds()) {
                const auto stop = r.stop == StopReason::More ? "more" : r.stop == StopReason::Eos ? "eos" :
                                  r.stop == StopReason::Limit ? "limit" :
                                  r.stop == StopReason::Cancelled ? "cancelled" : "capacity";
                out << r.dispatch_id << ',' << r.id << ',' << r.attempt << ',' << r.worker << ','
                    << r.index << ',' << r.before << ',' << r.start_ns << ',' << r.drafted << ','
                    << r.verified << ',' << r.accepted << ',' << r.corrected << ',' << r.emitted
                    << ',' << r.rolled_back << ',' << r.unused_slots << ',' << r.final_release << ','
                    << r.draft_ns << ',' << r.verify_ns << ',' << r.end_ns << ',' << stop << '\n';
            }
            out.close();
        }
        if (decode_) {
            auto tokens = output(dir / "tokens.csv");
            tokens << "dispatch_id,id,attempt,d,token,time_ns\n";
            for (const auto& entry : spans_) {
                auto k = entry.dispatch;
                entry.span.expand([&](int id, int d, int token, Time t) {
                    tokens << k << ',' << id << ',' << work_.models()[k].input.attempt << ','
                           << d << ',' << token << ',' << t << '\n';
                });
            }
            tokens.close();
        }
        auto summary = output(dir / "summary.csv");
        // Control changes may outlive the workload. No DMA outlives model Finish here.
        summary << "nodes,dispatches,flow_end_ns,drained_ns,calendar_end_ns\n" << work_.graph().size() << ','
                << rows_.size() << ',' << work_.flow_end_ns() << ',' << work_.flow_end_ns()
                << ',' << events_.now() << '\n';
        summary.close();
    }
};
} // namespace sf21
