#pragma once
#include "workload.hpp"
#include <map>

namespace sf21 {

// First usable result wins the right to request cancellation. The workflow
// still selects among all actual successes and waits for physical retirement.
class CandidateRace {
    struct Member {
        int physical=-1;
        bool active=false, requested=false;
    };
    std::map<int,Member> members_;
    int first_=-1;
public:
    explicit CandidateRace(std::vector<int> ids) {
        for (int id:ids)
            if (id<0 || !members_.try_emplace(id).second)
                throw std::invalid_argument("invalid candidate group");
    }

    void dispatch(const FlowArrival& a) {
        auto i=members_.find(a.id);
        if (i==members_.end()) return;
        auto& m=i->second;
        if (m.active || a.dispatch_id>std::size_t(std::numeric_limits<int>::max()) ||
            int(a.dispatch_id)<=m.physical)
            throw std::logic_error("stale candidate dispatch");
        m={int(a.dispatch_id),true,false};
    }

    void retire(int id,int physical) {
        auto i=members_.find(id);
        if (i==members_.end()) return;
        auto& m=i->second;
        if (!m.active || m.physical!=physical)
            throw std::logic_error("stale candidate retirement");
        m.active=false;
    }

    // Feed the workflow's actual terminal result after the model/tool event.
    // A pending tool on a successful model is not a successful candidate.
    void observe(int id,Outcome result) {
        if (first_<0 && result==Outcome::Success && members_.contains(id)) first_=id;
    }

    // Run once after the full timestamp's releases and arrivals. This prevents
    // a simultaneous peer completion from being mistaken for a live dispatch.
    template<class Cancel>
    void request(FlowTime now,FlowTime latency,Cancel cancel) {
        if (latency<=0) throw std::invalid_argument("cancellation must be in the future");
        if (first_<0) return;
        for (auto& [id,m]:members_) {
            if (id==first_ || !m.active || m.requested) continue;
            cancel(m.physical,flow_after(now,latency));
            m.requested=true;
        }
    }
    int first() const { return first_; }
};

} // namespace sf21
