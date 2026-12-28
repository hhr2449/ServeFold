#pragma once

#include "execute.hpp"

namespace sf21 {

enum class RolloutMode { Barrier, Async };

struct RolloutMember {
    int group;       // In [0,n). Only mixed mode permits -1 for a non-sample.
    int policy = 0;  // Frozen generation policy version, independent of P placement.
};

struct SampleStatus {
    Outcome at_cutoff = Outcome::Pending;
    FlowTime wait_ns = 0;       // Time spent ready but held by peers up to cutoff.
    FlowTime released_ns = -1;  // Eligible for use, excluding downstream delay.
    bool effective = false;
    // Full-run bill, including failed attempts and work after cutoff.
    std::size_t attempts = 0;
    std::int64_t generated = 0;
    FlowTime tool_ns = 0;
};

struct SampleReport : SampleStatus {
    FlowTime prefill_ns = 0, decode_ns = 0;
};

// One slot per input ID, including skipped or unfinished samples. A downstream
// request names its own producer as primary parent in both arms.
class Rollouts {
    RolloutMode mode_;
    std::vector<RolloutMember> members_;
    std::vector<std::vector<int>> groups_;
    bool mixed_;

    // Only sample-to-sample primary edges wait for a wave. An ordinary
    // consumer can observe a single producer even if one of its peers fails.
    void mix(Flow& flow) const {
        for (const auto& m:members_) flow.sample_group_.push_back(m.group);
        if (mode_==RolloutMode::Async) return;
        flow.wave_children_.resize(groups_.size());
        for (const auto& peers:groups_) flow.wave_sizes_.push_back(int(peers.size()));
        for (int id=0;id<flow.size();++id) {
            int g=members_[id].group;
            if (g<0 || !flow.group_[id]) continue;
            auto& list=flow.children_[flow.group_[id]];
            std::erase_if(list,[&](int child) {
                return members_[child].group>=0 && flow.at(child).parent==id;
            });
        }
        std::vector<int> remaining;
        for (const auto& job:flow.requests_) {
            remaining.push_back(flow.parents(job.id));
            if (job.parent<0 || members_[job.id].group<0) continue;
            int g=members_[job.parent].group;
            if (g>=0) flow.wave_children_[g].push_back(job.id);
        }
        // The input DAG can acquire a cycle through a peer or through an Agent.
        auto left=flow.wave_sizes_;
        auto ready=flow.roots_;
        auto release=[&](const auto& children) {
            for (int child:children)
                if (!--remaining[child]) ready.push_back(child);
        };
        for (std::size_t i=0;i<ready.size();++i) {
            int id=ready[i], g=members_[id].group;
            release(flow.children(id));
            if (g>=0 && !--left[g]) release(flow.wave_children_[g]);
        }
        if (ready.size()!=members_.size()) throw std::invalid_argument("cycle through mixed wave");
    }

public:
    Rollouts(RolloutMode mode, std::vector<RolloutMember> members,bool mixed=false)
        : mode_(mode), members_(std::move(members)), groups_(members_.size()), mixed_(mixed) {
        if (members_.size() > std::numeric_limits<int>::max())
            throw std::length_error("too many samples");
        for (int id = 0; id < static_cast<int>(members_.size()); ++id) {
            const auto [group, policy] = members_[id];
            if (mixed_ && group==-1) continue;
            if (group < 0 || group >= static_cast<int>(groups_.size()) || policy < 0)
                throw std::invalid_argument("invalid group or policy version");
            groups_[group].push_back(id);
        }
        if (mixed_ && std::none_of(members_.begin(),members_.end(),[](auto m){return m.group>=0;}))
            throw std::invalid_argument("mixed waves require at least one sample");
    }

    Flow graph(std::vector<Request> jobs,std::vector<Dependency> edges={}) const {
        if (jobs.size() != members_.size())
            throw std::invalid_argument("expected one rollout slot per request");
        if (!mixed_ && !edges.empty()) throw std::invalid_argument("waves generates its own extra edges");
        for (auto e:edges)
            if (e.child>=0 && e.child<int(members_.size()) && members_[e.child].group>=0)
                throw std::invalid_argument("mixed extra edges require an Agent consumer");
        Flow flow(std::move(jobs),std::move(edges));
        flow.rollout_ = true;
        for (const auto& r : flow.requests_) {
            if (r.parent == -1) continue;
            if (members_[r.id].group>=0 && members_[r.parent].group == members_[r.id].group)
                throw std::invalid_argument("sample depends on its own wave");
        }
        if (mixed_) {
            mix(flow);
            return flow;
        }
        if (mode_ == RolloutMode::Async) return flow;

        // A k-member wave with m consumers stores one m-element list. Populate
        // it in input order, matching the last producer's explicit adjacency.
        flow.children_.clear();
        flow.children_.resize(1);
        flow.wave_sizes_.push_back(0);
        flow.group_.assign(members_.size(), 0);
        flow.degree_.resize(members_.size());
        for (const auto& r : flow.requests_) {
            if (r.parent == -1) continue;
            int slot = flow.group_[r.parent];
            if (!slot) {
                const auto& peers = groups_[members_[r.parent].group];
                slot = static_cast<int>(flow.children_.size());
                flow.children_.emplace_back();
                flow.wave_sizes_.push_back(static_cast<int>(peers.size()));
                for (int peer : peers) flow.group_[peer] = slot;
            }
            flow.children_[slot].push_back(r.id);
            flow.degree_[r.id] = flow.wave_sizes_[slot];
        }

        // The primary forest can be acyclic while two waves wait for each other.
        auto left = flow.wave_sizes_;
        // Each non-root belongs to exactly one successor list, released once.
        std::vector<int> ready;
        ready.reserve(members_.size());
        for (int root : flow.roots_) ready.push_back(root);
        for (std::size_t i = 0; i < ready.size(); ++i) {
            const int slot = flow.group_[ready[i]];
            if (!slot || --left[slot]) continue;
            for (int child : flow.children_[slot]) ready.push_back(child);
        }
        if (ready.size() != members_.size())
            throw std::invalid_argument("cycle through rollout barriers");
        return flow;
    }

    const auto& members() const { return members_; }

private:
    template<class Sample>
    std::vector<Sample> tally(const Workload& work, FlowTime cutoff, int policy) const {
        if (cutoff < 0 || policy < 0 || work.base_count() != int(members_.size()) ||
            !work.drained() || !work.graph().rollout_)
            throw std::invalid_argument("invalid rollout report inputs");
        std::vector<Sample> out(members_.size());
        for (const auto& group : groups_) {
            FlowTime barrier = 0;
            bool complete = true;
            for (int id : group) {
                const auto& r = work.results()[id];
                barrier = std::max(barrier, r.end_ns);
                if (r.end_ns <= cutoff) out[id].at_cutoff = r.result;
                complete &= out[id].at_cutoff == Outcome::Success;
            }
            for (int id : group) {
                auto& sample = out[id];
                if (sample.at_cutoff != Outcome::Success) continue;
                const auto end = work.results()[id].end_ns;
                if (mode_ == RolloutMode::Barrier) {
                    sample.wait_ns = std::min(cutoff, barrier) - end;
                    if (!complete) continue;
                    sample.released_ns = barrier;
                } else {
                    sample.released_ns = end;
                }
                sample.effective = members_[id].policy == policy;
            }
        }
        for (const auto& attempt : work.models()) {
            if (!is_sample(attempt.input.id)) continue;
            auto& sample = out[attempt.input.id];
            ++sample.attempts;
            sample.generated = flow_after(sample.generated, attempt.generated);
        }
        for (const auto& call : work.calls()) {
            if (!is_sample(call.id)) continue;
            auto& sample = out[call.id];
            sample.tool_ns = flow_after(sample.tool_ns, call.service_ns());
        }
        return out;
    }

public:
    bool is_sample(int id) const {
        return id>=0 && id<int(members_.size()) && members_[id].group>=0;
    }
    // No assumed split of a native batch's elapsed time across its grants.
    std::vector<SampleStatus> availability(const Workload& work, FlowTime cutoff, int policy) const {
        return tally<SampleStatus>(work, cutoff, policy);
    }

    std::vector<SampleReport> report(const Workload& work, const std::vector<FlowPlacement>& rows,
                                     FlowTime cutoff, int policy) const {
        if (rows.size() != work.models().size())
            throw std::invalid_argument("expected one charge per dispatch");
        auto out = tally<SampleReport>(work, cutoff, policy);
        for (const auto& attempt : work.models()) {
            if (!is_sample(attempt.input.id)) continue;
            auto& sample = out[attempt.input.id];
            const auto& bill = rows[attempt.input.dispatch_id];
            sample.prefill_ns = flow_after(sample.prefill_ns, bill.prefill_ns);
            sample.decode_ns = flow_after(sample.decode_ns, bill.decode_ns);
        }
        return out;
    }
};

} // namespace sf21
