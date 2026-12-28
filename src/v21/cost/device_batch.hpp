#pragma once

#include "device_run.hpp"
#include "wire_routes.hpp"

namespace sf21 {

// One copy per busy (stage,worker). The caller owns the branch's engine,
// path table and output stream. No task holds a pointer back into a parent.
class DeviceBatch {
    using Ns = std::int64_t;
    DeviceRun run_;
    std::map<Ns, int> inflight_;
    std::vector<Ns> serials_;

public:
    const Ns start_ns;                 // after any paid serial draft
    const std::uint64_t round;
    const char stage;
    const int worker;

    DeviceBatch(DevicePlan plan, Ns start, std::uint64_t id, char side, int index)
        : run_(std::move(plan), start), serials_(run_.nodes().size(), -1),
          start_ns(start), round(id), stage(side), worker(index) {}

    const DeviceRun& run() const { return run_; }
    Ns serial(int node) const { return serials_.at(node); }

    static constexpr auto header =
        "round,stage,worker,node,rank,serial,start_ns,end_ns,compute_ns,bytes,after\n";
    void write_nodes(std::ostream& out) const {
        if (!run_.done()) throw std::logic_error("unfinished device round");
        int i = 0;
        for (const auto& n : run_.nodes()) {
            out << round << ',' << stage << ',' << worker << ',' << i << ',' << n.rank
                << ',' << serials_[i] << ',' << n.start_ns << ',' << n.end_ns
                << ',' << n.ns << ',' << n.wire.bytes << ',';
            bool first = true;
            for (int p : n.after) {
                if (!first) out << ' ';
                first = false;
                out << p;
            }
            out << '\n';
            ++i;
        }
    }

    // PdClock on admission and PdProgress on receipt / local event.
    // Positive delta means local work, -1 means network only, 0 retires.
    template<class Engine>
    Ns advance(Engine& pd, const WireRoutes& routes, Ns now, std::span<const Ns> delivered = {}) {
        if (now < start_ns && delivered.empty()) return start_ns - now;
        std::vector<int> receipts;
        for (Ns id : delivered) {
            auto it = inflight_.find(id);
            if (it == inflight_.end()) throw std::logic_error("unknown device serial");
            receipts.push_back(it->second);
            inflight_.erase(it);
        }
        for (auto [i, w] : run_.advance(now, receipts)) {
            const Ns id = pd.send_wire(routes.path(stage, worker, w.src, w.dst), w.bytes);
            if (!inflight_.emplace(id, i).second) throw std::logic_error("duplicate device serial");
            serials_[i] = id;
        }
        if (run_.done()) return 0;
        return run_.next_ns() == std::numeric_limits<Ns>::max() ? -1 : run_.next_ns() - now;
    }

    // Preserve wire.csv. First hop is submitted at ready_ns. Physical
    // transmission, setup and byte progress are sourced only from D's slices.
    void write_wire(std::ostream& log) const {
        if (!run_.done()) throw std::logic_error("unfinished device round");
        int i = 0;
        for (const auto& n : run_.nodes()) {
            const auto& w = n.wire;
            if (w.bytes) {
                constexpr const char* kinds[] = {"reduce", "activation", "dispatch", "combine"};
                log << round << ',' << serials_[i] << ',' << kinds[int(w.kind)] << ',' << w.phase
                    << ',' << w.src << ',' << w.dst << ',' << w.ready_ns << ',' << w.bytes
                    << ',' << n.start_ns << ',' << n.end_ns << '\n';
            }
            ++i;
        }
    }
};

} // namespace sf21
