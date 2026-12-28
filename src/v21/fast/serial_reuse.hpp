#pragma once

#include "online_least.hpp"
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>
#include <stdexcept>
#include <vector>

namespace sf21 {

// Only for C's finished, homogeneous Serial baseline, builtin, no trace or
// flow plan. moved is the row just dispatched from the pre-Arrival copy.
// Write the original result first. This edits the in-memory output only;
// the patched baseline must never be resumed as a simulation checkpoint.
template<class Row>
bool reuse_serial_result(std::vector<Row>& baseline, std::size_t dispatch,
                         const Row& moved, LeastMode mode, int decoders, int links) {
    auto& row = baseline.at(dispatch);
    if (row.choice.actual != moved.choice.actual) {
        if (mode != LeastMode::Scan || row.ready != moved.ready) return false;
        const auto link = (std::int64_t(moved.choice.actual) * decoders + row.d) % links;
        if (row.link != link) return false;
        if (dispatch + 1 < baseline.size() &&
            baseline[dispatch + 1].choice.sample < row.delivered) return false;
    }
    // Includes unfinished_before at the actual target, not just its ID.
    row.choice = moved.choice;
    return true;
}

// Exact interval of uniform capacities preserving every FIFO head decision
// in a drained Serial run. Include retries, even failed ones. Pages only.
class CapacityBand {
public:
    struct Rejection {
        std::uint64_t probe;
        int id;
        std::int64_t time_ns, required;
    };

private:
    int lower_ = 1, upper_ = std::numeric_limits<int>::max();
    std::uint64_t probes_ = 0, failures_ = 0;
    std::optional<Rejection> first_, tightest_;

public:
    int lower() const { return lower_; }
    int upper() const { return upper_; }
    bool contains(int capacity) const { return lower_ <= capacity && capacity <= upper_; }
    std::uint64_t probes() const { return probes_; }
    std::uint64_t failures() const { return failures_; }
    const auto& first_failure() const { return first_; }
    const auto& tightest_failure() const { return tightest_; }

    // A caller maintaining a separate minimum can use this directly.
    void observe(int min_used, int pages, bool accepted, int id = -1, std::int64_t now = -1) {
        ++probes_;
        const auto required = std::int64_t(min_used) + pages;
        if (accepted) {
            lower_ = std::max(lower_, static_cast<int>(required));
            return;
        }
        const Rejection failure{probes_, id, now, required};
        if (++failures_ == 1) first_ = failure;
        if (!tightest_ || required < tightest_->required) tightest_ = failure;
        if (required <= upper_) upper_ = static_cast<int>(required - 1);
    }

    // All D have the same capacity. The least-used one fits iff any fits.
    template<class Fabric>
    int choose(const Fabric& fabric, int decoders, int pages, int id = -1, std::int64_t now = -1) {
        int best = 0, low = fabric.used(0);
        for (int d = 1; d < decoders && low; ++d) {
            const int used = fabric.used(d);
            if (used < low) {
                best = d;
                low = used;
            }
        }
        const bool fits = fabric.can_reserve(best, pages);
        observe(low, pages, fits, id, now);
        return fits ? best : -1;
    }
};

// Positive strictly increasing candidates in the homogeneous Serial model.
// Return a completed run by value. Emit every requested capacity, including
// infeasible ones (null result). Use the candidate itself for capacity costs.
template<class Run, class Emit>
void sweep_capacities(std::span<const int> pages, int max_prompt_pages, Run&& run, Emit&& emit) {
    using Result = decltype(run(max_prompt_pages));
    int previous = 0;
    for (int candidate : pages) {
        if (candidate <= previous) throw std::invalid_argument("expected ascending positive capacities");
        previous = candidate;
    }
    std::size_t i = 0;
    while (i < pages.size() && pages[i] < max_prompt_pages)
        emit(pages[i++], 0, static_cast<const Result*>(nullptr));
    while (i < pages.size()) {
        const int representative = pages[i];
        const auto result = run(representative);
        const auto& band = result.capacity_band();
        if (!band.contains(representative)) throw std::logic_error("invalid capacity certificate");
        do {
            emit(pages[i++], representative, &result);
        } while (i < pages.size() && pages[i] <= band.upper());
    }
}

} // namespace sf21
