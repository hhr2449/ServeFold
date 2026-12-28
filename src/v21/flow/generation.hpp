#pragma once

#include "workload.hpp"
#include "../cost/model.hpp"
#include <deque>
#include <optional>

namespace sf21 {

struct GenerationPolicy {
    int width = 0, fixed_accept = 0; // Zero width is ordinary one-token decode.
    FlowTime draft_token_ns = 0;
    int stop_ppm = 0;
    FlowTime cancel_after_ns = -1; // Cooperative, from first D service, -1 disables.
};

enum class StopReason { More, Limit, Eos, Cancelled, Capacity };

struct GenerationRound {
    std::size_t dispatch_id;
    int id, attempt, worker, index, before;
    FlowTime start_ns;
    int drafted = 0, verified = 0, accepted = 0, corrected = 0, emitted = 0;
    int rolled_back = 0, unused_slots = 0, final_release = 0;
    FlowTime draft_ns = 0, verify_ns = 0, end_ns = -1;
    StopReason stop = StopReason::More;
};

struct GenerationEnd {
    FlowTime start_ns, first_ns;
    int generated;
    Outcome result;
};

// A single active sequence per D. The generation KV arena is separate from the
// prompt pages held by Fabric. No future D service or completion is prebooked.
class Generation {
    struct Job {
        FlowArrival input;
        int limit;
        int produced = 0, rounds = 0;
        FlowTime start = -1, first = -1;
        std::size_t row = 0;
    };
    std::vector<std::deque<Job>> lanes_;
    std::vector<GenerationPolicy> policy_;
    Cost price_;
    int slots_;
    std::uint64_t seed_;
    std::vector<GenerationRound> rounds_;

    void launch(Calendar& events, int d) {
        auto& job = lanes_[d].front();
        const auto& a = job.input;
        const auto& p = policy_.at(a.id);
        const auto now = events.now();
        if (job.start < 0) job.start = now;
        job.row = rounds_.size();
        auto& r = rounds_.emplace_back(GenerationRound{
            a.dispatch_id, a.id, a.attempt, d, job.rounds++, job.produced, now});
        if (p.width) {
            r.drafted = std::min({p.width, job.limit - job.produced, slots_ - job.produced});
            r.draft_ns = Cost(1, p.draft_token_ns).decode(r.drafted);
        } else {
            r.verify_ns = price_.decode(1);
        }
        events.push({flow_after(now, r.draft_ns + r.verify_ns), Phase::Finish, a.id, d});
    }

public:
    Generation(int decoders, int kv_slots, Cost target, std::vector<GenerationPolicy> policy,
               std::uint64_t seed = 0)
        : policy_(std::move(policy)), price_(target), slots_(kv_slots), seed_(seed) {
        if (decoders <= 0 || slots_ <= 0) throw std::invalid_argument("invalid generation capacity");
        lanes_.resize(decoders);
        for (const auto& p : policy_) {
            if (p.width < 0 || p.fixed_accept < 0 || p.fixed_accept > p.width ||
                (p.width ? p.draft_token_ns <= 0 : p.draft_token_ns != 0) ||
                p.stop_ppm < 0 || p.stop_ppm > 1000000 ||
                p.cancel_after_ns < -1 || p.cancel_after_ns == 0)
                throw std::invalid_argument("invalid generation policy");
        }
    }

    void deliver(Calendar& events, int d, FlowArrival input, int limit) {
        if (limit <= 0) throw std::invalid_argument("invalid output limit");
        auto& lane = lanes_.at(d);
        lane.push_back({input, limit});
        if (lane.size() == 1) launch(events, d);
    }

    // Call after Workload::handle. A null result still holds the prompt reservation.
    std::optional<GenerationEnd> finish(Calendar& events, int id, int d) {
        auto& lane = lanes_.at(d);
        if (lane.empty() || lane.front().input.id != id)
            throw std::logic_error("generation event does not match decoder head");
        auto& job = lane.front();
        const auto& p = policy_[id];
        auto& r = rounds_[job.row];
        const auto now = events.now();
        const bool cancelled = p.cancel_after_ns > 0 && now - job.start >= p.cancel_after_ns;
        if (!r.verify_ns && !cancelled) {
            r.verify_ns = price_.decode(r.drafted);
            events.push({flow_after(now, r.verify_ns), Phase::Finish, id, d});
            return std::nullopt;
        }

        r.end_ns = now;
        r.verified = r.verify_ns ? r.drafted : 0;
        if (cancelled) {
            r.stop = StopReason::Cancelled;
        } else {
            const int prefix = std::min(r.verified, p.fixed_accept);
            // A mismatch commits one target correction. No bonus after full acceptance.
            const int available = r.drafted ? prefix + (prefix < r.verified) : 1;
            while (r.emitted < available) {
                ++r.emitted;
                ++job.produced;
                if (job.first < 0) job.first = now;
                if (p.stop_ppm && std::uint64_t(flow_draw(seed_, id, r.attempt, job.produced, 0)) *
                                      1000000 < (std::uint64_t(p.stop_ppm) << 32)) {
                    r.stop = StopReason::Eos;
                    break;
                }
            }
            r.accepted = std::min(prefix, r.emitted);
            if (r.drafted) r.corrected = r.emitted - r.accepted;
            if (r.stop == StopReason::More) {
                if (job.produced == job.limit) r.stop = StopReason::Limit;
                else if (job.produced == slots_) r.stop = StopReason::Capacity;
            }
        }
        // A correction reuses the first rejected slot. Count a discarded token
        // and a returned slot separately, then free all committed KV on exit.
        r.rolled_back = r.drafted - r.accepted;
        r.unused_slots = std::max(1, r.drafted) - r.emitted;
        if (r.stop == StopReason::More) {
            launch(events, d);
            return std::nullopt;
        }
        r.final_release = job.produced;
        auto result = Outcome::Success;
        if (r.stop == StopReason::Cancelled) result = Outcome::Cancelled;
        if (r.stop == StopReason::Capacity) result = Outcome::ModelFailure;
        GenerationEnd done{job.start, job.first, job.produced, result};
        lane.pop_front();
        if (!lane.empty()) launch(events, d);
        return done;
    }

    const auto& rounds() const { return rounds_; }
    bool drained() const {
        return std::all_of(lanes_.begin(), lanes_.end(), [](const auto& q) { return q.empty(); });
    }
};

} // namespace sf21
