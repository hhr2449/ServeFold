#pragma once

#include <algorithm>
#include <cstdint>
#include <deque>
#include <limits>
#include <stdexcept>
#include <vector>

namespace sf21 {

// A passive record. Token numbers are one-based within this D service.
struct DecodeSpan {
    int id, worker, first, count;
    std::int64_t first_ns, step_ns;

    template<class Emit>
    void expand(Emit&& emit) const {
        for (int i = 0; i < count; ++i)
            emit(id, worker, first + i, first_ns + step_ns * i);
    }
};

// One fixed-price, uninterrupted D service. Copy at a decision boundary
// to retain the cursor for local re-expansion. No event is scheduled here.
class DecodeRun {
    using Time = std::int64_t;
    int id_, worker_, tokens_, done_ = 0;
    Time start_, step_;

    DecodeSpan take(int n) {
        const DecodeSpan span{id_, worker_, done_ + 1, n, next_ns(), step_};
        done_ += n;
        return span;
    }

public:
    DecodeRun(int id, int worker, Time start_ns, int tokens, Time step_ns)
        : id_(id), worker_(worker), tokens_(tokens), start_(start_ns), step_(step_ns) {
        if (start_ < 0 || tokens_ <= 0 || step_ <= 0)
            throw std::invalid_argument("invalid decode service");
        if (step_ > (std::numeric_limits<Time>::max() - start_) / tokens_)
            throw std::overflow_error("decode finish exceeds int64 ns");
    }

    int id() const { return id_; }
    int remaining() const { return tokens_ - done_; }
    Time finish_ns() const { return start_ + step_ * tokens_; }
    Time next_ns() const {
        if (!remaining()) throw std::logic_error("decode already finished");
        return start_ + step_ * (done_ + 1);
    }

    // quiet is the number of certified silent steps before e.g. allocation,
    // publication or a budget change. Always leave the terminal Finish to C.
    DecodeSpan before(Time stop_ns, int quiet) {
        const Time first = next_ns();
        if (quiet < 0) throw std::invalid_argument("negative quiet decode count");
        const int limit = std::min(quiet, remaining() - 1);
        if (first >= stop_ns) return take(0);
        return take(static_cast<int>(std::min<Time>(limit, 1 + (stop_ns - first - 1) / step_)));
    }

    DecodeSpan step() {
        if (!remaining()) throw std::logic_error("decode already finished");
        return take(1);
    }
};

// Optional replacement for d_tail in the 0.1 single-server model only.
// Finish is still enqueued once, at delivery. No speculative child events.
class SerialDecode {
    using Time = std::int64_t;
    std::vector<std::deque<DecodeRun>> lanes_;
    Time step_;
    Time now_ = 0;
    // A Finish may leave this bound early. Only a new head at delivery
    // can make the next completion earlier than the previous lower bound.
    Time earliest_ = std::numeric_limits<Time>::max();

public:
    struct Service { Time start_ns, end_ns; };

    SerialDecode(int decoders, Time step_ns) : step_(step_ns) {
        if (decoders <= 0 || step_ <= 0) throw std::invalid_argument("invalid decoder configuration");
        lanes_.resize(decoders);
    }

    // Call once before dispatching the first event of each timestamp,
    // including events generated dynamically. Sink is a passive span log.
    template<bool Fold, class Sink>
    void advance_to(Time time_ns, Sink&& sink) {
        if (time_ns < now_) throw std::logic_error("decode time regression");
        if (time_ns == now_) return;
        if (time_ns < earliest_) {
            now_ = time_ns;
            return;
        }
        earliest_ = std::numeric_limits<Time>::max();
        for (auto& lane : lanes_) {
            if (lane.empty()) continue;
            auto& run = lane.front();
            if (run.finish_ns() < time_ns) throw std::logic_error("missing decode Finish");
            if constexpr (Fold) {
                const auto span = run.before(time_ns, run.remaining() - 1);
                if (span.count) sink(span);
            } else {
                while (run.next_ns() < time_ns) sink(run.step());
            }
            // An equal-time interior token is detailed, never folded. In
            // 0.1 it has no externally visible side effect. Finish is separate.
            if (run.remaining() > 1 && run.next_ns() == time_ns) sink(run.step());
            earliest_ = std::min(earliest_, run.next_ns());
        }
        now_ = time_ns;
    }

    Service deliver(int id, int worker, int tokens) {
        auto& lane = lanes_.at(worker);
        const Time start = lane.empty() ? now_ : lane.back().finish_ns();
        lane.emplace_back(id, worker, start, tokens, step_);
        if (lane.size() == 1) earliest_ = std::min(earliest_, lane.front().next_ns());
        return {start, lane.back().finish_ns()};
    }

    DecodeSpan finish(int id, int worker) {
        auto& lane = lanes_.at(worker);
        if (lane.empty() || lane.front().id() != id || lane.front().finish_ns() != now_ ||
            lane.front().remaining() != 1)
            throw std::logic_error("decode Finish does not match lane head");
        const auto last = lane.front().step();
        lane.pop_front();
        return last;
    }

    bool drained() const {
        return std::all_of(lanes_.begin(), lanes_.end(), [](const auto& lane) { return lane.empty(); });
    }
};

} // namespace sf21
