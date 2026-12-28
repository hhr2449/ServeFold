#pragma once

#include "wire.hpp"
#include <fstream>
#include <map>
#include <string>
#include <tuple>
#include <vector>

namespace sf21 {

// Local device edges are mapped to link IDs of the existing PD topology.
// The caller retains the engine, mapping and log for the duration of schedule().
class WireRoutes {
    using Edge = std::tuple<char, int, int, int>;
    std::map<Edge, std::vector<int>> paths_;

public:
    static constexpr auto header =
        "round,serial,kind,phase,src,dst,ready_ns,bytes,start_ns,end_ns\n";

    explicit WireRoutes(const std::string& file) {
        std::ifstream in(file);
        if (!in) throw std::runtime_error("cannot open device routes: " + file);
        while (!(in >> std::ws).eof()) {
            char stage;
            int worker, src, dst, count;
            if (!(in >> stage >> worker >> src >> dst >> count) ||
                (stage != 'P' && stage != 'D') || worker < 0 ||
                src < 0 || dst < 0 || src == dst || count < 1)
                throw std::invalid_argument("invalid device route");
            auto [it, fresh] = paths_.try_emplace({stage, worker, src, dst});
            if (!fresh) throw std::invalid_argument("duplicate device route");
            for (int i = 0; i < count; ++i) {
                int link;
                if (!(in >> link) || link < 0) throw std::invalid_argument("invalid device link ID");
                it->second.push_back(link);
            }
        }
        if (paths_.empty()) throw std::invalid_argument("empty device routes");
    }

    const std::vector<int>& path(char stage, int worker, int src, int dst) const & {
        auto it = paths_.find({stage, worker, src, dst});
        if (it == paths_.end()) throw std::invalid_argument("unmapped device edge");
        return it->second;
    }

    template<class Engine>
    ReserveWire bind(Engine& pd, char stage, int worker, std::uint64_t round,
                     std::ostream& log) const & {
        return [this, &pd, stage, worker, round, &log](const WireRequest& r) {
            const auto b = pd.reserve_wire(path(stage, worker, r.src, r.dst), r.ready_ns, r.bytes);
            constexpr const char* names[] = {"reduce", "activation", "dispatch", "combine"};
            log << round << ',' << b.serial << ',' << names[int(r.kind)] << ',' << r.phase
                << ',' << r.src << ',' << r.dst << ',' << r.ready_ns << ',' << r.bytes
                << ',' << b.start_ns << ',' << b.end_ns << '\n';
            return WireSlot{b.start_ns, b.end_ns};
        };
    }
};

} // namespace sf21
