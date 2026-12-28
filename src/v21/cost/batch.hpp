#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <span>
#include <stdexcept>

namespace sf21 {

// Same order as a device20 frame. State is captured BEFORE the grant.
struct Grant {
    int id, tokens, past, outputs;
    bool decode_price() const { return tokens == 1 && outputs > 0; }
};

// Uninterrupted PD only. The P worker generates output 1 at its last retirement.
class PdWork {
    int id_, prompt_, rounds_;

public:
    PdWork(int id, int prompt, int output, int context_limit = 524288)
        : id_(id), prompt_(prompt) {
        if (id < 0 || prompt <= 0 || output <= 0 || prompt > 524288 - output)
            throw std::invalid_argument("invalid PD request");
        rounds_ = output - 1;
        if (prompt + rounds_ > context_limit)
            throw std::out_of_range("PD computed context exceeds model limit");
    }

    int decode_rounds() const { return rounds_; }
    int prompt_pages() const { return (prompt_ + 15) / 16; }
    int decoder_pages() const { return rounds_ ? (prompt_ + rounds_ + 15) / 16 : 0; }

    Grant prefill(int past, int tokens) const {
        if (past < 0 || tokens <= 0 || past > prompt_ - tokens)
            throw std::out_of_range("invalid PD prompt grant");
        return {id_, tokens, past, 0};
    }
    Grant decode(int completed_rounds) const {
        if (completed_rounds < 0 || completed_rounds >= rounds_)
            throw std::out_of_range("no such PD decode round");
        return {id_, 1, prompt_ + completed_rounds, 1 + completed_rounds};
    }
};

namespace cost_detail {
// Both operands nonnegative. Used for durations, byte counts and totals.
inline std::int64_t add(std::int64_t a, std::int64_t b) {
    if (b > std::numeric_limits<std::int64_t>::max() - a)
        throw std::overflow_error("cost sum exceeds int64");
    return a + b;
}
inline std::int64_t multiply(std::int64_t a, std::int64_t b) {
    if (a && b > std::numeric_limits<std::int64_t>::max() / a)
        throw std::overflow_error("cost product exceeds int64");
    return a * b;
}
} // namespace cost_detail

// One worker, one round. Keep the original grants in the caller's trace.
class Batch {
public:
    using Shape = std::array<std::int64_t, 5>; // np, p, pkv, nd, dkv

private:
    Shape shape_{};
    int context_ = 0;
    std::int64_t prefill_pairs_ = 0;

public:
    explicit Batch(std::span<const Grant> grants) {
        if (grants.empty()) throw std::invalid_argument("empty worker round");
        auto& [np, p, pkv, nd, dkv] = shape_;
        for (auto g : grants) {
            if (g.id < 0 || g.tokens <= 0 || g.past < 0 || g.outputs < 0 ||
                g.past > 524288 - g.tokens)
                throw std::invalid_argument("invalid worker grant");
            context_ = std::max(context_, g.past + g.tokens);
            if (g.decode_price()) {
                ++nd;
                dkv = cost_detail::add(dkv, g.past);
            } else {
                ++np;
                p = cost_detail::add(p, g.tokens);
                pkv = cost_detail::add(pkv, g.past);
                auto pairs = g.tokens * (2LL * g.past + g.tokens + 1) / 2;
                prefill_pairs_ = cost_detail::add(prefill_pairs_, pairs);
            }
        }
    }

    const Shape& shape() const { return shape_; }
    int max_context() const { return context_; }
    std::int64_t prefill_pairs() const { return prefill_pairs_; }
};

// Position clock in pd17.cpp. One launch and the sum of 1-based positions.
class PositionCost {
    std::int64_t launch_, token_;

public:
    PositionCost(std::int64_t launch_ns, std::int64_t token_ns)
        : launch_(launch_ns), token_(token_ns) {
        if (launch_ns < 0 || token_ns < 0)
            throw std::invalid_argument("negative position price");
    }

    std::int64_t round(const Batch& batch) const {
        using namespace cost_detail;
        const auto [np, p, pkv, nd, dkv] = batch.shape();
        auto positions = add(batch.prefill_pairs(), add(dkv, nd));
        return add(launch_, add(multiply(token_, add(p, nd)), positions));
    }
};

} // namespace sf21
