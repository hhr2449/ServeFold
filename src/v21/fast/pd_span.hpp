#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <vector>

namespace sf21 {

// One outcome per scheduling attempt. Counts describe proposals, before
// a caller shortens one in response to an earlier external announcement.
struct PdFoldStats {
    std::uint64_t calls = 0, no_bound = 0, other_clock = 0, idle = 0;
    std::uint64_t in_flight = 0, unequal_clocks = 0, due = 0, interrupted = 0;
    std::uint64_t folded = 0, rounds = 0, skipped = 0;
};

// Position-clock step mode of the V21 PdEngine. A group contains only D
// workers with identical round boundaries. Never retain native Job pointers.
struct PdSpan {
    using Time = std::int64_t;
    struct Member {
        int worker, id, past, outputs;
        Time round;
    };
    Time start_ns, first_cost;
    int width, rounds;
    std::vector<Member> members;

    Time elapsed(int k) const {
        return first_cost * k + Time(k) * (k - 1) / 2 * width;
    }

    // Largest certified prefix whose last retirement is strictly before T.
    // A rejected forecast may exceed int64 even when the chosen one fits.
    int before(Time stop_ns) const {
        if (stop_ns <= start_ns) return 0;
        const Time budget = stop_ns - start_ns - 1;
        int lo = 0, hi = static_cast<int>(std::min<Time>(rounds, budget / first_cost));
        while (lo < hi) {
            const int k = hi - (hi - lo) / 2;
            if (Time(k) * (k - 1) / 2 <= (budget - first_cost * k) / width) lo = k;
            else hi = k - 1;
        }
        return lo;
    }

private:
    template<class Engine>
    friend std::optional<PdSpan> fold_pd(Engine&, Time, int, PdFoldStats*);

    template<class System>
    void install(System& sys, int expected, int count) {
        if (sys.now != start_ns) throw std::logic_error("expired PD span");
        for (const auto& m : members) {
            const auto& d = sys.dst[m.worker];
            if (d.round != m.round || d.span != expected)
                throw std::logic_error("stale PD span");
        }
        const Time end = start_ns + elapsed(count);
        int previous = -1;
        for (const auto& member : members) {
            if (member.worker == previous) continue;
            previous = member.worker;
            auto& d = sys.dst[previous];
            d.span = count;
            d.end = end;
        }
        rounds = count;
    }

public:
    // Before the next begin only. A newly announced earlier event can
    // restore the already launched first round, never cancel its cost.
    template<class System>
    void shorten(System& sys, Time stop_ns) {
        install(sys, rounds, std::max(1, before(stop_ns)));
    }

    // C's per-timestamp resource log includes quiet intermediate retirements.
    // All values other than the grouped workers' round counters stay fixed.
    template<class Emit>
    void skipped_snapshots(Emit&& emit) const {
        for (int k = 1; k < rounds; ++k) {
            emit(start_ns + elapsed(k), [this, k](int worker) {
                if (members.front().worker == members.back().worker)
                    return worker == members.front().worker ? k : 0;
                auto it = std::lower_bound(members.begin(), members.end(), worker,
                    [](const Member& m, int d) { return m.worker < d; });
                return it != members.end() && it->worker == worker ? k : 0;
            });
        }
    }

    // Replay pure grants in D index and active-list order. The member's
    // past and outputs are the values BEFORE this one-token grant.
    template<class Emit>
    void expand(Emit&& emit) const {
        for (int i = 0; i < rounds; ++i) {
            const Time start = start_ns + elapsed(i), end = start_ns + elapsed(i + 1);
            for (const auto& m : members)
                emit(m.worker, m.round + i + 1, m.id, m.past + i, m.outputs + i, start, end);
        }
    }
};

// Call inside PdEngine::schedule AFTER every P launch and D dispatch.
// external_ns includes every non-PD interrupt; quiet bounds stable rounds
// before any additional per-round action. Pass zero if stability is unknown.
template<class Engine>
std::optional<PdSpan> fold_pd(Engine& a, std::int64_t external_ns, int quiet, PdFoldStats* stats) {
    auto& s = a.sys;
    if (stats) ++stats->calls;
    auto reject = [stats](std::uint64_t PdFoldStats::*reason) {
        if (stats) ++(stats->*reason);
        return std::nullopt;
    };
    if (a.clock || s.fees || s.mode != decltype(s.mode)::Step)
        return reject(&PdFoldStats::other_clock);
    if (quiet < 2 || external_ns <= s.now) return reject(&PdFoldStats::no_bound);

    auto stop = external_ns;
    auto offer = [&](std::int64_t t) { if (t >= 0) stop = std::min(stop, t); };
    if (a.cursor < s.in.count()) offer(s.get(a.cursor).ts);
    for (const auto& p : s.src) offer(p.end);
    for (const auto& wire : a.wires)
        if (!wire.queue.empty()) offer(wire.queue.front().end);

    // Only the earliest D can skip a step without hiding a change to
    // resources().rounds from another timestamp. Equal clocks can advance together.
    int lead = -1;
    const int n = static_cast<int>(s.dst.size());
    for (int i = 0; i < n; ++i) {
        const auto end = s.dst[i].end;
        if (end >= 0 && (lead < 0 || end < s.dst[lead].end)) lead = i;
    }
    if (lead < 0) return reject(&PdFoldStats::idle);
    const auto& first = s.dst[lead];
    if (first.end >= stop) return reject(&PdFoldStats::interrupted);
    if (first.start != s.now || first.span != 1) return reject(&PdFoldStats::in_flight);
    PdSpan result{s.now, first.first_cost, static_cast<int>(first.active.size()), quiet, {}};
    std::size_t member_count = 0;
    for (const auto& d : s.dst) {
        if (d.end != first.end) {
            offer(d.end);
            continue;
        }
        if (d.start != s.now || d.span != 1 || d.active.size() != first.active.size())
            return reject(&PdFoldStats::unequal_clocks);
        member_count += d.active.size();
        for (const auto& m : d.active)
            result.rounds = std::min(result.rounds, static_cast<int>(m.due - d.round - 1));
        if (result.rounds < 2) return reject(&PdFoldStats::due);
    }
    result.rounds = result.before(stop);
    if (result.rounds < 2) return reject(&PdFoldStats::interrupted);

    result.members.reserve(member_count);
    for (int i = 0; i < n; ++i) {
        const auto& d = s.dst[i];
        if (d.end != first.end) continue;
        for (const auto& m : d.active) {
            const auto& j = *m.j;
            const int outputs = j.a.d - static_cast<int>(m.due - d.round);
            result.members.push_back({i, j.id, j.a.p + outputs - 1, outputs, d.round});
        }
    }
    result.install(s, 1, result.rounds);
    if (stats) {
        ++stats->folded;
        stats->rounds += result.rounds;
        stats->skipped += result.rounds - 1;
    }
    return result;
}

template<class Engine>
std::optional<PdSpan> fold_pd(Engine& a, std::int64_t external_ns, int quiet) {
    return fold_pd(a, external_ns, quiet, nullptr);
}

} // namespace sf21
