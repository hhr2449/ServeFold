#pragma once
#include "native_generation.hpp"
#include "../flow/pd_feedback.hpp"

namespace sf21 {

// The native engine owns physical jobs and resources. Only released model
// attempts enter the workflow. Its calendar holds roots, retries and tools.
class PdFlow {
    Controls controls_;
    PdFeedback feedback_;
    std::optional<StepProgram> steps_;
    std::map<int, Time> stops_;
    std::map<Time, std::pair<int,int>> commands_;
    std::vector<int> current_;
    std::vector<std::size_t> call_;
    std::ofstream timeline_, dispatches_;
    std::uint64_t sequence_ = 0;
    struct RaceStop { Time now, due; int winner, id, physical; };
    std::vector<RaceStop> retired_by_peer_;
    CandidateRace* race(int id) {
        const auto pos = controls_.contest.find(id);
        return pos == controls_.contest.end() ? nullptr : &controls_.races[pos->second].second;
    }

    void record(Time t, const char* kind, int physical, int p = -1, int d = -1,
                Time serial = -1, int tool = -1) {
        const auto& a = input(physical);
        timeline_ << sequence_++ << ',' << t << ',' << kind << ',' << physical << ','
                  << a.id << ',' << a.attempt << ',' << p << ',' << d << ',' << serial
                  << ',' << tool << '\n';
    }
    void submission(Time t) {
        const auto& calls = feedback_.workload().calls();
        const auto& c = calls.back();
        call_[c.id] = calls.size() - 1;
        record(t, "tool_submit", current_[c.id], -1, -1, -1, c.tool_attempt);
    }
    PdFeedback::Submit submitter() {
        return [this](PdEngine& engine, const FlowArrival& a, int parent, const FlowResult& node) {
            return steps_->submit(engine, a, parent, node);
        };
    }
    PdFlow(PdEngine& pd, const Options& opt, Scenario scenario)
        : controls_(std::move(scenario.controls)), feedback_(pd, std::move(scenario.work),
              opt.steps.empty() ? PdFeedback::Submit{} : submitter()),
          current_(pd.templates(), -1), call_(current_.size()),
          timeline_(output(opt.out / "timeline.csv")), dispatches_(output(opt.out / "dispatches.csv")) {
        if (!controls_.eligible.empty()) {
            if (opt.route.policy.starts_with("so:")) throw std::invalid_argument("tenant/model pools require builtin or so21:");
            for (const auto& entry : controls_.eligible)
                for (int p : entry.second)
                    if (p >= pd.prefillers()) throw std::invalid_argument("worker outside P pool");
        }
        for (auto [id, at] : opt.cancellations)
            if (id >= pd.templates() || race(id) || !stops_.emplace(id, at).second)
                throw std::invalid_argument("invalid or duplicate workflow cancellation");
        timeline_ << "seq,time_ns,event,dispatch_id,id,attempt,p,d,serial,tool_attempt\n";
        dispatches_ << "dispatch_id,id,attempt,task,arrival_ns,prompt,proposed_p,actual_p,action\n";
    }
public:
    PdFlow(const PdFlow& old, Billing& billing)
        : controls_(old.controls_), feedback_(old.feedback_), stops_(old.stops_), commands_(old.commands_),
          current_(old.current_), call_(old.call_), sequence_(old.sequence_), retired_by_peer_(old.retired_by_peer_) {
        if (old.steps_) {
            steps_.emplace(*old.steps_, billing);
            feedback_.rebind(submitter());
        }
    }
    PdGeneration hooks() { return steps_ ? steps_->hooks() : PdGeneration{}; }
    void apply_width(int id,Time time,const std::string& rule) { steps_->apply_width(id,time,rule); }
    void track(int id,WidthEvidence& proof) { steps_->track(id,proof); }
    void resume(const std::filesystem::path& dir) {
        timeline_ = output(dir / "timeline.csv", true);
        dispatches_ = output(dir / "dispatches.csv", true);
        if (steps_) steps_->resume(dir);
    }
    PdFlow(PdEngine& pd, const Options& opt, Billing& billing)
        : PdFlow(pd, opt, load_scenario(opt.pd_jobs, opt)) {
        for (const auto& [key, workers] : controls_.decoders)
            pd.decoder_pool(key.first, key.second, workers);
        if (!opt.steps.empty()) steps_.emplace(pd, billing, opt);
    }
    Time earliest(Time native) const { return feedback_.next_ns(native); }
    void retire(const PdChanges& c) {
        const Time t = c.time_ns;
        if (steps_) {
            steps_->retire(c);
            steps_->stage(c);
            for (const auto& e : c.steps) record(t, "step", e.step.id, -1, e.step.d);
        }
        for (auto x : c.redirected) record(t, "redirect", x.id, -1, x.to);
        for (auto r : c.finished)
            if (r.capacity) record(t, "capacity", r.id, r.p, r.d);
        // One begin() is atomic. Rows within this group project the changes
        // by kind. They are not a reconstruction of D's internal instructions.
        for (auto s : c.retired) {
            const auto [id, d] = commands_.at(s);
            record(t, "retire", id, -1, d, s);
            commands_.erase(s);
        }
        for (auto r : c.unlocked) record(t, "unlock", r.id, r.p);
        for (int id : c.published) record(t, "publish", id);
        for (auto r : c.reserved) record(t, "reserve", r.id, r.p, r.d);
        for (auto r : c.issued) {
            commands_.emplace(r.serial, std::pair{r.id, r.d});
            record(t, "issue", r.id, -1, r.d, r.serial);
        }
        const auto& work = feedback_.workload();
        auto seen = work.calls().size();
        auto submitted = [&] {
            if (work.calls().size() == seen) return false;
            submission(t);
            ++seen;
            return true;
        };
        feedback_.retire(c, [&](const auto& r) {
            if (steps_) {
                bool capacity = false;
                if constexpr (requires { r.capacity; }) capacity = r.capacity;
                steps_->terminal(work.models()[r.id], capacity);
            }
            const auto result = work.models()[r.id].result;
            const int id = work.models()[r.id].input.id;
            if (auto* group = race(id)) {
                group->retire(id, r.id);
                group->observe(id, work.results()[id].result);
            }
            record(t, result == Outcome::Success ? "model_finish" : outcome_name(result), r.id, r.p, r.d);
            submitted();
        }, [&](int id) {
            if (auto* group = race(id)) group->observe(id, work.results()[id].result);
            if (submitted()) return;
            const auto& tool = work.calls().at(call_[id]);
            record(t, tool.timeout ? "tool_timeout" : "tool_return", current_[id],
                   -1, -1, -1, tool.tool_attempt);
        }, [&](const ToolAttempt& u, const ModelAttempt& m) {
            return steps_ ? steps_->response(u,m) : 0;
        });
    }
    bool submit(PdEngine& pd, Time now) {
        const auto a = feedback_.submit(pd, now);
        if (!a) return false;
        if (auto* group = race(a->id)) group->dispatch(*a);
        if (steps_) steps_->bind(feedback_.workload(), *a);
        else pd.content(int(a->dispatch_id), a->tenant, a->model);
        const int physical = static_cast<int>(a->dispatch_id);
        current_[a->id] = physical;
        if (auto stop = stops_.extract(a->id); !stop.empty()) pd.cancel_at(physical, stop.mapped());
        return true;
    }
    const FlowArrival& input(int physical) const { return feedback_.workload().models().at(physical).input; }
    StableInputIds stable_ids() const { return feedback_.workload().stable_ids(); }
    void cancel_peers(PdEngine& pd, Time now) {
        for (auto& [latency, group] : controls_.races)
            group.request(now, latency, [&](int physical, Time due) {
                pd.cancel_at(physical, due);
                record(now, "cancel_request", physical);
                retired_by_peer_.push_back({now,due,group.first(),input(physical).id,physical});
            });
    }
    const std::vector<int>* eligible(int physical) const {
        if (controls_.eligible.empty()) return nullptr;
        const auto& a = input(physical);
        auto it = controls_.eligible.find({a.tenant, a.model});
        if (it == controls_.eligible.end()) throw std::invalid_argument("no P pool for tenant/model");
        return &it->second;
    }
    void assigned(int physical, const Decision& choice) {
        const auto& a = input(physical);
        dispatches_ << physical << ',' << a.id << ',' << a.attempt << ',' << a.task << ','
                    << a.arrival_ns << ',' << a.prompt << ',' << choice.proposed << ','
                    << choice.actual << ',' << choice.action << '\n';
        record(a.arrival_ns, "dispatch", physical, choice.actual);
    }
    void flush() {
        timeline_.flush();
        dispatches_.flush();
        if (steps_) steps_->flush();
    }
    void checkpoint(std::ostream& out) {
        flush();
        const auto& w = feedback_.workload();
        // The pending dispatch is the last model already submitted. The private
        // calendar may point at a sampled tool return; a public cut has no ETA.
        const auto now = w.models().back().input.arrival_ns;
        out << "workflow " << sequence_ << " -1\n";
        for (const auto& [serial, a] : commands_)
            out << "dma " << serial << ' ' << a.first << ' ' << a.second << '\n';
        for (const auto& m : w.models())
            out << "model " << m.input.dispatch_id << ' ' << m.input.id << ' ' << m.input.attempt << ' '
                << m.generated << ' ' << m.finish_ns << ' ' << outcome_name(m.result) << '\n';
        for (const auto& c : w.calls()) {
            out << "tool " << c.id << ' ' << c.attempt << ' ' << c.tool_attempt << ' ' << c.server << ' '
                << c.submit_ns << ' ';
            if (c.end_ns > now) {
                out << (c.start_ns <= now ? c.start_ns : -1) << " -1 -1 -1\n";
            } else {
                // A timeout reveals elapsed service, not the unserved demand.
                out << c.start_ns << ' ' << c.end_ns << ' ' << c.timeout << ' '
                    << (c.timeout ? -1 : c.requested_ns) << '\n';
            }
        }
    }
    void save(const std::filesystem::path& path, Time drained) {
        const auto& w = feedback_.workload();
        if (!stops_.empty()) throw std::logic_error("workflow cancellation target never dispatched");
        if (!commands_.empty() || !feedback_.drained()) throw std::logic_error("unresolved native workflow");
        timeline_.close();
        if (steps_) steps_->close(path);
        dispatches_.close();
        save_flow(path, w, controls_);
        if (!controls_.races.empty()) {
            auto races = output(path / "race.csv");
            races << "decision_ns,requested_ns,first_success,id,dispatch_id\n";
            for (auto r : retired_by_peer_)
                races << r.now << ',' << r.due << ',' << r.winner << ',' << r.id << ',' << r.physical << '\n';
            races.close();
        }
        if (controls_.waves)
            save_samples(path, controls_, controls_.waves->availability(w, controls_.cutoff, controls_.policy));
        auto summary = output(path / "flow_summary.csv");
        auto count = [&](Outcome outcome) {
            return std::count_if(w.results().begin(), w.results().end(),
                                 [=](const auto& r) { return r.result == outcome; });
        };
        summary << "nodes,dispatches,tools,success,skipped,flow_end_ns,drained_ns\n"
                << w.graph().size() << ',' << w.models().size() << ',' << w.calls().size()
                << ',' << count(Outcome::Success) << ',' << count(Outcome::Skipped)
                << ',' << w.flow_end_ns() << ',' << drained << '\n';
        summary.close();
    }
};
} // namespace sf21
