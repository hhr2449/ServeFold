#pragma once
#include "feedback.hpp"
#include <utility>

namespace sf21 {

// Two already paid D batches may alternate or tie before any third event.
// Inherit the public counters and the invalidation fields used by cancel_at.
struct TwoFrontier : FeedbackFrontier {
    int peer = -1;
    std::uint64_t ties = 0, switches = 0;

    template<class Engine>
    void schedule(Engine& a, Time external) {
        ++attempts;
        auto& s = a.sys;
        const auto& c = a.changes;
        auto end = [&](int i) { return s.dst[i].end; };
        auto earlier = [&](int i, int j) {
            return std::pair{end(i),i} < std::pair{end(j),j};
        };
        // Both tracked workers must still be active. In a paired deployment
        // their P partners therefore could not have launched in this schedule.
        if (worker >= 0 && cursor == a.cursor && c.issued.empty() && c.hops.empty() &&
            c.finished.empty() && c.cancelled.empty() && c.moves.empty() &&
            end(worker) > s.now && (peer < 0 || end(peer) > s.now)) {
            bound = std::min(bound,external);
            const bool swap = peer >= 0 && earlier(peer,worker);
            const Time next = end(swap ? peer : worker);
            if (next < bound) {
                if (swap) { std::swap(worker,peer); ++switches; }
                time = next;
                ++reused;
                return;
            }
        }
        worker = peer = -1;
        time = -1;
        bound = external;
        cursor = a.cursor;
        if (!a.candidates.empty() || external <= s.now) { ++fallback; return; }
        auto offer = [&](Time t) { if (t >= 0) bound = std::min(bound,t); };
        offer(a.next_transition());
        if (a.cursor < s.in.count()) offer(s.get(a.cursor).ts);
        for (const auto& p : s.src) offer(p.end);
        for (const auto& w : a.wires) if (!w.queue.empty()) offer(w.queue.front().end);
        int first = -1, second = -1;
        for (int i = 0; i < int(s.dst.size()); ++i) {
            const auto& d = s.dst[i];
            // An idle queue may emit a visible grow retry. A paired P
            // holding the same compute lane rules that retry out until P.end.
            if (d.retry || (d.end < 0 && !d.ready.empty() &&
                            !(a.paired && s.src[i].end >= 0))) {
                ++fallback;
                return;
            }
            if (d.end < 0) continue;
            if (!d.blocked.empty()) { offer(d.end); continue; }
            int candidate = i;
            if (first < 0 || earlier(candidate,first)) std::swap(candidate,first);
            if (candidate < 0) continue;
            if (second < 0 || earlier(candidate,second)) std::swap(candidate,second);
            if (candidate >= 0) offer(end(candidate));
        }
        if (first < 0 || end(first) >= bound) { ++fallback; return; }
        worker = first;
        peer = second;
        time = end(first);
    }

    template<class Engine>
    bool retire(Engine& a) {
        if (time < 0) return false;
        auto& s = a.sys;
        // The single-retirement path also handles early invalidation.
        if (time != s.now || peer < 0 || s.dst[peer].end != s.now)
            return FeedbackFrontier::retire(a);
        // At a tie the order is D index, collect once, then prepare in
        // index order. Preparing the first before retiring the second
        // would consume feedback and reserve pages out of order.
        time = -1;
        ++accepted;
        ++ties;
        const auto old = s.vacant.size();
        a.retire_steps(s.dst[worker]);
        a.retire_steps(s.dst[peer]);
        a.collect(old);
        if (!a.d_windows.empty()) a.reclaim();
        a.prepare_steps(worker);
        a.prepare_steps(peer);
        if (!a.d_windows.empty()) a.reclaim();
        auto& issued = a.changes.issued;
        std::sort(issued.begin(),issued.end(),[](const auto& x,const auto& y) { return x.serial < y.serial; });
        return true;
    }
};
} // namespace sf21
