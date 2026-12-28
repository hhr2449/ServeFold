#pragma once

#include "batch.hpp"

namespace sf21 {

// One physical rank. All byte budgets refer to this rank, never the whole pool.
struct RankMemory {
    std::int64_t total, weights, workspace, reserve, bytes_per_page, reserved_pages;

    static std::int64_t pages_from_kv(std::int64_t kv_bytes, std::int64_t page_bytes,
                                      std::int64_t held_pages) {
        if (kv_bytes < 0 || page_bytes <= 0 || held_pages < 0)
            throw std::invalid_argument("invalid KV budget");
        return std::max<std::int64_t>(0, kv_bytes / page_bytes - held_pages);
    }

    std::int64_t usable_pages() const {
        if (total <= 0 || weights < 0 || workspace < 0 || reserve < 0)
            throw std::invalid_argument("invalid rank memory budget");
        auto occupied = cost_detail::add(weights, cost_detail::add(workspace, reserve));
        return pages_from_kv(std::max<std::int64_t>(0, total - occupied),
                             bytes_per_page, reserved_pages);
    }
};

// One TP/PP replica. Call separately for each independently routable replica.
struct ReplicaBudget {
    std::int64_t ranks, pages, logical_page_bytes;

    explicit ReplicaBudget(std::span<const RankMemory> memory)
        : ranks(memory.size()), pages(std::numeric_limits<std::int64_t>::max()),
          logical_page_bytes(0) {
        if (memory.empty()) throw std::invalid_argument("replica without ranks");
        for (const auto& rank : memory) {
            pages = std::min(pages, rank.usable_pages());
            logical_page_bytes = cost_detail::add(logical_page_bytes, rank.bytes_per_page);
        }
    }

    std::int64_t card_ns(std::int64_t allocated_ns) const {
        if (allocated_ns < 0) throw std::invalid_argument("negative allocation time");
        return cost_detail::multiply(ranks, allocated_ns);
    }
};

// Synthetic point-to-point service. Zero bytes mean no transfer.
class WirePrice {
    std::int64_t setup_ns_, bytes_per_ns_;

public:
    WirePrice(std::int64_t setup_ns, std::int64_t bytes_per_ns)
        : setup_ns_(setup_ns), bytes_per_ns_(bytes_per_ns) {
        if (setup_ns < 0 || bytes_per_ns <= 0)
            throw std::invalid_argument("invalid wire price");
    }

    std::int64_t duration(std::int64_t bytes) const {
        if (bytes < 0) throw std::invalid_argument("negative message size");
        if (!bytes) return 0;
        return cost_detail::add(setup_ns_, 1 + (bytes - 1) / bytes_per_ns_);
    }
};

} // namespace sf21
