#pragma once

#include <cstdint>
#include <queue>
#include <stdexcept>
#include <tuple>
#include <vector>

namespace sf21 {

enum class Phase { Finish, Delivered, Control, Arrival, Schedule };

struct Event {
    std::int64_t time_ns;
    Phase phase;
    int id;
    int worker;
};

class Calendar {
    struct Entry {
        Event event;
        std::uint64_t serial;
    };
    struct Later {
        bool operator()(const Entry& a, const Entry& b) const {
            return std::tie(a.event.time_ns, a.event.phase, a.serial) >
                   std::tie(b.event.time_ns, b.event.phase, b.serial);
        }
    };

    std::priority_queue<Entry, std::vector<Entry>, Later> queue_;
    std::uint64_t next_ = 0;
    std::int64_t now_ = 0;
    Phase phase_ = Phase::Finish;

public:
    void push(Event event) {
        if (event.time_ns < now_ || (event.time_ns == now_ && event.phase < phase_))
            throw std::logic_error("event precedes the current time or phase");
        queue_.push({event, next_++});
    }

    Event peek() const {
        if (empty()) throw std::logic_error("empty event calendar");
        return queue_.top().event;
    }

    Event pop() {
        Event event = peek();
        queue_.pop();
        now_ = event.time_ns;
        phase_ = event.phase;
        return event;
    }

    bool empty() const { return queue_.empty(); }
    std::int64_t now() const { return now_; }
};

// Call once per request at dispatch. Even a self-override consumes the rule.
class Override {
    int request_, target_, workers_;
    bool applied_ = false;

public:
    Override(int request, int target, int workers)
        : request_(request), target_(target), workers_(workers) {
        if (workers <= 0) throw std::invalid_argument("empty worker pool");
        if (request == -1 && target == -1) return;
        if (request < 0 || target < 0 || target >= workers)
            throw std::invalid_argument("invalid override request or target");
    }

    int apply(int id, int proposed) {
        if (id < 0 || proposed < 0 || proposed >= workers_)
            throw std::invalid_argument("invalid request or proposed worker");
        if (id != request_) return proposed;
        if (applied_) throw std::logic_error("override already applied");
        applied_ = true;
        return target_;
    }

    void verify() const {
        if (request_ != -1 && !applied_)
            throw std::logic_error("override request never dispatched");
    }
};

} // namespace sf21
