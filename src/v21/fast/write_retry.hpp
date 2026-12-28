#pragma once
#include <cstdint>
namespace sf21 {

// A failed head has passed key lookup and evicted enough idle blocks.
// Only physical pages still locked by writes keep it from admission.
struct WriteRetry {
    bool enabled=false;
    int worker=-1, id=-1, slack=0;
    std::int64_t at=-1;
    std::uint64_t certified=0, cheap=0, probes=0;

    // Reuse only across consecutive pure write retirements of this decoder.
    // No completion, migration, cancellation or other change to the path.
    template<class Engine>
    void before(Engine& a,std::int64_t next) {
        auto& s=a.sys;
        if (at!=s.now || worker<0 || a.network || !a.templates.empty() ||
            !a.copying.empty() || !a.deadlines.empty() || !a.transitions.empty() ||
            !a.hosts[worker]->shared || !a.wires[1].queue.empty()) {
            worker=-1;
            return;
        }
        auto& wire=a.wires[0];
        if (wire.queue.empty() || wire.queue.front().end!=next ||
            wire.queue.front().kind!=decltype(wire.queue.front().kind)::Write || wire.destination.front().index!=worker ||
            wire.destination.front().migration || (a.cursor<s.in.count() && s.get(a.cursor).ts==next)) {
            worker=-1;
            return;
        }
        for (auto& p:s.src) if (p.end==next) { worker=-1; return; }
        for (auto& d:s.dst) if (d.end==next) { worker=-1; return; }
    }
    void certify(int d,int job,int free,std::int64_t now) {
        worker=d;
        id=job;
        slack=free;
        at=now;
        ++certified;
    }
    bool waiting(int d,int job,int writing,std::int64_t now) {
        ++probes;
        if (worker!=d || id!=job || writing<=slack || at==now) return false;
        at=now;
        ++cheap;
        return true;
    }
};
} // namespace sf21
