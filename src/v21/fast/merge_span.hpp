#pragma once
#include "pd_span.hpp"
#include <climits>

namespace sf21 {

// Each piece is a local sequence of pure retirements, possibly including a
// round already in flight at proposal_ns. No decoder changes at proposal time.
struct PdMerge {
    using Time = std::int64_t;
    Time proposal_ns, stop_ns, end_ns;
    std::vector<PdSpan> pieces;

    // Merge equal timestamps before emitting. Every emitted timestamp already
    // costs O(D) in the mandatory resource log. Keep O(D) counters, no trace.
    template<class Emit>
    void skipped_snapshots(int decoders, Emit&& emit) const {
        std::vector<int> delta(decoders);
        for (;;) {
            Time next = end_ns;
            for (const auto& p : pieces) {
                int k = delta[p.members.front().worker];
                if (k < p.rounds) next = std::min(next, p.start_ns + p.elapsed(k+1));
            }
            if (next == end_ns) return;
            for (const auto& p : pieces) {
                int& k = delta[p.members.front().worker];
                if (k < p.rounds && p.start_ns + p.elapsed(k+1) == next) ++k;
            }
            emit(next, [&](int d) { return delta[d]; });
        }
    }

    // Called by begin(end_ns), before opening the normal retirement phase.
    // Endpoints equal to end_ns go through the regular retire/dispatch loop.
    // Earlier ones require a local successor launched at the *local* time.
    template<class System>
    void apply(System& sys, Time now) const {
        if (sys.now != proposal_ns || now != end_ns)
            throw std::logic_error("replan asynchronous PD before an earlier event");
        for (const auto& p : pieces) {
            auto& d = sys.dst[p.members.front().worker];
            d.span = p.rounds;
            d.end = p.start_ns + p.elapsed(p.rounds);
            if (d.end == end_ns) continue;
            sys.now = d.end;
            sys.retire(d);
            sys.dispatch(d);
            if (d.end < stop_ns) throw std::logic_error("incomplete PD merge prefix");
        }
        sys.now = proposal_ns;
    }
};

// The caller has already bounded external_ns by every window transition,
// cancellation (including deferred releases), and external calendar event.
template<class Engine>
std::optional<PdMerge> merge_pd(Engine& a, std::int64_t external_ns, int quiet) {
    auto& s = a.sys;
    if (a.clock || s.fees || s.mode != decltype(s.mode)::Step || quiet < 2 ||
        external_ns <= s.now || s.dst.size() < 2) return std::nullopt;
    auto stop = external_ns;
    auto offer = [&](std::int64_t t) { if (t >= 0) stop = std::min(stop,t); };
    if (a.cursor < s.in.count()) offer(s.get(a.cursor).ts);
    for (const auto& p : s.src) offer(p.end);
    for (const auto& wire : a.wires)
        if (!wire.queue.empty()) offer(wire.queue.front().end);

    // Cut ALL clocks before the first uncertified retirement on ANY clock.
    // A ready job that arrived since the current launch may change membership
    // even though none of the old members finishes at that retirement.
    int clocks = 0;
    for (const auto& d : s.dst) {
        if (d.end < 0 || d.end >= stop) continue;
        if (d.span != 1 || (!d.ready.empty() && int(d.active.size()) < d.width)) {
            offer(d.end);
            continue;
        }
        ++clocks;
        int limit = quiet < INT_MAX ? quiet+1 : INT_MAX;
        for (const auto& m : d.active)
            limit = std::min(limit, static_cast<int>(m.due - d.round));
        PdSpan probe{d.start,d.first_cost,int(d.active.size()),limit,{}};
        if (probe.before(stop) == limit) offer(d.start + probe.elapsed(limit));
    }
    if (clocks < 2) return std::nullopt;

    PdMerge result{s.now,stop,s.now,{}};
    auto earliest = stop;
    for (int i = 0; i < int(s.dst.size()); ++i) {
        const auto& d = s.dst[i];
        if (d.end < 0 || d.end >= stop) continue;
        PdSpan p{d.start,d.first_cost,int(d.active.size()),quiet,{}};
        p.rounds = p.before(stop);
        p.members.reserve(d.active.size());
        for (const auto& m : d.active) {
            const auto& j = *m.j;
            const int outputs = j.a.d - static_cast<int>(m.due - d.round);
            p.members.push_back({i,j.id,j.a.p + outputs-1,outputs,d.round});
        }
        earliest = std::min(earliest,d.end);
        result.end_ns = std::max(result.end_ns,d.start + p.elapsed(p.rounds));
        result.pieces.push_back(std::move(p));
    }
    if (result.pieces.size() < 2 || result.end_ns <= earliest) return std::nullopt;
    return result;
}
} // namespace sf21
