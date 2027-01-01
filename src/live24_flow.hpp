#pragma once
#include "v21/core/scenario.hpp"
#include "v21/flow/pd_feedback.hpp"
#include <deque>
#include <unordered_map>
#include <unordered_set>
#if SF_RESIDENT24
#include "v21/fast/resident24.hpp"
#endif
#if SF_RESIDENT_ROWS24
#include "v21/fast/trace24.hpp"
#endif
#if SF_AFFINITY24
#include "v21/fast/affinity24.hpp"
#endif

namespace sf24 {
using Time = sf21::FlowTime;
struct Choice {
    int id, attempt, p, d;
    long long cancel_ns;
};

// Receiver state is distinct from physical ownership. A report received
// after admission cannot undo a physical eviction or a grant.
class ResidentView {
#if SF_RESIDENT24
    static_assert(SF_RESIDENT24 == 1 || SF_RESIDENT24 == 2);
    ResidentIndex24 seen_;
#else
    struct Change { Time time; int p, key; bool present; };
    std::deque<Change> pending_;
    std::vector<std::unordered_set<int>> seen_;
#endif
    std::ofstream events_, views_;
#if SF_RESIDENT_ROWS24
    Rows24 event_rows_{events_}, view_rows_{views_};
#endif
public:
#if SF_RESIDENT24
    explicit ResidentView(int workers, bool detail) : seen_(workers, SF_RESIDENT24 == 2) {
#else
    explicit ResidentView(int workers, bool detail) : seen_(workers) {
#endif
        if (!detail) return;
        events_ = sf21::output("resident_events.csv");
        views_ = sf21::output("resident.csv");
        events_ << "time_ns,p,owner_dispatch_id,page_index,present\n";
        views_ << "dispatch_id,p,resident_pages\n";
    }
    void change(Time now, int p, int owner, int page, int key, bool present) {
        if (events_.is_open()) {
#if SF_RESIDENT_ROWS24
            event_rows_.ints(now,p,owner,page,present);
#else
            events_ << now << ',' << p << ',' << owner << ',' << page << ',' << present << '\n';
#endif
        }
#if SF_RESIDENT24
        seen_.change(now,p,key,present);
#else
        pending_.push_back({now,p,key,present});
#endif
    }
    void deliver(Time cutoff) {
#if SF_RESIDENT24
        seen_.deliver(cutoff);
#else
        while (!pending_.empty() && pending_.front().time <= cutoff) {
            const auto& e = pending_.front();
            if (e.present) seen_[e.p].insert(e.key);
            else seen_[e.p].erase(e.key);
            pending_.pop_front();
        }
#endif
    }
    int depth(int p, const sf21::FlowArrival& a, const std::vector<int>& keys) {
        const int limit = std::min(int(keys.size()), (a.prompt - 1) / 16);
#if SF_RESIDENT24
        const int n = seen_.depth(p,keys,limit);
#else
        int n = 0;
        while (n < limit && seen_[p].contains(keys[n])) ++n;
#endif
        if (!views_.is_open()) return n;
#if SF_RESIDENT_ROWS24
        view_rows_.ints(a.dispatch_id,p,n);
#else
        views_ << a.dispatch_id << ',' << p << ',' << n << '\n';
#endif
        return n;
    }
    void close() {
        if (!events_.is_open()) return;
#if SF_RESIDENT_ROWS24
        event_rows_.finish();
        view_rows_.finish();
#endif
        events_.close();
        views_.close();
    }
};

// Keys encode complete paths. Affinity is a dispatch hint, not cache residency.
class Visible {
    struct Release { Time at; int p; };
    std::deque<Release> releases_;
    std::vector<int> load_;
#if SF_AFFINITY24
    static_assert(SF_AFFINITY24 >= 1 && SF_AFFINITY24 <= 4);
    Affinity24 affinity_{AffinityMode(SF_AFFINITY24)};
#else
    std::unordered_map<int,int> affinity_;
#endif
    Time delay_ = 0;
    int target_ = -1, attempt_ = 0, worker_ = -1;
    bool prefix_ = false;
    std::optional<ResidentView> resident_;
    const bool requests_ = std::filesystem::exists("requests.cfg");
    std::ofstream view_;
    std::ofstream log_ = sf21::output("dispatch.csv");

public:
    explicit Visible(int workers) : load_(workers) {
        if (!requests_) {
            view_ = sf21::output("visible.csv");
            view_ << "dispatch_id,p,visible_load,affinity_pages\n";
        }
        log_ << "dispatch_id,id,attempt,arrival_ns,prompt,sample_ns,proposed_p,actual_p,action";
        if (requests_) log_ << ",affinity_pages,resident_pages";
        log_ << '\n';
    }
    void read(std::istream& f) {
        int mode;
        f >> delay_ >> mode >> target_ >> attempt_ >> worker_;
        prefix_ = mode == 1;
        if (mode == 2) resident_.emplace(int(load_.size()), !requests_);
        else if (mode != 0 && !prefix_) throw std::invalid_argument("unknown live24 route");
    }
    auto& resident() { return resident_; }
    void release(Time now, int p) { releases_.push_back({now,p}); }

    int choose(const sf21::FlowArrival& a, const std::vector<int>& keys) {
        const Time sample = a.arrival_ns - delay_;
        while (!releases_.empty() && releases_.front().at <= sample) {
            if (--load_.at(releases_.front().p) < 0)
                throw std::logic_error("unexpected source release");
            releases_.pop_front();
        }
#if SF_AFFINITY24
        const auto match = prefix_ ? affinity_.probe(keys) : Match24{};
        const int hint = match.worker, depth = match.depth;
#else
        int hint = -1, depth = 0;
        if (prefix_) {
            for (int i = int(keys.size()); i > 0; --i) {
                auto route = affinity_.find(keys[i-1]);
                if (route != affinity_.end()) {
                    hint = route->second;
                    depth = i;
                    break;
                }
            }
        }
#endif
        if (resident_) resident_->deliver(sample);
        int proposed = 0, best = 0, override_depth = 0;
        for (int p = 0; p < int(load_.size()); ++p) {
            if (!requests_) view_ << a.dispatch_id << ',' << p << ',' << load_[p] << ','
                                  << (p == hint ? depth : 0) << '\n';
            const int pages = resident_ ? resident_->depth(p,a,keys) : 0;
            if (p == worker_) override_depth = pages;
            if (pages > best || (pages == best && load_[p] < load_[proposed])) {
                proposed = p;
                best = pages;
            }
        }
        if (hint >= 0) proposed = hint;
        const bool replace = a.id == target_ && a.attempt == attempt_;
        const int actual = replace ? worker_ : proposed;
        log_ << a.dispatch_id << ',' << a.id << ',' << a.attempt << ',' << a.arrival_ns
             << ',' << a.prompt << ',' << std::max<Time>(-1,sample) << ',' << proposed
             << ',' << actual << ',' << (replace ? "override" : "policy");
        if (requests_) log_ << ',' << (hint == actual ? depth : 0) << ','
                            << (resident_ ? (replace ? override_depth : best) : -1);
        log_ << '\n';
        ++load_.at(actual);
#if SF_AFFINITY24
        if (prefix_) affinity_.commit(keys, match, actual);
#else
        if (prefix_) for (int key : keys) affinity_[key] = actual;
#endif
        return actual;
    }
    void close() {
        if (!requests_) view_.close();
        log_.close();
        if (resident_) resident_->close();
    }
};

class Flow {
    struct Input {
        Time cancel;
        std::vector<int> keys;
        int decoder = -2;
    };
    Visible policy_;
    std::vector<Input> rows_;
    sf21::PdFeedback feedback_;
    std::optional<sf21::FlowArrival> current_;

    sf21::Workload load(sf21::PdEngine& pd) {
        auto plan = sf21::read_scenario("jobs.cfg", "plan.cfg", true);
        std::ifstream f("flow.cfg");
        f.exceptions(std::ios::badbit | std::ios::failbit);
        policy_.read(f);
        bool paired;
        f >> paired;
        if (paired) pd.colocate();
        rows_.resize(plan.work.graph().size());
        for (int i = 0; i < int(rows_.size()); ++i) {
            auto& row = rows_[i];
            Time floor;
            int count;
            f >> floor >> row.cancel >> count;
            if (floor && plan.work.graph().at(i).parent >= 0) plan.work.child_floor(i,floor);
            row.keys.resize(count);
            for (auto& key : row.keys) f >> key;
        }
        if (std::filesystem::exists("decoders.cfg")) {
            std::ifstream pins("decoders.cfg");
            pins.exceptions(std::ios::failbit | std::ios::badbit);
            int count, id, d;
            pins >> count;
            for (int k = 0; k < count; ++k) {
                pins >> id >> d;
                rows_.at(id).decoder = d;
            }
        }
        return std::move(plan.work);
    }
public:
    explicit Flow(sf21::PdEngine& pd)
        : policy_(pd.prefillers()), feedback_(pd,load(pd)) {
        if (policy_.resident()) {
#if SF_PREFILL_OBSERVER24
            pd.observe_prefill([this](Time now, int p, int physical, int page, bool present) {
                const int row = feedback_.workload().models().at(physical).input.id;
                const auto& keys = rows_[row].keys;
                if (page < int(keys.size()))
                    policy_.resident()->change(now,p,physical,page,keys[page],present);
            });
#else
            throw std::invalid_argument("resident requires native P publication and eviction reports");
#endif
        }
    }
    long long next_ns(long long native) const { return feedback_.next_ns(native); }
    void retire(const sf21::PdChanges& frame) {
        for (auto u : frame.unlocked) policy_.release(frame.time_ns, u.p);
        feedback_.retire(frame);
        feedback_.order_arrivals(frame.time_ns);
    }
    bool submit(sf21::PdEngine& pd, long long now) {
        current_ = feedback_.submit(pd,now);
        return current_.has_value();
    }
    Choice choose(const sf21::PdArrival& native) {
        const auto& a = current_.value();
        if (a.dispatch_id != std::size_t(native.id) || a.prompt != native.prompt ||
            a.arrival_ns != native.time_ns)
            throw std::logic_error("pending arrival disagrees with workflow");
        const auto& row = rows_[a.id];
        if (row.cancel >= 0 && row.cancel <= a.arrival_ns)
            throw std::invalid_argument("cancel_ns must follow actual arrival for row " + std::to_string(a.id));
        const int p = policy_.choose(a,row.keys);
        // Native retirement owns even the single-token placement decision.
        return {a.id,a.attempt,p,row.decoder,row.cancel};
    }
    bool done() const { return feedback_.drained(); }
    void finish() {
        if (!done()) throw std::logic_error("unresolved live24 workflow");
        policy_.close();
        sf21::save_flow(".",feedback_.workload(),{});
    }
};
} // namespace sf24
