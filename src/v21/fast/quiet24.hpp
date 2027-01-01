#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>
#include <numeric>
#include <vector>

namespace sf21 {
// Exclusive to the fixed-price, direct live24 driver after schedule().
// Per-member grants are invariant until one member leaves. Each affected
// D worker retains its last actual retirement at or before the horizon.
struct Quiet24 {
    // Only the requests sink omits per-tick waits. Compact still publishes them.
    bool omit_waits=false;
    struct Group { std::int64_t next,period; };
    std::vector<std::pair<int,int>> jobs;
    std::int64_t frames=0,batches=0;
};

// For three calendars, count every repeated tick once per later calendar.
// Then add back repeated retained ticks. Each next is the first tick after
// now, so a congruence hit after now cannot precede that calendar's next.
inline bool quiet_three24(Quiet24::Group* g, std::int64_t through, std::int64_t& frames) {
    using I=std::int64_t;
    if (g[0].period>g[1].period) std::swap(g[0],g[1]);
    if (g[1].period>g[2].period) std::swap(g[1],g[2]);
    if (g[0].period>g[1].period) std::swap(g[0],g[1]);
    for (int i=1;i<3;++i) {
        const auto [first,period]=g[i];
        if (first>through) continue;
        const I end=(through-first)/period;
        const I last=first+end*period;
        I cycle=1;
        bool match=false, retained=false;
        for (int j=0;j<i;++j) {
            const auto [prev,h]=g[j];
            if (prev>through) continue;
            const I common=std::gcd(period,h);
            if ((first-prev)%common!=0) continue;
            match=true;
            const I stride=h/common;
            const I factor=stride/std::gcd(stride,cycle);
            if (factor>16/cycle) return false;
            cycle*=factor;
            retained|=last==prev+(through-prev)/h*h;
        }
        if (!match) continue;
        for (I r=0;r<cycle && r<=end;++r) {
            const I tick=first+r*period;
            for (int j=0;j<i;++j) {
                if (tick<g[j].next || (tick-g[j].next)%g[j].period!=0) continue;
                frames-=1+(end-r)/cycle;
                break;
            }
        }
        if (retained) ++frames;
    }
    return true;
}

template<class State>
bool quiet24(State& a, std::int64_t external, Quiet24& run) {
    using I=std::int64_t;
    auto& s=a.sys;
    if (!a.live_terminals || a.open || a.generation || a.paired || a.redirect ||
        a.progress || !a.flow || a.flow->size() || !a.pools.empty() ||
        a.next_probe>=0 || !a.source_acks.empty() || !a.copying.empty() ||
        !a.p_windows.empty() || !a.d_windows.empty()) return false;
    for (const auto& q:a.inbox) if (!q.empty()) return false;
    for (const auto& link:a.wires) if (!link.queue.empty()) return false;
    I through=std::numeric_limits<I>::max()-1;
    auto stop=[&](I t){ if(t>=0) through=std::min(through,t-1); };
    stop(external);
    stop(a.next_transition());
    for (const auto& p:s.src) {
        if (p.end<0 && (!p.wait.empty() || !p.active.empty())) return false;
        stop(p.end);
    }
    // Distinct equal-period phases cannot intersect. For unequal periods,
    // subtract overlaps only with bounded work for two or three calendars.
    Quiet24::Group groups[4];
    int count=0;
    bool overlaps=false;
    for (const auto& d:s.dst) {
        if (d.retry) return false;
        // At a nonterminal retirement a full active set stays full.
        // Step has >= width non-ready owners. Poll has zero opportunities.
        // Both probes stop before touching the head or issuing a transfer.
        if (a.step_receiver() && !d.blocked.empty() &&
            (!run.omit_waits || int(d.active.size())!=d.width)) return false;
        if (d.end<0) continue;
        const I period=d.first_cost;
        if (d.span!=1 || d.active.empty() || d.start>s.now || d.end<=s.now ||
            d.end-d.start!=period || (!d.ready.empty() && int(d.active.size())<d.width))
            return false;
        int g=0;
        for (;g<count;++g)
            if (period==groups[g].period && d.end==groups[g].next) break;
        if (g==count) {
            if (count==4 || (count==3 && overlaps)) return false;
            for (int i=0;i<count;++i) {
                auto [next,h]=groups[i];
                if (period!=h && (d.end-next)%std::gcd(period,h)==0) {
                    if (count==3) return false;
                    overlaps=true;
                }
            }
            groups[count++]={d.end,period};
        }
        for (auto m:d.active) {
            const I left=m.due-d.round;
            if (left<=1 || (a.decode_first && left==m.j->a.d)) return false;
            auto it=a.stops.find(m.j->id);
            if (it!=a.stops.end() && it->second.requested<=s.now) return false;
            // Include the first terminal, but never evaluate an overflowing
            // future time. Terminal ties are handled by ordinary begin().
            if (d.end<=through && left-1<=(through-d.end)/period)
                through=d.end+(left-1)*period;
        }
    }
    run.frames=0;
    for (int i=0;i<count;++i)
        if (through>groups[i].next)
            run.frames+=(through-groups[i].next)/groups[i].period;
    if (run.frames<8) return false;
    if (overlaps && count==3) {
        if (run.frames<64 || !quiet_three24(groups,through,run.frames)) return false;
    } else if (overlaps) {
        // Union(all ticks) minus union(retained last ticks). Work is bounded
        // by the shorter period in reduced units. No product of two periods.
        auto fast=groups[0], slow=groups[1];
        if (fast.period>slow.period) std::swap(fast,slow);
        const I cycle=fast.period/std::gcd(fast.period,slow.period);
        if (cycle>16 || run.frames<64) return false;
        if (through>=slow.next && through>=fast.next) {
            const I end=(through-slow.next)/slow.period;
            for (I i=0;i<cycle && i<=end;++i) {
                const I tick=slow.next+i*slow.period;
                if ((tick-fast.next)%fast.period!=0) continue;
                run.frames-=1+(end-i)/cycle;
                const I last=slow.next+end*slow.period;
                if ((through-fast.next)/fast.period*fast.period+fast.next==last)
                    ++run.frames;
                break;
            }
        }
    }
    run.jobs.clear();
    run.batches=0;
    for (auto& d:s.dst) {
        if (d.end<0 || d.end>=through) continue;
        const int n=int((through-d.end)/d.first_cost);
        if (!n) continue;
        for (auto m:d.active) run.jobs.emplace_back(m.j->id,n);
        run.batches+=n;
        d.span=n+1;
        d.end+=I(n)*d.first_cost;
        d.visits+=2*I(n)*I(d.active.size());
        d.segments+=n;
        if (a.step_receiver() && !d.blocked.empty()) d.probes+=n;
    }
    s.loops+=run.frames;
    return true;
}
} // namespace sf21
