// Linux reference path. The same scalar Engine step owns the pool, the
// FCFS queue, all preemptions, token sampling and completion. Only the
// policy pool instantiates the four extension calls in sim.hpp.
#include "kernel.hpp"
#include "sampling.hpp"
#include "sim.hpp"
#include "policy20.h"
#include <dlfcn.h>
#include <filesystem>

namespace {
static_assert(P == 16);

template<class F> struct Plugin {
    void *library = nullptr;
    F function = nullptr;

    void load(const string &file, const char *symbol) {
        if (file == "-") return;
        library = dlopen(file.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!library) throw invalid_argument(dlerror());
        function = reinterpret_cast<F>(dlsym(library, symbol));
        if (!function) throw invalid_argument(string("missing plugin symbol ") + symbol);
    }
    ~Plugin() { if (library) dlclose(library); }
};

struct Events {
    ofstream file;
    i64 serial = 0, previous_ns = -1, seq = 0;
    void open(const string &name) {
        if (name == "-") return;
        file.exceptions(ios::badbit | ios::failbit);
        file.open(name, ios::binary);
        file << "event_id,time_ns,seq,kind,id,resource_id,amount,unit,cause\n";
    }
    void write(i64 now, const char *kind, int id, i64 value, const char *unit) {
        if (!file.is_open()) return;
        if (now != previous_ns) {
            if (now < previous_ns) throw logic_error("event time decreased");
            seq = 0;
            previous_ns = now;
        }
        file << serial++ << ',' << now << ',' << seq++ << ',' << kind << ',';
        if (id >= 0) file << id;
        file << ",0," << value << ',' << unit << ",\n";
    }
};

sf20_request request(const Row &a, const Req &r) {
    return {r.id, a.p, r.out, r.c, r.preempt, r.ts};
}

struct PolicyPool : Pool {
    using Pool::Pool;
    Plugin<decltype(&sf20_schedule)> scheduler;
    Plugin<decltype(&sf20_admit)> admission;
    Plugin<decltype(&sf20_predict)> model;
    Events log;
    const Stats *stats = nullptr;
    vector<sf20_request> running;
    vector<sf20_grant> plan;
    vector<sf20_shape> shapes;
    vector<int> expected, proposed;
    i64 schedules = 0, gates = 0, deferred = 0, estimates = 0, covered = 0;
    int observed = 0;

    template<class E> void plan20(E &e) {
        const auto &m = e.m;
        if (log.file.is_open()) {
            while (observed < e.idx) log.write(m.now, "queue", observed++, 1, "request");
            log.write(m.now, "round", -1, m.steps + 1, "round");
        }
        if (!scheduler.function || e.live.empty()) return;
        int n = int(e.live.size());
        running.clear();
        for (int j : e.live) running.push_back(request(e.in.rows[j], e.qs[j]));
        sf20_round snapshot{m.steps + 1, m.now, n, e.cfg.budget,
                            e.cfg.chunk == INT_MAX ? 0 : e.cfg.chunk, freeN,
                            int(e.wait.size()), running.data()};
        plan.assign(n, {-1, -1});
        ++schedules;
        if (scheduler.function(&snapshot, plan.data()))
            throw invalid_argument("Scheduler callback failed");
        // Validate against the engine, never against a plugin's snapshot.
        expected = e.live;
        proposed.clear();
        for (auto p : plan) proposed.push_back(p.id);
        sort(expected.begin(), expected.end());
        sort(proposed.begin(), proposed.end());
        if (expected != proposed)
            throw invalid_argument("Scheduler must return each running id exactly once");
        int room = e.cfg.budget, pages_left = freeN;
        for (auto [j, k] : plan) {
            auto &r = e.qs[j];
            int available = e.in.rows[j].p + r.out - r.c;
            if (k < int(room != 0) || k > min({room, e.cfg.chunk, available}))
                throw invalid_argument("Scheduler illegal token grant at id " + to_string(j));
            pages_left -= pages(r.c + k) - pages(r.c);
            if (pages_left < 0)
                throw invalid_argument("Scheduler exceeds available pages; preemption unsupported for custom grants");
            room -= k;
        }
        for (int i = 0; i < n; ++i) e.live[i] = plan[i].id;
    }

    int grant20(int slot, int original) const {
        return scheduler.function ? plan[slot].tokens : original;
    }

    template<class E> bool allow20(const E &e, int j, int h, int pinned, int k, int room) {
        if (!admission.function) return true;
        sf20_candidate c{e.m.steps + 1, e.m.now, request(e.in.rows[j], e.qs[j]),
                         int(e.live.size()), int(e.wait.size()), room, freeN, h, pinned, k};
        ++gates;
        int action = admission.function(&c);
        if (action != 0 && action != 1) throw invalid_argument("AdmissionPolicy expected 0 or 1");
        if (action == 0) {
            if (e.live.empty()) throw invalid_argument("AdmissionPolicy idle deferral cannot make progress");
            log.write(e.m.now, "defer", j, 1, "request");
            ++deferred;
        }
        return action == 1;
    }

    void adopt(const Row &a, Req &r, int hits) {
        int before = freeN;
        Pool::adopt(a, r, hits);
        log.write(stats->now, "admit", r.id, 1, "request");
        if (hits) log.write(stats->now, "hit", r.id, hits, "page");
        if (freeN < before) log.write(stats->now, "pin", r.id, before - freeN, "page");
    }
    void advance(const Row &a, Req &r, int k) {
        int added = pages(r.c + k) - pages(r.c);
        Pool::advance(a, r, k);
        if (added) log.write(stats->now, "reserve", r.id, added, "page");
        log.write(stats->now, "grant", r.id, k, "token");
    }
    void release(Req &r, bool apc) {
        int before = freeN;
        log.write(stats->now, r.end < 0 ? "preempt" : "finish", r.id, 1, "request");
        Pool::release(r, apc);
        log.write(stats->now, "release", r.id, freeN - before, "page");
    }

    template<class E> i64 price20(const E &e, int n, i64 ns) {
        if (model.function) {
            shapes.clear();
            for (int i = 0; i < n; ++i) {
                int j = e.live[i];
                auto &r = e.qs[j];
                shapes.push_back({e.in.rows[j].p, r.out, r.c - r.grant, r.grant});
            }
            sf20_batch batch{n, shapes.data()};
            sf20_cost estimate{-1, -1};
            ++estimates;
            if (model.function(&batch, &estimate))
                throw invalid_argument("PerformanceModel callback failed");
            if (estimate.ns <= 0 || (estimate.covered != 0 && estimate.covered != 1))
                throw invalid_argument("PerformanceModel expected positive ns and coverage 0 or 1");
            covered += estimate.covered;
            ns = estimate.ns;
            log.write(e.m.now, "coverage", -1, estimate.covered, "flag");
        }
        if (log.file.is_open()) {
            auto finish = time_after(e.m.now, ns);
            log.write(e.m.now, "duration", -1, ns, "ns");
            for (int i = 0; i < n; ++i) {
                int j = e.live[i];
                const auto &r = e.qs[j];
                if (!r.out && r.c == e.in.rows[j].p)
                    log.write(finish, "first", j, 1, "token");
            }
        }
        return ns;
    }
};

int integer(const char *s, int lo, int hi, const char *name) {
    string_view arg(s);
    int value;
    auto end = s + arg.size();
    auto [p, ec] = from_chars(s, end, value);
    if (ec != errc{} || p != end || value < lo || value > hi)
        throw invalid_argument(string("invalid ") + name);
    return value;
}

void check_input(const Input &in, const Conf &c) {
    if (in.rows.empty() || !in.size.empty())
        throw invalid_argument("policy requires nonempty external arrivals");
    if (any_of(in.widths.begin(), in.widths.end(), [](int w) { return w <= 0; }) ||
        accumulate(in.widths.begin(), in.widths.end(), i64(0)) != in.ids)
        throw invalid_argument("invalid shared identity ranges");
    i64 last = 0;
    for (const auto &a : in.rows) {
        if (a.ts < last || a.p < 1 || a.d < 1 || i64(a.p) + a.d > 524288 ||
            a.tree != -1 || !a.after.empty())
            throw invalid_argument("expected valid sorted external requests");
        if (a.shared > a.p / P || (!c.apc && a.shared))
            throw invalid_argument("only known prompt prefixes may be shared");
        last = a.ts;
    }
}

i64 p90(vector<i64> &v) {
    auto it = v.begin() + (v.size() * 9 - 1) / 10;
    nth_element(v.begin(), it, v.end());
    return *it;
}
}

int main(int argc, char **argv) try {
    if (argc != 13)
        throw invalid_argument("expected INPUT.kvt APC RESERVE BATCH BUDGET PAGES CHUNK SCHEDULER_SO|- ADMISSION_SO|- MODEL_SO|- REQUESTS|- EVENTS|-");
    ios::sync_with_stdio(false);
    Conf c{};
    c.rate = 1000000;
    c.apc = integer(argv[2], 0, 1, "APC");
    c.reserve = integer(argv[3], 0, 1, "reserve");
    c.batch = integer(argv[4], 1, MaxBatch, "batch");
    c.budget = integer(argv[5], c.batch, 65536, "budget");
    c.cap = integer(argv[6], 1, INT_MAX, "pages");
    c.chunk = integer(argv[7], 0, 65536, "chunk");
    if (!c.chunk) c.chunk = INT_MAX;
    c.jump = false;
    c.mode = 1;
    string input = argv[1], output = argv[11], events = argv[12];
    int magic;
    ifstream f(input, ios::binary);
    if (!input.ends_with(".kvt") || !f.read(reinterpret_cast<char *>(&magic), 4) || magic != page_magic)
        throw invalid_argument("expected a P16 KVT1 .kvt file");
    Input a(input, c.apc);
    check_input(a, c);
    a.plan(false);
    Engine<PolicyPool, Binary, OnFailure> engine(a, c);
    auto &pool = engine.pool;
    pool.stats = &engine.m;
    pool.scheduler.load(argv[8], "sf20_schedule");
    pool.admission.load(argv[9], "sf20_admit");
    pool.model.load(argv[10], "sf20_predict");
    if (output != "-" && events != "-" &&
        filesystem::weakly_canonical(output) == filesystem::weakly_canonical(events))
        throw invalid_argument("request and event paths must differ");
    for (auto &path : {output, events})
        if (path != "-" && filesystem::exists(path))
            throw invalid_argument("output already exists: " + path);
    pool.log.open(events);
    engine.run();
    if (pool.log.file.is_open()) pool.log.file.close();
    if (engine.m.done != a.count() || pool.freeN != c.cap)
        throw logic_error("incomplete drain");
    ofstream out;
    if (output != "-") {
        out.exceptions(ios::badbit | ios::failbit);
        out.open(output, ios::binary);
        out << "id,send,admit,first,finish,hit,preempt,computed\n";
    }
    vector<i64> ttft, e2e;
    for (const auto &r : engine.qs) {
        if (out.is_open())
            out << r.id << ',' << r.ts << ',' << r.admit << ',' << r.first << ',' << r.end
                << ',' << r.hits << ',' << r.preempt << ',' << r.computed << '\n';
        ttft.push_back(r.first - r.ts);
        e2e.push_back(r.end - r.ts);
    }
    if (out.is_open()) out.close();
    auto &m = engine.m;
    cout << "{\"schema_version\":1,\"requests\":" << m.done << ",\"steps\":" << m.steps
         << ",\"last_finish_ns\":" << m.now << ",\"p90_ttft\":" << p90(ttft)
         << ",\"p90_e2e\":" << p90(e2e) << ",\"computed\":" << m.computed
         << ",\"hit\":" << m.hits << ",\"preempt\":" << m.evict
         << ",\"min_free\":" << m.min_free << ",\"free_at_drain\":" << pool.freeN
         << ",\"scheduler_calls\":" << pool.schedules << ",\"admission_calls\":" << pool.gates
         << ",\"deferred\":" << pool.deferred << ",\"model_calls\":" << pool.estimates
         << ",\"covered_steps\":" << (pool.estimates ? to_string(pool.covered) : "null")
         << ",\"event_rows\":" << pool.log.serial << "}\n";
} catch (const exception &e) {
    cerr << "policy: " << e.what() << '\n';
    return 2;
}
