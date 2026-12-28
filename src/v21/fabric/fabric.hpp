#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace sf21 {

struct Transfer {
    int link;
    std::int64_t start_ns, end_ns;
};

class Fabric {
    using Time = std::int64_t;

    struct Link {
        Time tail_ns = 0;
        std::int64_t issued = 0, completed = 0;
    };
    struct Reservation {
        int source, decoder, pages, link;  // source == -1 after delivery
        std::int64_t sequence;
        Time end_ns;
    };

    int prefillers_, decoders_, capacity_, links_;
    Time setup_, per_page_, now_ = 0;
    std::vector<Link> lanes_;
    std::vector<std::int64_t> locked_;
    std::vector<int> used_;
    std::unordered_map<int, Reservation> active_;

public:
    Fabric(int prefillers, int decoders, int capacity_pages, int links,
           Time setup_ns, Time ns_per_page)
        : prefillers_(prefillers), decoders_(decoders), capacity_(capacity_pages),
          links_(links), setup_(setup_ns), per_page_(ns_per_page) {
        if (prefillers < 1 || decoders < 1 || capacity_pages < 1 || links < 1 ||
            setup_ns < 0 || ns_per_page < 1)
            throw std::invalid_argument("invalid fabric configuration");
        lanes_.resize(links);
        locked_.resize(prefillers);
        used_.resize(decoders);
    }

    int used(int decoder) const {
        if (decoder < 0 || decoder >= decoders_)
            throw std::out_of_range("invalid decoder");
        return used_[decoder];
    }

    bool can_reserve(int decoder, int pages) const {
        if (pages < 1) throw std::invalid_argument("expected positive page count");
        return pages <= capacity_ - used(decoder);
    }

    Transfer send(int id, int p, int d, int pages, Time now) {
        if (id < 0 || p < 0 || p >= prefillers_ || now < now_)
            throw std::invalid_argument("invalid fabric request, source or time");
        if (!can_reserve(d, pages))
            throw std::logic_error("decoder capacity exceeded");

        const int link = int((std::int64_t(p) * decoders_ + d) % links_);
        auto& lane = lanes_[link];
        const Time start = std::max(now, lane.tail_ns);
        const Time budget = std::numeric_limits<Time>::max() - start - setup_;
        if (pages > budget / per_page_)
            throw std::overflow_error("fabric completion time overflow");
        const Time end = start + setup_ + pages * per_page_;

        // Reserve both endpoints before charging the link, including FIFO wait.
        Reservation r{p, d, pages, link, lane.issued, end};
        if (!active_.emplace(id, r).second)
            throw std::logic_error("duplicate active transfer");
        used_[d] += pages;
        locked_[p] += pages;
        ++lane.issued;
        lane.tail_ns = end;
        now_ = now;
        return {link, start, end};
    }

    void deliver(int id, Time now) {
        auto& r = active_.at(id);
        auto& lane = lanes_[r.link];
        if (r.source < 0 || now < now_ || now != r.end_ns || r.sequence != lane.completed)
            throw std::logic_error("invalid fabric delivery state, time or FIFO order");
        locked_[r.source] -= r.pages;
        r.source = -1;
        ++lane.completed;
        now_ = now;
    }

    void release(int id) {
        auto it = active_.find(id);
        if (it == active_.end() || it->second.source >= 0)
            throw std::logic_error("release requires delivered reservation");
        const auto& r = it->second;
        used_[r.decoder] -= r.pages;
        active_.erase(it);
    }

    bool drained() const {
        const auto zero = [](auto n) { return n == 0; };
        return active_.empty() &&
               std::all_of(locked_.begin(), locked_.end(), zero) &&
               std::all_of(used_.begin(), used_.end(), zero);
    }
};

} // namespace sf21
