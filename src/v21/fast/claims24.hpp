#pragma once
#include <algorithm>
#include <cstddef>
#include <unordered_map>
#include <vector>

namespace sf24 {
// One table per decoder, only for the current ownership check. A zero
// reference touched by an idle active page counts toward cardinality.
// A missing active key leaves a positive orphan and must fail the audit.
class RefCounts24 {
    std::unordered_map<int,int> sparse_;
    std::vector<int> slots_;
    std::size_t used_ = 0;
public:
    enum Mode { Hash, Dense, Auto };
    void prepare(Mode mode, std::size_t identities, std::size_t active) {
        // fresh() allocates [0,identities) at observation. Cap additional
        // storage on long runs with many retired identities and little KV.
        if (mode == Dense || (mode == Auto && identities <= (1u<<20)
                              && identities <= 64 + active*4))
            slots_.assign(identities,-1);
    }
    int& operator[](int key) {
        if (slots_.empty()) return sparse_[key];
        auto& count = slots_.at(key);
        if (count == -1) {
            count = 0;
            ++used_;
        }
        return count;
    }
    std::size_t size() const { return slots_.empty() ? sparse_.size() : used_; }
    std::size_t slots() const { return slots_.size(); }
};
} // namespace sf24
