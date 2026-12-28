#pragma once

#include "batch.hpp"

namespace sf21 {

// One indivisible physical D batch. No feedback belongs to a price query.
struct VerificationPrice {
    std::int64_t verified, drafted, draft_ns, target_ns;
    std::int64_t duration_ns() const { return cost_detail::add(draft_ns, target_ns); }
    std::int64_t next_change_ns(std::int64_t start_ns) const {
        if (start_ns < 0) throw std::invalid_argument("negative verification start");
        return cost_detail::add(start_ns, duration_ns());
    }
};

inline VerificationPrice verification_price(std::span<const Grant> grants,
                                            std::int64_t launch_ns, std::int64_t token_ns,
                                            std::int64_t drafted, std::int64_t draft_token_ns) {
    // One launch across all recipients, with every verified position charged
    // even when its candidate will be rejected. No SF18 recovery classification.
    using namespace cost_detail;
    if (grants.empty() || launch_ns < 0 || token_ns < 0 || drafted < 0 || draft_token_ns < 0)
        throw std::invalid_argument("invalid verification batch");
    std::int64_t verified = 0, positions = 0;
    for (auto g : grants) {
        if (g.id < 0 || g.outputs < 1 || g.past < g.outputs || g.tokens < 1 ||
            g.past > 524288 - g.tokens)
            throw std::invalid_argument("invalid verification grant");
        verified = add(verified, g.tokens);
        positions = add(positions, g.tokens * (2LL * g.past + g.tokens + 1) / 2);
    }
    if (drafted > verified) throw std::invalid_argument("too many drafts in verification batch");
    return {verified, drafted, multiply(drafted, draft_token_ns),
            add(launch_ns, add(multiply(verified, token_ns), positions))};
}

// One owner per physical dispatch, independent of logical retries and placement.
// The clock owns round prices. This ledger never replicates a shared batch fee.
class VerificationLedger {
    int physical_, next_ = 0, committed_ = 1;
    bool closed_ = false;
    std::int64_t verified_ = 0, drafted_ = 0, accepted_ = 0, corrected_ = 0;

public:
    // Create only when P actually produced its first token.
    explicit VerificationLedger(int physical) : physical_(physical) {
        if (physical < 0) throw std::invalid_argument("negative physical ID");
    }

    // Accepts a G StepResult. The speculative flag belongs to the launch,
    // not its outcome. With an explicit target slot, width one is ordinary.
    template<class Result>
    void retire(const Result& r, bool speculative) {
        const auto& a = r.offer;
        if (closed_ || a.key.physical != physical_ || a.key.step != next_ || a.before != committed_)
            throw std::logic_error("stale verification feedback");
        if (a.width <= 0 || r.emitted < 0 || r.emitted > a.width ||
            a.width > 524288 - committed_ || r.accepted < 0 || r.accepted > r.emitted ||
            r.corrected+r.bonus+r.ordinary != r.emitted-r.accepted || r.emitted-r.accepted > 1 ||
            r.rejected != a.width - int(r.target_slot) - r.accepted || r.returned != a.width - r.emitted ||
            (r.cancelled && r.emitted) || (!r.emitted && !r.cancelled && !r.stop))
            throw std::logic_error("inconsistent verification feedback");
        ++next_;
        committed_ += r.emitted;
        verified_ += a.width;
        if (speculative) {
            drafted_ += a.width-int(r.target_slot);
            accepted_ += r.accepted;
            corrected_ += r.corrected;
        }
        closed_ = r.stop || r.cancelled;
    }

    int outputs() const { return committed_; } // includes the P output
    int steps() const { return next_; }
    std::int64_t verified() const { return verified_; }
    std::int64_t drafted() const { return drafted_; }
    std::int64_t accepted() const { return accepted_; }
    std::int64_t corrected() const { return corrected_; }
    std::int64_t rejected() const { return drafted_ - accepted_; }
    std::int64_t returned() const { return verified_ - (committed_ - 1); }
};

} // namespace sf21
