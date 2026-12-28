#pragma once

#include "calendar.hpp"
#include "plugin_state.hpp"
#include "router21.h"
#include "route_receipt.hpp"
#include "../flow/stable_ids.hpp"
#include "../fast/online_least.hpp"
#include "../../router20.h"
#include <algorithm>
#include <deque>
#include <limits>
#include <map>
#include <ostream>
#include <string>
#include <vector>

namespace sf21 {
using Time = std::int64_t;
using Callback = decltype(&sf_route20);
using PoolCallback = decltype(&sf_route21);

struct PolicyCall {
    Callback legacy;
    PoolCallback pool = nullptr;
    int tenant = -1, model = -1;
    std::ostream* view_log = nullptr;
    RouteReceipt* receipt = nullptr;
};

struct RouteOptions {
    LeastMode mode = LeastMode::Scan;
    int target_id = -1, target_p = -1, target_attempt = 0;
    Time period = 0, delay = 0;
    std::string policy = "builtin";
    bool first_dispatch_id = false;
};

// Library ownership stays outside copyable simulation state.
class Plugin {
    void* module_ = nullptr;
    decltype(&sf_route21_state) state_ = nullptr;
    int32_t bytes_ = 0;
public:
    Callback call = nullptr;
    PoolCallback pool = nullptr;
    decltype(&sf_route21_assigned) assigned = nullptr;
    explicit operator bool() const { return call || pool; }
    explicit Plugin(const std::string& policy);
    void reset();
    void transfer(int32_t op, std::vector<std::uint8_t>& image);
    ~Plugin();
    Plugin(const Plugin&) = delete;
    Plugin& operator=(const Plugin&) = delete;
};

struct Decision {
    int proposed, actual;
    const char* action;
    Time sample;
    int before;
};

inline void decision_header(std::ostream& out) {
    out << "dispatch_id,id,attempt,send_ns,sample_ns,proposed_instance,actual_instance,"
           "action,visible_prefix_pages,unfinished_before\n";
}

inline void decision_row(std::ostream& out, std::size_t dispatch, int id, int attempt,
                         Time send, const Decision& d) {
    out << dispatch << ',' << id << ',' << attempt << ',' << send << ',' << d.sample
        << ',' << d.proposed << ',' << d.actual << ',' << d.action << ",0," << d.before << '\n';
}

class Routing {
    struct Release { Time at; int p, count; };
    OnlineLeast visible_;
    std::vector<int> live_;
    std::vector<bool> draining_;
    std::deque<Release> pending_;
    Time period_, delay_;
    int target_id_, target_attempt_;
    Override rule_;
    std::int64_t ordinal_ = 0;
    std::uint64_t plugin_queries_ = 0;
    std::uint64_t view_cells_ = 0;
    bool first_dispatch_id_;
    std::map<int,int> aliases_;
    StableInputIds stable_;

    void report(Time sample) {
        while (!pending_.empty() && pending_.front().at <= sample) {
            const auto r = pending_.front();
            visible_.add(r.p, -r.count);
            pending_.pop_front();
        }
    }

public:
    Routing(int workers, const RouteOptions& opt)
        : visible_(workers, opt.mode), live_(workers), period_(opt.period), delay_(opt.delay),
          target_id_(opt.target_id), target_attempt_(opt.target_attempt),
          rule_(opt.target_id, opt.target_p, workers), first_dispatch_id_(opt.first_dispatch_id) {}

    int live(int p) const { return live_[p]; }
    void stable_input(StableInputIds ids) {
        if (ids.enabled() && first_dispatch_id_)
            throw std::invalid_argument("stable-input excludes --first-dispatch-id");
        stable_ = ids;
    }
    int plugin_id(int logical) const {
        return first_dispatch_id_ ? aliases_.at(logical) : stable_.key(logical);
    }
    void checkpoint(std::ostream& out) const {
        out << "routing " << ordinal_ << ' ' << period_ << ' ' << delay_ << '\n';
        for (auto [logical, first] : aliases_)
            out << "plugin_id " << logical << ' ' << first << '\n';
        for (int p = 0; p < static_cast<int>(live_.size()); ++p)
            out << "worker " << p << ' ' << live_[p] << ' ' << visible_.load(p) << ' '
                << (!draining_.empty() && draining_[p]) << '\n';
        for (auto r : pending_) out << "report " << r.at << ' ' << r.p << ' ' << r.count << '\n';
        counters(out);
    }
    void drain(int p) {
        if (draining_.empty()) draining_.resize(live_.size());
        if (draining_[p]) throw std::invalid_argument("P already draining");
        draining_[p] = true;
    }
    void verify_override() const { rule_.verify(); }
    void disable_override() {
        rule_ = Override(-1, -1, static_cast<int>(live_.size()));
        target_id_ = -1;
    }
    void enable_override(const RouteOptions& opt) {
        rule_ = Override(opt.target_id, opt.target_p, static_cast<int>(live_.size()));
        target_id_ = opt.target_id;
        target_attempt_ = opt.target_attempt;
    }
    void counters(std::ostream& out) const {
        const auto& w = visible_.work();
        out << "queries,updates,same_snapshot,known_min,scan_cells,cursor_cells,root_reads,"
               "indexed_updates,visited,changed,builds,drops,filtered_queries,mask_checks,plugin_queries,view_cells,masked_updates\n"
            << w.queries << ',' << w.updates << ',' << w.same_snapshot << ',' << w.known_min << ','
            << w.scan_cells << ',' << w.cursor_cells << ',' << w.root_reads << ',' << w.indexed_updates
            << ',' << w.visited << ',' << w.changed << ',' << w.builds << ',' << w.drops << ','
            << w.filtered_queries << ',' << w.mask_checks << ',' << plugin_queries_ << ','
            << view_cells_ << ',' << w.masked_updates << '\n';
    }
    void release(Time now, int p, int count = 1) {
        if (count <= 0 || count > live_[p]) throw std::logic_error("unexpected P release");
        live_[p] -= count;
        if (period_ || delay_) pending_.push_back({now, p, count});
        else visible_.add(p, -count);
    }

    // Dispatches are local. Only releases wait for a report. P has no prefix cache.
    Decision choose(int id, int attempt, Time send, int prompt, PolicyCall plugin,
                    std::ostream* log, int fixed = -1, const std::vector<int>* eligible = nullptr) {
        if (ordinal_ > INT32_MAX) throw std::overflow_error("SFRoute20 dispatch_id overflow");
        const auto dispatch = static_cast<int>(ordinal_++);
        Time sample = std::max<Time>(0, send - delay_);
        if (period_) sample -= sample % period_;
        report(sample);
        int proposed;
        if (plugin.pool) {
            std::vector<SFWorker21> workers;
            auto offer = [&](int p) {
                if (!draining_.empty() && draining_[p]) return;
                const auto load = visible_.load(p);
                workers.push_back({load,p});
                *plugin.view_log << dispatch << ',' << plugin.tenant << ',' << plugin.model << ','
                                 << p << ',' << load << '\n';
            };
            if (eligible) for (int p : *eligible) offer(p);
            else for (int p = 0; p < static_cast<int>(live_.size()); ++p) offer(p);
            if (workers.empty()) throw std::invalid_argument("no accepting P in routing pool");
            ++plugin_queries_;
            view_cells_ += workers.size();
            if (first_dispatch_id_) aliases_.try_emplace(id, dispatch);
            const SFRoute21 view{send, sample, dispatch, plugin_id(id), attempt, prompt, plugin.tenant,
                                 plugin.model, static_cast<int>(workers.size()), workers.data()};
            if (plugin.receipt) plugin.receipt->proposing(view);
            proposed = plugin.pool(&view);
            if (std::none_of(workers.begin(), workers.end(), [=](auto w){ return w.worker == proposed; }))
                throw std::invalid_argument("sf_route21 returned worker outside offered pool for ID " + std::to_string(id));
        } else if (plugin.legacy) {
            ++plugin_queries_;
            std::vector<SFWorker20> workers(live_.size());
            view_cells_ += workers.size();
            for (std::size_t p = 0; p < workers.size(); ++p)
                workers[p] = {visible_.load(static_cast<int>(p)), 0};
            const SFRoute20 view{send, sample, dispatch, id, attempt, prompt,
                                 static_cast<int>(workers.size()), workers.data()};
            proposed = plugin.legacy(&view);
        } else proposed = visible_.choose_accepting(draining_, eligible);

        // Match a logical request only on the selected attempt. Validate every proposal,
        // including one that is about to be replaced.
        if (proposed < 0 || proposed >= static_cast<int>(live_.size()))
            throw std::invalid_argument("invalid router worker for ID " + std::to_string(id));
        const bool selected = attempt == target_attempt_;
        int actual = selected ? rule_.apply(id, proposed) : proposed;
        if (fixed >= 0) actual = fixed;
        if (!draining_.empty() && draining_[actual]) throw std::invalid_argument("cannot assign a draining P");
        if (eligible && std::find(eligible->begin(), eligible->end(), actual) == eligible->end())
            throw std::invalid_argument("worker outside tenant/model pool");
        const char* action = fixed >= 0 ? "fixed" : id == target_id_ && selected ? "override" : "policy";
        const Decision result{proposed, actual, action, sample, visible_.load(actual)};
        if (log) decision_row(*log, dispatch, id, attempt, send, result);
        visible_.add(actual, 1);
        ++live_[actual];
        return result;
    }

    void verify() {
        rule_.verify();
        report(std::numeric_limits<Time>::max()); // bookkeeping only, no later decision
        for (int p = 0; p < static_cast<int>(live_.size()); ++p)
            if (live_[p] || visible_.load(p)) throw std::logic_error("unreleased source");
    }
};
} // namespace sf21
