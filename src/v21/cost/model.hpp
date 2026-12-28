#pragma once

#include "batch.hpp"

namespace sf21 {

class Cost {
    std::int64_t prefill_ns_, decode_ns_;

    static std::int64_t duration(int tokens, std::int64_t ns_per_token) {
        if (tokens <= 0) throw std::invalid_argument("token count must be positive");
        return cost_detail::multiply(tokens, ns_per_token);
    }

public:
    Cost(std::int64_t prefill_ns, std::int64_t decode_ns)
        : prefill_ns_(prefill_ns), decode_ns_(decode_ns) {
        if (prefill_ns <= 0 || decode_ns <= 0)
            throw std::invalid_argument("cost per token must be positive");
    }

    std::int64_t prefill(int prompt) const { return duration(prompt, prefill_ns_); }
    std::int64_t decode(int output) const { return duration(output, decode_ns_); }

    // Actual grants only. No extra decode charge at the end of prefill.
    std::int64_t round(const Batch& batch, bool verification = false) const {
        using namespace cost_detail;
        const auto& k = batch.shape();
        // A multi-position D grant stays intact even when the legacy shape
        // would classify it as recovery. Price every position at the D rate.
        if (verification) return multiply(add(k[1], k[3]), decode_ns_);
        return add(multiply(k[1], prefill_ns_), multiply(k[3], decode_ns_));
    }
};

} // namespace sf21
