#pragma once
#include <stdexcept>

namespace sf21 {

// A permutation of [0,total). The dense graph remains seed, imports, turns.
// Both callback IDs and all RNG streams use seed, declared turns, imports.
// The converter canonicalizes equal-time imports before assigning dense IDs.
class StableInputIds {
    int seeds_ = -1, roots_ = 0, total_ = 0;
public:
    StableInputIds() = default;
    StableInputIds(int seeds, int roots, int total)
        : seeds_(seeds), roots_(roots), total_(total) {
        if (seeds < 0 || roots < seeds || total < roots)
            throw std::invalid_argument("invalid stable input layout");
    }
    bool enabled() const { return seeds_ >= 0; }
    int key(int logical) const {
        if (!enabled()) return logical;
        if (logical < 0 || logical >= total_) throw std::out_of_range("logical input ID");
        if (logical < seeds_) return logical;
        if (logical < roots_) return logical + (total_ - roots_);
        return seeds_ + (logical - roots_);
    }
    int logical(int key) const {
        if (!enabled()) return key;
        if (key < 0 || key >= total_) throw std::out_of_range("stable input key");
        if (key < seeds_) return key;
        const int turns = total_ - roots_;
        if (key < seeds_ + turns) return roots_ + (key - seeds_);
        return key - turns;
    }
};

} // namespace sf21
