#pragma once

#include "least.hpp"
#include <bit>

namespace sf21 {

enum class LeastMode { Scan, Index, Cursor, Auto };

struct LeastWork {
    std::uint64_t queries = 0, updates = 0, same_snapshot = 0, known_min = 0;
    std::uint64_t scan_cells = 0, cursor_cells = 0, root_reads = 0;
    std::uint64_t indexed_updates = 0, visited = 0, changed = 0;
    std::uint64_t builds = 0, drops = 0;
    std::uint64_t filtered_queries = 0, mask_checks = 0, masked_updates = 0;
};

// Optional instrumented selector. All deltas refer to the caller's visible
// snapshot, including its own committed assignments when visible.
class OnlineLeast {
    Least least_;
    int workers_;
    LeastMode mode_;
    LeastWork work_;

    // (low_, best_) is a lexicographic lower bound on every key.
    // gap_ is the current count at best_ minus low_. Zero proves optimality.
    int low_ = 0, best_ = 0, gap_ = 0;
    bool repeated_ = false;
    std::int64_t credit_ = 0;

    int repair() const {
        if (gap_ != 1) return least_.choose();
        for (int i = best_ + 1; i < workers_; ++i)
            if (least_.load(i) == low_) return i;
        for (int i = 0; i < best_; ++i)
            if (least_.load(i) == low_ + 1) return i;
        return best_;
    }

    // Exact probe count of repair(), also recoverable from a tree winner.
    int probes(int winner, int value) const {
        if (gap_ != 1) return value == 0 ? winner + 1 : workers_;
        if (winner > best_) return winner - best_;
        if (winner == best_) return workers_ - 1;
        return workers_ - best_ + winner;
    }

    // Accumulate the alternative's advantage over a recent suffix. A full
    // array -> tree -> array conversion costs 10W-3 logical accesses.
    void account(std::int64_t cursor_minus_index) {
        if (mode_ != LeastMode::Auto) return;
        const bool tree = least_.indexed();
        credit_ = std::max<std::int64_t>(0, credit_ + (tree ? -cursor_minus_index : cursor_minus_index));
        if (credit_ < 10LL * workers_ - 3) return;
        least_.set_indexed(!tree);
        if (tree) ++work_.drops;
        else ++work_.builds;
        credit_ = 0;
    }

public:
    OnlineLeast(int workers, LeastMode mode)
        : least_(workers, mode == LeastMode::Index), workers_(workers), mode_(mode) {}

    int load(int worker) const { return least_.load(worker); }
    bool indexed() const { return least_.indexed(); }
    const LeastWork& work() const { return work_; }

    int choose() {
        ++work_.queries;
        if (mode_ == LeastMode::Scan || mode_ == LeastMode::Index) {
            const int winner = least_.choose();
            if (least_.indexed()) ++work_.root_reads;
            else work_.scan_cells += least_.load(winner) == 0 ? winner + 1 : workers_;
            return winner;
        }
        if (repeated_) ++work_.same_snapshot;
        repeated_ = true;
        if (!gap_) {
            ++work_.known_min;
            return best_;
        }
        const int winner = least_.indexed() ? least_.choose() : repair();
        const int value = least_.load(winner);
        const int cells = probes(winner, value);
        if (least_.indexed()) ++work_.root_reads;
        else work_.cursor_cells += cells;
        low_ = value;
        best_ = winner;
        gap_ = 0;
        account(cells - 1);
        return best_;
    }

    // Routing's drain mask is permanent and only grows. A tenant subset is
    // per-query and must never cause a worker to be removed from the tree.
    int choose_accepting(const std::vector<bool>& draining,
                         const std::vector<int>* eligible = nullptr) {
        if (draining.empty() && !eligible) return choose();
        ++work_.queries;
        ++work_.filtered_queries;
        repeated_ = false;
        if (mode_ == LeastMode::Index && !eligible) {
            // Only remove a draining leaf when it wins. All accepting leaves
            // remain candidates. A subsequent release preserves the mask bit.
            for (;;) {
                ++work_.root_reads;
                const int p = least_.choose();
                ++work_.mask_checks;
                if (!draining[p]) return p;
                const auto change = least_.mask_winner(p);
                ++work_.masked_updates;
                work_.visited += change.visited;
                work_.changed += change.changed;
            }
        }
        if (mode_ == LeastMode::Auto && !draining.empty()) {
            credit_ = 0;
            if (least_.indexed()) {
                least_.set_indexed(false);
                ++work_.drops;
            }
        }
        int winner = -1, low = 0;
        auto consider = [&](int p) {
            if (!draining.empty()) {
                ++work_.mask_checks;
                if (draining[p]) return;
            }
            ++work_.scan_cells;
            const int value = least_.load(p);
            if (winner < 0 || value < low || (value == low && p < winner)) {
                winner = p;
                low = value;
            }
        };
        if (eligible) {
            // Tenant/model pools need not arrive in worker order.
            for (int p : *eligible) consider(p);
        } else {
            for (int p = 0; p < workers_ && (winner < 0 || low); ++p) consider(p);
        }
        if (winner < 0) throw std::logic_error("no P accepting arrivals");
        return winner;
    }

    void add(int worker, int delta) {
        const auto change = least_.update<true>(worker, delta);
        ++work_.updates;
        if (least_.indexed()) {
            ++work_.indexed_updates;
            work_.visited += change.visited;
            work_.changed += change.changed;
        }
        if (mode_ == LeastMode::Scan || mode_ == LeastMode::Index) return;
        if (delta) repeated_ = false;
        if (change.value < low_ || (change.value == low_ && worker < best_)) {
            low_ = change.value;
            best_ = worker;
        }
        if (worker == best_) gap_ = change.value - low_;

        // An array has no shadow tree. Charge the maximum path of this
        // particular leaf. In tree mode use the actual early-stop counts.
        if (mode_ == LeastMode::Auto) {
            const auto leaf = static_cast<unsigned>(workers_) + static_cast<unsigned>(worker);
            const int depth = static_cast<int>(std::bit_width(leaf)) - 1;
            account(least_.indexed() ? -(2 * change.visited + change.changed) : -3 * depth);
        }
    }
};

} // namespace sf21
