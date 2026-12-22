// Stable-cohort comparison with the product's real array engine.
// The public algorithm is independently implemented from the mechanism in
// FastDecodeInstance (disagg_sim/sim.py, f2d8207). See README.md for scope.
#include "kernel.hpp"
#include "ledger.hpp"
#include "sampling.hpp"
#include "length_only.hpp"
#include "range.hpp"
#include "segments.hpp"
#include "memory.hpp"
#include "plan.hpp"
#include "strong.hpp"
#include "layout.hpp"
#include "fuse.hpp"
#include "index5.hpp"
#include "front.hpp"
#include "hot.hpp"
#include "chunk.hpp"
#include "adaptive.hpp"
#include "epoch.hpp"

namespace {
constexpr int Width = 64, Blocks = 131072, Budget = 65536;

// Stable cohorts have no arrivals after the first token. No step-end table
// is needed when only request summaries are requested.
template<bool ClosedForm>
void heap_decode(Array8 &e) {
    using Expiration = pair<int,int>;
    priority_queue<Expiration,vector<Expiration>,greater<Expiration>> due;
    i64 context = 0;
    int reserved = 0;
    for (int j : e.live) {
        const auto &a = e.in.rows[j];
        const auto &r = e.qs[j];
        assert(r.first == e.m.now && r.out == 1);
        context += a.p + r.out;
        reserved += a.p + a.d;
        due.emplace(a.d-r.out, j);
    }
    assert(reserved <= Blocks*P);
    int round = 0, horizon = 16;
    while (!due.empty()) {
        const int k = min(horizon,due.top().first-round);
        const i64 b = due.size();
        if constexpr (ClosedForm) {
            e.m.now += k*(5000000+40000*b+context) + b*k*(k-1)/2;
            context += b*k;
        } else {
            for (int t=0; t<k; ++t) {
                e.m.now += 5000000+40000*b+context;
                context += b;
            }
        }
        round += k;
        horizon = min(4096,2*horizon);
        while (!due.empty() && due.top().first == round) {
            int j = due.top().second;
            due.pop();
            const auto &a = e.in.rows[j];
            auto &r = e.qs[j];
            context -= a.p + a.d;
            reserved -= a.p + a.d;
            r.end = e.m.now;
            r.out = a.d;
            r.computed += round;
            ++e.m.done;
        }
    }
    assert(reserved==0 && context==0);
    e.m.steps += round;
}

i64 cpu_ns() {
    timespec t{};
    clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t);
    return i64(t.tv_sec)*1000000000+t.tv_nsec;
}
}

int main(int argc, char **argv) {
    strong_width = 16384;
    if (argc!=4) throw invalid_argument("decode {R|C|P|S|F} INPUT OUTPUT");
    const string mode(argv[1]);
    Input source(argv[2], true, true);
    assert(!source.rows.empty() && source.rows.size()%Width == 0);
    ofstream out;
    out.exceptions(ios::failbit|ios::badbit);
    out.open(argv[3]);
    out << "id,send,admit,first,finish,hit,preempt,computed\n";
    i64 wall = 0, cpu = 0, rounds = 0, visits = 0, skipped = 0, tokens = 0, jumps = 0;
    for (int base=0; base<int(source.rows.size()); base+=Width) {
        Input a;
        int pages_needed = 0, prompt = 0;
        for (int j=0; j<Width; ++j) {
            const auto &r = source.rows[base+j];
            assert(r.tree==-1 && r.ts==0 && r.shared==0 && r.d>1);
            a.rows.push_back(r);
            a.arrivals.push_back(j);
            pages_needed += pages(r.p+r.d);
            prompt += r.p;
            tokens += r.d-1;
        }
        assert(pages_needed<=Blocks && prompt<=Budget);
        auto write = [&](const auto &e){
            assert(e.m.done==Width && e.m.evict==0 && e.m.hits==0);
            rounds += e.m.steps-1;
            skipped += e.m.skipped;
            jumps += e.m.jumps;
            visits += e.m.visits;
            for (auto &r : e.qs) {
                const auto &row = a.rows[r.id];
                assert(r.computed==row.p+row.d-1 && r.out==row.d);
                out << base+r.id << ',' << r.ts << ',' << r.admit << ',' << r.first << ',' << r.end
                    << ',' << r.hits << ',' << r.preempt << ',' << r.computed << '\n';
            }
        };
        Conf cfg{1000000,Blocks,Width,Budget,1,0,82,0};
        if (mode=="R") {
            cfg.mode=1;
            cfg.jump=false;
            Reference8 ref(a,cfg);
            ref.run();
            write(ref);
            continue;
        }
        cfg.jump = mode!="C";
        cfg.registration=Conf::Depth;
        cfg.suppress=cfg.gap=true;
        Array8 engine(a,cfg);
        engine.drain();
        engine.step<false>();
        assert(engine.live.size()==Width && engine.wait.empty());
        auto c0 = cpu_ns();
        auto t0 = Clock::now();
        if (mode=="P") heap_decode<false>(engine);
        else if (mode=="S") heap_decode<true>(engine);
        else if (mode=="F" || mode=="C") engine.run();
        else throw invalid_argument(mode);
        wall += chrono::duration_cast<chrono::nanoseconds>(Clock::now()-t0).count();
        cpu += cpu_ns()-c0;
        write(engine);
    }
    out.close();
    cout << "{\"mode\":\"" << mode << "\",\"n\":" << source.rows.size()
         << ",\"cohort_size\":" << Width << ",\"decode_rounds\":" << rounds
         << ",\"decode_tokens\":" << tokens << ",\"segment_wall_ns\":" << wall
         << ",\"segment_cpu_ns\":" << cpu << ",\"array_jump_rounds\":" << skipped
         << ",\"array_jumps\":" << jumps << ",\"engine_visits\":" << visits << "}\n";
}
