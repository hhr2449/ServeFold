#pragma once

#include "device.hpp"
#include <functional>

namespace sf21 {

enum class WireKind { Reduce, Activation, Dispatch, Combine };
struct WireRequest {
    WireKind kind;
    std::int64_t phase; // ring phase, microbatch index, or cyclic pair offset
    int src, dst;       // local rank IDs within this worker
    std::int64_t ready_ns, bytes;
};
struct WireSlot {
    std::int64_t start_ns, end_ns; // first hop begins, last hop finishes
};

// One call reserves the entire transfer. The owner captures the worker, round,
// physical route and resource state. A reservation supersedes the local price.
using ReserveWire = std::function<WireSlot(const WireRequest&)>;

namespace cost_detail {
inline WireSlot transfer(const ReserveWire& reserve, WirePrice price, const WireRequest& r) {
    if (!reserve) return {r.ready_ns, add(r.ready_ns, price.duration(r.bytes))};
    const auto slot = reserve(r);
    if (slot.start_ns < r.ready_ns || slot.end_ns <= slot.start_ns)
        throw std::logic_error("invalid wire reservation interval");
    return slot;
}
} // namespace cost_detail
} // namespace sf21
