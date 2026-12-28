#pragma once
#include "routing.hpp"
#include "../cost/model.hpp"
#include <map>

namespace sf21 {

struct PoolPlan {
    enum class Kind { Warm, Budget, Drain };
    struct Change { Kind kind; Time at; int worker, value; };
    int width = 0, budget = 0, chunk = 0;
    std::vector<int> priority;
    std::vector<Change> changes;
};

// Synthetic P only. Keep the prefix of a preempted job. Changes never cut
// through a running grant. Lower priority numbers win, then dispatch order.
class Prefill {
    using Key = std::pair<int, std::size_t>;
    struct Job { int id, prompt, past; };
    struct Worker {
        int budget;
        bool warm = true, scheduled = false;
        Time drain = -1, retired = -1;
        std::map<Key, Job> queue;
        std::vector<Key> active;
        explicit Worker(int q) : budget(q) {}
    };
    struct Entry {
        Time start, end;
        int p, budget;
        Key key;
        Grant grant;
    };
    std::vector<Worker> workers_;
    std::vector<Entry> grants_;
    std::vector<PoolPlan::Change> changes_;
    std::vector<int> priority_;
    int width_, chunk_;

    void wake(Calendar& events, int p) {
        auto& w = workers_[p];
        if (!w.warm || !w.budget || w.queue.empty() || w.scheduled || !w.active.empty()) return;
        w.scheduled = true;
        events.push({events.now(), Phase::Schedule, launch_tag, p});
    }

public:
    static constexpr int launch_tag = -1, retire_tag = -2;
    Prefill(Calendar& events, int np, PoolPlan plan)
        : workers_(np, Worker(plan.budget)), changes_(std::move(plan.changes)),
          priority_(std::move(plan.priority)), width_(plan.width), chunk_(plan.chunk) {
        std::vector<Time> warm(np);
        for (auto c : changes_) {
            auto& w = workers_.at(c.worker);
            if (c.kind == PoolPlan::Kind::Warm) {
                if (c.at <= 0 || !w.warm) throw std::invalid_argument("invalid P startup");
                w.warm = false;
                warm[c.worker] = c.at;
            }
        }
        for (std::size_t i = 0; i < changes_.size(); ++i) {
            auto c = changes_[i];
            if (c.at < 0 || c.value < 0 || (c.kind == PoolPlan::Kind::Drain && c.at < warm[c.worker]))
                throw std::invalid_argument("invalid P control");
            events.push({c.at, Phase::Control, static_cast<int>(i), c.worker});
        }
    }

    void control(Calendar& events, Routing& router, int index) {
        const auto c = changes_[index];
        auto& w = workers_[c.worker];
        if (c.kind == PoolPlan::Kind::Warm) w.warm = true;
        else if (c.kind == PoolPlan::Kind::Budget) w.budget = c.value;
        else {
            router.drain(c.worker);
            w.drain = c.at;
            if (!router.live(c.worker)) w.retired = c.at;
        }
        wake(events, c.worker);
    }
    void released(Time now, int p, int live) {
        auto& w = workers_[p];
        if (w.drain >= 0 && !live) w.retired = now;
    }
    void submit(Calendar& events, int p, std::size_t dispatch, int id, int prompt) {
        workers_[p].queue.emplace(Key{priority_[id], dispatch}, Job{id, prompt, 0});
        wake(events, p);
    }
    void launch(Calendar& events, const Cost& cost, int p) {
        auto& w = workers_[p];
        w.scheduled = false;
        if (!w.budget) return;
        int left = w.budget;
        std::vector<Grant> grants;
        for (auto& [key, job] : w.queue) {
            if (!left || static_cast<int>(grants.size()) == width_) break;
            const int k = std::min({chunk_, left, job.prompt - job.past});
            grants.push_back({job.id, k, job.past, 0});
            w.active.push_back(key);
            job.past += k;
            left -= k;
        }
        const auto end = cost_detail::add(events.now(), cost.round(Batch(grants)));
        for (std::size_t i = 0; i < grants.size(); ++i)
            grants_.push_back({events.now(), end, p, w.budget, w.active[i], grants[i]});
        events.push({end, Phase::Schedule, retire_tag, p});
    }

    template<class Ready>
    void retire(Calendar& events, int p, Ready ready) {
        auto& w = workers_[p];
        for (auto key : w.active) {
            auto it = w.queue.find(key);
            const auto& job = it->second;
            if (job.past == job.prompt) {
                ready(job.id);
                w.queue.erase(it);
            }
        }
        w.active.clear();
        wake(events, p);
    }
    void verify() const {
        for (const auto& w : workers_) {
            if (!w.queue.empty() && !w.budget) throw std::logic_error("P paused with queued work and no resume");
            if (!w.queue.empty() || !w.active.empty() || (w.drain >= 0 && w.retired < 0))
                throw std::logic_error("unfinished P drain");
        }
    }
    void save(std::ostream& grants, std::ostream& workers) const {
        grants << "start_ns,end_ns,p,budget,priority,dispatch_id,id,past,tokens\n";
        for (const auto& r : grants_)
            grants << r.start << ',' << r.end << ',' << r.p << ',' << r.budget << ',' << r.key.first
                   << ',' << r.key.second << ',' << r.grant.id << ',' << r.grant.past << ',' << r.grant.tokens << '\n';
        workers << "p,drain_ns,retired_ns\n";
        for (std::size_t i = 0; i < workers_.size(); ++i)
            workers << i << ',' << workers_[i].drain << ',' << workers_[i].retired << '\n';
    }
};
} // namespace sf21
