#pragma once
#include <algorithm>
#include <cstdint>

namespace sf21 {

// A paid round can be isolated from unrelated queues, never from its feedback.
// The only future prices used are actual completion times of already launched work.
struct FeedbackFrontier {
    using Time = std::int64_t;
    Time time = -1, bound = -1;
    int worker = -1, cursor = 0;
    std::uint64_t attempts = 0, accepted = 0, reused = 0, fallback = 0, invalidated = 0;

    template<class Engine>
    void schedule(Engine& a, Time external) {
        ++attempts;
        auto& s = a.sys;
        const auto& c = a.changes;
        // No new arrival, reservation, transmission, cancellation or terminal.
        // All rival clocks from the previous proof still bound the next round.
        if (worker >= 0 && cursor == a.cursor && c.issued.empty() && c.hops.empty() &&
            c.finished.empty() && c.cancelled.empty() && c.moves.empty()) {
            const auto next = s.dst[worker].end;
            bound = std::min(bound, external);
            if (next > s.now && next < bound) {
                time = next;
                ++reused;
                return;
            }
        }
        worker = -1;
        time = -1;
        bound = external;
        cursor = a.cursor;
        if (!a.candidates.empty() || external <= s.now) {
            ++fallback;
            return;
        }
        auto offer = [&](Time t) { if (t >= 0) bound = std::min(bound,t); };
        offer(a.next_transition());
        if (a.cursor < s.in.count()) offer(s.get(a.cursor).ts);
        for (const auto& p : s.src) offer(p.end);
        for (const auto& w : a.wires) if (!w.queue.empty()) offer(w.queue.front().end);
        int lead = -1;
        for (int i = 0; i < int(s.dst.size()); ++i) {
            const auto& d = s.dst[i];
            // An idle grower can retry and emit a wait at another D's tick.
            if (d.retry || (d.end < 0 && !d.ready.empty())) {
                ++fallback;
                return;
            }
            if (d.end < 0) continue;
            if (lead < 0 || d.end < s.dst[lead].end) {
                if (lead >= 0) offer(s.dst[lead].end);
                lead = i;
            } else offer(d.end);
        }
        if (lead < 0 || s.dst[lead].end >= bound || !s.dst[lead].blocked.empty()) {
            ++fallback;
            return;
        }
        worker = lead;
        time = s.dst[lead].end;
    }

    // Call only after begin has opened the timestamp and cleared PdChanges.
    // A newly announced earlier external event invalidates the certificate.
    template<class Engine>
    bool retire(Engine& a) {
        auto& s = a.sys;
        if (time < 0) return false;
        if (time != s.now) {
            time = worker = -1;
            ++invalidated;
            return false;
        }
        time = -1;
        ++accepted;
        const auto old = s.vacant.size();
        a.retire_steps(s.dst[worker]);
        a.collect(old);
        // Offline D caches can become reclaimable at completion or at
        // a capacity failure, even between two explicit window transitions.
        if (!a.d_windows.empty()) a.reclaim();
        a.prepare_steps(worker);
        if (!a.d_windows.empty()) a.reclaim();
        auto& issued = a.changes.issued;
        std::sort(issued.begin(),issued.end(),[](const auto& x,const auto& y) { return x.serial < y.serial; });
        return true;
    }
};
} // namespace sf21
