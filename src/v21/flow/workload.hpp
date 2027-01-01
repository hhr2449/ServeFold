#pragma once

#include "flow.hpp"
#include "stable_ids.hpp"
#include "../core/calendar.hpp"
#include <functional>
#include <map>

namespace sf21 {

using FlowTime = std::int64_t;

// Stream 0 uses the committed token position, stream 1 the tool attempt.
// Neither dispatch order nor the number of draws on other paths enters the key.
inline std::uint32_t flow_draw(std::uint64_t seed, int id, int attempt, int position,
                               std::uint32_t stream) {
    auto mix = [](std::uint64_t x) {
        x += 0x9e3779b97f4a7c15ULL;
        x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
        x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
        return x ^ (x >> 31);
    };
    const auto key = (std::uint64_t(id) << 32) | std::uint32_t(attempt);
    const auto counter = (std::uint64_t(stream) << 32) | std::uint32_t(position);
    return static_cast<std::uint32_t>(mix(mix(seed ^ key) ^ counter) >> 32);
}

inline FlowTime flow_after(FlowTime now, FlowTime delay) {
    if (delay < 0 || now < 0) throw std::invalid_argument("negative flow time");
    if (delay > std::numeric_limits<FlowTime>::max() - now)
        throw std::overflow_error("flow time overflow");
    return now + delay;
}

enum class Outcome { Pending, Success, ModelFailure, ModelTimeout, ToolTimeout, Cancelled, Skipped };

struct ToolStep {
    int server;
    FlowTime duration_ns;
    FlowTime timeout_ns = -1; // From submission, including queueing. -1 disables.
    FlowTime backoff_ns = 0;  // Before this retry, never reserves the server.
};

struct FlowRule {
    int task = -1; // Defaults to the input ID. Several requests may serve one task.
    int tenant = 0, model = 0;
    Outcome when = Outcome::Success; // Primary parent. Other parents must succeed.
    int retries = 0;
    FlowTime model_timeout_ns = -1, backoff_ns = 0;
    std::vector<ToolStep> tool; // Try the next entry only after a timeout.
    bool best_of = false; // Wait for all candidates, then select among successes.
    int score = 0;        // Synthetic quality label read only after successful completion.
};

struct FollowUp {
    int parent;
    FlowTime delay_ns;
    int new_tokens, output_limit, model;
    int if_shorter_than = 0; // Zero always continues after success.
};

// The complete model-side input to an online selector. No Request or graph handle.
struct FlowArrival {
    int id, task, attempt;
    std::size_t dispatch_id;
    FlowTime arrival_ns;
    int prompt, tenant, model;
};

struct ModelAttempt {
    FlowArrival input;
    FlowTime finish_ns = -1;
    Outcome result = Outcome::Pending;
    int generated = 0;
};

struct ToolAttempt {
    int id, attempt, tool_attempt, server;
    FlowTime submit_ns, start_ns, end_ns;
    bool timeout;
    FlowTime requested_ns; // Sampled demand before queueing and timeout clipping.
    int response_tokens = 0; // Bound only on a successful return.
    FlowTime wait_ns() const { return (start_ns < 0 ? end_ns : start_ns) - submit_ns; }
    FlowTime service_ns() const { return start_ns < 0 ? 0 : end_ns - start_ns; }
};

struct FlowResult {
    Outcome result = Outcome::Pending;
    FlowTime arrival_ns = -1, end_ns = -1;
    int last_parent = -1;
    int winner = -1;
    FlowTime created_ns = -1;
    int history_tokens = 0;
};

class Workload {
    // Private tags in C's Finish phase. Real decoder workers are nonnegative.
    static constexpr int tool_return = -2, tool_retry = -3;
    struct State {
        int remaining = 0, attempt = 0, tool_attempt = 0;
        bool blocked = false;
        std::size_t dispatch = 0, call = 0;
    };
    struct Barrier {
        int left;
        bool failed = false;
    };
    Flow graph_;
    std::vector<FlowRule> rules_;
    int base_count_;
    StableInputIds stable_;
    std::vector<FollowUp> turns_;
    std::vector<State> state_;
    std::vector<Barrier> barriers_;
    std::vector<FlowTime> tails_;
    std::vector<FlowResult> results_;
    std::vector<ModelAttempt> models_;
    std::vector<ToolAttempt> calls_;
    std::map<std::pair<int,int>,FlowTime> lags_;
    std::vector<FlowTime> ready_;
    std::uint64_t tool_seed_ = 0;
    std::uint32_t extra_ns_ = 0;
    int resolved_ = 0;
    FlowTime end_ = 0;

    bool better(int id, int winner) const {
        if (winner < 0) return true;
        if (rules_[id].score != rules_[winner].score)
            return rules_[id].score > rules_[winner].score;
        if (results_[id].end_ns != results_[winner].end_ns)
            return results_[id].end_ns < results_[winner].end_ns;
        return id < winner;
    }

    bool create_turn(int id, int parent, FlowTime now) {
        const int produced = models_[state_[parent].dispatch].generated;
        if (id >= base_count_) {
            const int threshold = turns_[id - base_count_].if_shorter_than;
            if (threshold && produced >= threshold) return false;
        }
        const int response = rules_[parent].tool.empty() ? 0 :
            calls_[state_[parent].call].response_tokens;
        const auto history = FlowTime(graph_.at(parent).prompt) + produced + response;
        auto& job = graph_.requests_[id];
        if (history + job.prompt > std::numeric_limits<int>::max())
            throw std::overflow_error("conversation exceeds token range");
        results_[id].created_ns = now;
        results_[id].history_tokens = static_cast<int>(history);
        job.prompt += static_cast<int>(history);
        return true;
    }

    void release(Calendar& events,FlowTime now,int id,Outcome result,
                 const std::vector<int>& children,std::vector<int>& pending) {
        for (int child : children) {
            const auto& job = graph_.at(child);
            auto& s = state_[child];
            auto& child_result = results_[child];
            if (rules_[child].best_of) {
                if (result == Outcome::Success && better(id, child_result.winner))
                    child_result.winner = id;
            } else {
                const auto required = job.parent == id ? rules_[child].when : Outcome::Success;
                s.blocked |= result != required;
            }
            // Each producer starts its own delay on completion. The last
            // physical parent need not impose the largest release bound.
            if (!lags_.empty()) {
                auto it=lags_.find({id,child});
                if (it!=lags_.end())
                    ready_[child]=std::max(ready_[child],flow_after(now,it->second));
            }
            if (--s.remaining != 0) continue;
            child_result.last_parent = id;
            if (rules_[child].best_of) {
                s.blocked = child_result.winner < 0;
                if (!s.blocked) create_turn(child, child_result.winner, now);
            } else if (!s.blocked && child >= base_count_) {
                s.blocked = !create_turn(child, job.parent, now);
            }
            if (s.blocked) pending.push_back(child);
            else {
                const auto ready=ready_.empty() ? now : std::max(now,ready_[child]);
                events.push({flow_after(ready,job.delay_ns), Phase::Arrival, child, -1});
            }
        }
    }

    void resolve(Calendar& events, FlowTime now, int id, Outcome result) {
        end_ = now;
        // A missing signal resolves an edge but contributes neither delay nor a request.
        std::vector<int> pending;
        for (;;) {
            auto& row = results_[id];
            if (row.result != Outcome::Pending) throw std::logic_error("duplicate flow result");
            row.result = result;
            row.end_ns = now;
            ++resolved_;
            int slot = graph_.group_[id];
            if (slot && !barriers_.empty() && graph_.sample_group_.empty()) {
                auto& barrier = barriers_[slot];
                barrier.failed |= result != Outcome::Success;
                if (--barrier.left) slot = 0; // Empty list until the final peer.
                if (barrier.failed) result = Outcome::Skipped;
            }
            release(events,now,id,result,graph_.children_[slot],pending);
            if (!graph_.wave_children_.empty()) {
                const int g=graph_.sample_group_[id];
                if (g>=0) {
                    auto& wave=barriers_[g];
                    wave.failed |= result!=Outcome::Success;
                    if (!--wave.left)
                        release(events,now,id,wave.failed?Outcome::Skipped:Outcome::Success,
                                graph_.wave_children_[g],pending);
                }
            }
            if (pending.empty()) break;
            id = pending.back();
            pending.pop_back();
            result = Outcome::Skipped;
        }
    }

    void submit(Calendar& events, FlowTime now, int id) {
        auto& s = state_[id];
        const auto& step = rules_[id].tool[s.tool_attempt];
        auto& tail = tails_[step.server];
        const auto start = std::max(now, tail), wait = start - now;
        auto duration = step.duration_ns;
        if (extra_ns_) {
            const auto u = flow_draw(tool_seed_, stable_.key(id), s.attempt, s.tool_attempt, 1);
            duration = flow_after(duration, (u * (std::uint64_t(extra_ns_) + 1)) >> 32);
        }
        // Compare durations before adding. A clipped call need not fit at full length.
        const auto limit = step.timeout_ns;
        const bool timeout = limit >= 0 && (wait >= limit || duration > limit - wait);
        const auto end = timeout ? flow_after(now, limit) : flow_after(start, duration);
        if (end > start) tail = end;
        s.call = calls_.size();
        calls_.push_back({id, s.attempt, s.tool_attempt, step.server, now,
                          end > start ? start : -1, end, timeout, duration});
        events.push({end, Phase::Finish, id, tool_return});
    }

public:
    explicit Workload(Flow graph, std::vector<FlowRule> rules = {}, int servers = 0,
                      std::vector<FollowUp> turns = {})
        : graph_(std::move(graph)), rules_(std::move(rules)), base_count_(graph_.size()),
          turns_(std::move(turns)) {
        if (servers < 0) throw std::invalid_argument("negative tool server count");
        tails_.resize(servers);
        if (rules_.empty()) rules_.resize(base_count_);
        if (rules_.size() != static_cast<std::size_t>(base_count_))
            throw std::invalid_argument("expected one rule per input ID");
        // The sample denominator and release rule must agree with Rollouts::report.
        const bool mixed=!graph_.sample_group_.empty();
        if (graph_.rollout_) {
            if (!mixed && !turns_.empty())
                throw std::invalid_argument("rollout membership must include every request");
            for (int id=0;id<base_count_;++id) {
                if (mixed && graph_.sample_group_[id]<0) continue;
                const auto& r=rules_[id];
                if (r.when != Outcome::Success || r.best_of)
                    throw std::invalid_argument("rollout successors require successful producers");
            }
        }
        if (turns_.size() > static_cast<std::size_t>(std::numeric_limits<int>::max() - base_count_))
            throw std::length_error("too many conversation turns");
        for (const auto& t : turns_) {
            const int id = graph_.size();
            if (t.parent < 0 || t.parent >= id || t.delay_ns < 0 || t.new_tokens <= 0 ||
                t.output_limit <= 0 || t.model < 0 || t.if_shorter_than < 0)
                throw std::invalid_argument("invalid conversation turn");
            graph_.reserve_turn({id, t.parent, t.delay_ns, t.new_tokens, t.output_limit});
            FlowRule next;
            const auto& parent = rules_[t.parent];
            next.task = parent.task == -1 ? t.parent : parent.task;
            next.tenant = parent.tenant;
            next.model = t.model;
            rules_.push_back(std::move(next));
        }
        state_.resize(graph_.size());
        results_.resize(graph_.size());
        for (int count : graph_.wave_sizes_) barriers_.push_back({count});
        for (int id = 0; id < graph_.size(); ++id) {
            state_[id].remaining = (barriers_.empty() || mixed) ? graph_.parents(id) : graph_.at(id).parent != -1;
            auto& r = rules_[id];
            if (r.task == -1) r.task = id;
            if (r.task < 0 || r.tenant < 0 || r.model < 0 || r.retries < 0 ||
                r.model_timeout_ns < -1 || r.backoff_ns < 0 ||
                r.when == Outcome::Pending || r.when == Outcome::Skipped ||
                (r.best_of && (r.when != Outcome::Success || !state_[id].remaining)) ||
                (graph_.at(id).parent == -1 && r.when != Outcome::Success))
                throw std::invalid_argument("invalid flow rule for request " + std::to_string(id));
            if (r.tool.size() > std::numeric_limits<int>::max())
                throw std::length_error("too many tool attempts");
            for (const auto& t : r.tool)
                if (t.server < 0 || t.server >= servers || t.duration_ns <= 0 ||
                    t.timeout_ns < -1 || t.backoff_ns < 0)
                    throw std::invalid_argument("invalid tool plan for request " + std::to_string(id));
            if (!r.tool.empty() && r.tool.front().backoff_ns != 0)
                throw std::invalid_argument("initial tool submission must be immediate");
            if (!graph_.rollout_ || mixed)
                for (int child : graph_.children(id))
                    if (rules_[child].best_of && rules_[child].tenant != r.tenant)
                        throw std::invalid_argument("best-of candidates must share the consumer tenant");
        }
    }

    void edge_lag(int parent,int child,FlowTime lag) {
        if (graph_.rollout_ || lag<0 || !models_.empty())
            throw std::invalid_argument("lag requires a nonnegative delay on an ordinary workflow edge");
        const auto& children=graph_.children(parent);
        if (std::find(children.begin(),children.end(),child)==children.end() ||
            !lags_.emplace(std::pair{parent,child},lag).second)
            throw std::invalid_argument("unknown or repeated lag edge");
        if (ready_.empty()) ready_.resize(graph_.size());
    }
    const auto& edge_lags() const { return lags_; }

    // An absolute child bound participates in the max over producers.
    // The legacy relative delay, if any, still follows that barrier.
    void child_floor(int id, FlowTime at) {
        if (at < 0 || !models_.empty() || graph_.at(id).parent < 0)
            throw std::invalid_argument("invalid child floor");
        if (ready_.empty()) ready_.resize(graph_.size());
        ready_[id] = std::max(ready_[id], at);
    }

    // Optional uniform extra demand in [0, max_extra_ns] with integer ns resolution.
    void tool_jitter(std::uint64_t seed, std::uint32_t max_extra_ns) {
        if (!models_.empty()) throw std::logic_error("configure tool jitter before dispatch");
        tool_seed_ = seed;
        extra_ns_ = max_extra_ns;
    }

    void begin(Calendar& events) const {
        for (int id : graph_.roots())
            events.push({graph_.at(id).delay_ns, Phase::Arrival, id, -1});
    }

    FlowArrival dispatch(int id, FlowTime now) {
        auto& s = state_.at(id);
        auto& row = results_[id];
        if (s.remaining || row.result != Outcome::Pending)
            throw std::logic_error("unreleased request");
        if (!s.attempt) row.arrival_ns = now;
        const auto& rule = rules_[id];
        s.dispatch = models_.size();
        FlowArrival input{id, rule.task, s.attempt, s.dispatch, now,
                          graph_.at(id).prompt, rule.tenant, rule.model};
        models_.push_back({input});
        return input;
    }

    // Call only after physical release. Model timeouts are non-preemptive.
    void finish(Calendar& events, int id, int generated, Outcome result = Outcome::Success) {
        finish_at(events, events.now(), id, generated, result);
    }

    // Native PD may retire work while the G calendar is empty or still at the
    // previous timestamp. Retire in the source's order before same-time tool events.
    void finish_at(Calendar& events, FlowTime now, int id, int generated,
                   Outcome result = Outcome::Success) {
        if (now < events.now() || now < end_ ||
            (!events.empty() && events.peek().time_ns < now))
            throw std::logic_error("physical finish crossed a flow event");
        auto& s = state_.at(id);
        auto& record = models_.at(s.dispatch);
        const auto& rule = rules_[id];
        if (record.input.id != id || record.input.attempt != s.attempt ||
            record.result != Outcome::Pending || now < record.input.arrival_ns)
            throw std::logic_error("unexpected model finish");
        if (generated < 0 || generated > graph_.at(id).output ||
            (result != Outcome::Success && result != Outcome::ModelFailure &&
             result != Outcome::Cancelled))
            throw std::invalid_argument("invalid model result");
        if (result != Outcome::Cancelled && rule.model_timeout_ns >= 0 &&
            now - record.input.arrival_ns > rule.model_timeout_ns)
            result = Outcome::ModelTimeout;
        record.finish_ns = now;
        record.generated = generated;
        record.result = result;
        if ((result == Outcome::ModelFailure || result == Outcome::ModelTimeout) &&
            s.attempt < rule.retries) {
            ++s.attempt;
            events.push({flow_after(now, rule.backoff_ns), Phase::Arrival, id, -1});
        } else if (result == Outcome::Success && !rule.tool.empty()) {
            submit(events, now, id);
        } else {
            resolve(events, now, id, result);
        }
    }

    // Materialize the response only at a successful tool return, before releasing
    // any child. Timeouts and retry submissions have no visible response.
    using ToolReply = std::function<int(const ToolAttempt&,const ModelAttempt&)>;
    bool handle(Calendar& events, const Event& e, const ToolReply& reply = {}) {
        if (e.phase != Phase::Finish) return false;
        if (e.worker == tool_retry) {
            submit(events, e.time_ns, e.id);
            return true;
        }
        if (e.worker != tool_return) return false;
        auto& s = state_[e.id];
        const auto& plan = rules_[e.id].tool;
        auto& call = calls_[s.call];
        if (!call.timeout) {
            if (reply) {
                call.response_tokens = reply(call,models_[s.dispatch]);
                if (call.response_tokens < 0) throw std::invalid_argument("negative tool response length");
            }
            resolve(events, e.time_ns, e.id, Outcome::Success);
        } else if (++s.tool_attempt < static_cast<int>(plan.size())) {
            events.push({flow_after(e.time_ns, plan[s.tool_attempt].backoff_ns),
                         Phase::Finish, e.id, tool_retry});
        } else {
            resolve(events, e.time_ns, e.id, Outcome::ToolTimeout);
        }
        return true;
    }

    const Flow& graph() const { return graph_; }
    int base_count() const { return base_count_; }
    void stable_input(int seeds) {
        if (!models_.empty()) throw std::logic_error("set stable keys before dispatch");
        stable_ = StableInputIds(seeds, base_count_, graph_.size());
    }
    StableInputIds stable_ids() const { return stable_; }
    bool fixed_shapes() const {
        return turns_.empty() && std::none_of(rules_.begin(), rules_.end(),
                                             [](const FlowRule& r) { return r.best_of; });
    }
    const auto& results() const { return results_; }
    const auto& models() const { return models_; }
    const auto& calls() const { return calls_; }
    bool drained() const { return resolved_ == graph_.size(); }
    FlowTime flow_end_ns() const { return end_; }
};

} // namespace sf21
