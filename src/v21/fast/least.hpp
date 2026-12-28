#pragma once

#include <algorithm>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace sf21 {

class Least {
    // Unsigned key order is lexicographic (masked, count, worker ID).
    using Key = std::uint64_t;
    static_assert(INT_MAX <= INT32_MAX);
    static constexpr Key masked = Key{1} << 63;

    int workers_;
    std::vector<int> counts_;
    std::vector<Key> tree_;

    static Key key(int count, std::size_t worker) {
        return (static_cast<Key>(count) << 32) | worker;
    }

public:
    struct Change { int value, visited, changed; };

private:
    friend class OnlineLeast;

    static int count(Key k) { return static_cast<int>((k & ~masked) >> 32); }

    template<bool Count>
    Change replace(std::size_t p, Key winner) {
        Change result{count(winner), 0, 0};
        tree_[p] = winner;
        while (p > 1) {
            if constexpr (Count) ++result.visited;
            winner = std::min(winner, tree_[p ^ 1]);
            p /= 2;
            if (tree_[p] == winner) break;
            if constexpr (Count) ++result.changed;
            tree_[p] = winner;
        }
        return result;
    }

    Change mask_winner(int worker) {
        const auto p = static_cast<std::size_t>(workers_) + worker;
        return replace<true>(p, tree_[p] | masked);
    }

public:

    Least(int workers, bool indexed) : workers_(workers) {
        if (workers <= 0) throw std::invalid_argument("least requires a positive worker count");
        if (indexed) set_indexed(true);
        else counts_.resize(workers);
    }

    bool indexed() const { return !tree_.empty(); }

    // Convert just the currently visible counts. Release the old allocation.
    void set_indexed(bool enabled) {
        if (enabled == indexed()) return;
        const auto n = static_cast<std::size_t>(workers_);
        if (!enabled) {
            counts_.resize(n);
            for (std::size_t i = 0; i < n; ++i)
                counts_[i] = count(tree_[n + i]);
            std::vector<Key>().swap(tree_);
            return;
        }

        // Leaves [n, 2n) hold the counts directly, even for non-power-of-two n.
        tree_.resize(2 * n);
        for (std::size_t i = 0; i < n; ++i)
            tree_[n + i] = key(counts_.empty() ? 0 : counts_[i], i);
        for (std::size_t p = n - 1; p > 0; --p)
            tree_[p] = std::min(tree_[2 * p], tree_[2 * p + 1]);
        std::vector<int>().swap(counts_);
    }

    int choose() const {
        if (!tree_.empty()) {
            if (tree_[1] & masked) throw std::logic_error("no P accepting arrivals");
            return static_cast<int>(static_cast<std::uint32_t>(tree_[1]));
        }

        int best = 0, low = counts_[0];
        for (int i = 1; i < workers_ && low != 0; ++i) {
            const int value = counts_[i];
            if (value < low) {
                low = value;
                best = i;
            }
        }
        return best;
    }

    int load(int worker) const {
        if (worker < 0 || worker >= workers_) throw std::out_of_range("least worker out of range");
        if (tree_.empty()) return counts_[worker];
        return count(tree_[static_cast<std::size_t>(workers_) + worker]);
    }

    template<bool Count>
    Change update(int worker, int delta) {
        const auto next = static_cast<std::int64_t>(load(worker)) + delta;
        if (next < 0) throw std::underflow_error("negative least load");
        if (next > INT_MAX) throw std::overflow_error("least load exceeds INT_MAX");
        Change result{static_cast<int>(next), 0, 0};
        if (tree_.empty()) {
            counts_[worker] = result.value;
            return result;
        }

        const auto p = static_cast<std::size_t>(workers_) + worker;
        return replace<Count>(p, key(result.value, worker) | (tree_[p] & masked));
    }

    void add(int worker, int delta) { update<false>(worker, delta); }
};

} // namespace sf21
