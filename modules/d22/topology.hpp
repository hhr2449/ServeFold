#pragma once
#include <algorithm>
#include <compare>
#include <cstdint>
#include <limits>
#include <map>
#include <span>
#include <stdexcept>
#include <utility>
#include <vector>

namespace sf21 {

enum class PdPool { Prefill, Decode, Host };
struct PdNode {
    PdPool pool;
    int index;
    auto operator<=>(const PdNode&) const = default;
};
struct PdLink {
    std::int64_t setup_ns, ns_per_page;
};
struct PdPath {
    PdNode from, to;
    std::vector<int> links;
};
struct PdTopology {
    std::vector<PdLink> links;
    std::vector<PdPath> paths;
};
struct PdHop {
    std::int64_t serial;
    int ordinal, link;
    std::int64_t ready_ns, start_ns, end_ns;
    int part = 0; // page index inside an optionally pipelined PD
};
struct PdWireSlot {
    std::int64_t start_ns, end_ns, serial;
};

namespace fabric_detail {
// Store and forward. Reserve in global submission order on every traversed
// resource, including downstream links. No later reservation fills a gap.
class Network {
    using Time = std::int64_t;
    std::vector<PdLink> prices_;
    std::vector<Time> tail_;
    std::map<std::pair<PdNode, PdNode>, std::vector<int>> routes_;

public:
    const auto& prices() const { return prices_; }
    const std::vector<int>& path(PdNode from, PdNode to) const {
        auto route = routes_.find({from, to});
        if (route == routes_.end()) throw std::invalid_argument("missing directed PD path");
        return route->second;
    }

    Network(PdTopology topology, int np, int nd)
        : prices_(std::move(topology.links)), tail_(prices_.size()) {
        if (prices_.empty()) throw std::invalid_argument("empty PD topology");
        for (auto link : prices_)
            if (link.setup_ns < 0 || link.ns_per_page < 1)
                throw std::invalid_argument("invalid PD link price");
        auto valid = [&](PdNode n) {
            return n.index >= 0 && n.index < (n.pool == PdPool::Prefill ? np : nd);
        };
        for (auto& path : topology.paths) {
            if (!valid(path.from) || !valid(path.to) || path.from == path.to || path.links.empty())
                throw std::invalid_argument("invalid PD path");
            for (int link : path.links)
                if (link < 0 || std::size_t(link) >= prices_.size())
                    throw std::invalid_argument("unknown PD link");
            if (!routes_.emplace(std::pair{path.from, path.to}, std::move(path.links)).second)
                throw std::invalid_argument("duplicate PD path");
        }
    }

    struct Booking { int lane; Time start, end; };

    bool idle(PdNode from, PdNode to, Time now) const {
        for (int link : path(from, to))
            if (tail_[link] > now) return false;
        return true;
    }

    Booking book(PdNode from, PdNode to, int pages, Time now, Time serial,
                 std::vector<PdHop>& hops) {
        return transfer(path(from,to), pages, 1, now, serial, hops);
    }

    // Both DMA and device traffic append to the same store-and-forward queues.
    Booking transfer(std::span<const int> links, Time bytes, int page_bytes, Time now,
                     Time serial, std::vector<PdHop>& hops) {
        if (links.empty() || bytes < 1 || page_bytes < 1)
            throw std::invalid_argument("invalid PD transfer");
        Time ready = now, first = -1;
        int ordinal = 0;
        for (int id : links) {
            auto [setup, rate] = prices_.at(id);
            const Time start = std::max(ready, tail_[id]);
            const Time room = std::numeric_limits<Time>::max() - start;
            const auto service = (__int128_t(rate) * bytes + page_bytes - 1) / page_bytes;
            if (service > room - setup)
                throw std::overflow_error("PD hop end outside int64 nanoseconds");
            const Time end = start + setup + Time(service);
            if (!ordinal) first = start;
            hops.push_back({serial, ordinal++, id, ready, start, end});
            tail_[id] = ready = end;
        }
        return {links.back(), first, ready};
    }
};
} // namespace fabric_detail
} // namespace sf21
