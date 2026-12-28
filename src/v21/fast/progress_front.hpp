#pragma once
#include "two_front.hpp"

namespace sf21 {

// Facts produced by settle(), never a prediction of a future packet time.
struct DeviceWake {
    int first=-1, second=-1;
    bool global=false;
    void decoder(int i) {
        if (first<0) first=i;
        else if (second<0) {
            second=i;
            if (second<first) std::swap(first,second);
        } else global=true;
    }
};

struct ProgressFrontier : TwoFrontier {
    Time until=-1;
    std::uint64_t quiet=0, boundary=0, busy=0, mixed=0;
    bool ready=false;

    template<class Engine>
    void limit(Engine& a,Time external) {
        until=external;
        const auto change=a.next_transition();
        if (change>=0) until=std::min(until,change);
        cursor=a.cursor;
        if (cursor<a.sys.in.count()) until=std::min<Time>(until,a.sys.get(cursor).ts);
        ready=a.candidates.empty();
    }

    // Fused with the mandatory post-schedule owner walk. No extra scan.
    template<class Decoder>
    void observe(const Decoder& d) {
        if (d.retry || (d.end<0 && !d.ready.empty())) ready=false;
    }

    template<class Engine>
    bool after(Engine& a,const DeviceWake& wake) {
        const auto now=a.sys.now;
        ++attempts;
        if (now>=until || cursor!=a.cursor ||
            (!a.deadlines.empty() && a.deadlines.begin()->first<=now)) ++boundary;
        else if (wake.global) ++mixed;
        else if (!ready || !a.candidates.empty() ||
                 (wake.first>=0 && !a.sys.dst[wake.first].blocked.empty()) ||
                 (wake.second>=0 && !a.sys.dst[wake.second].blocked.empty())) ++busy;
        else if (wake.first<0) {
            ++quiet;
            ++accepted;
            return true;
        } else {
            // Only consume settled D completions. Never leave a forecast for next_ns().
            time=now;
            worker=wake.first;
            peer=wake.second;
            const bool done=TwoFrontier::retire(a);
            worker=peer=-1;
            return done;
        }
        ++fallback;
        return false;
    }
};
} // namespace sf21
