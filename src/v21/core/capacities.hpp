#pragma once
#include "serial.hpp"

namespace sf21 {

// A certificate covers only the decisions for this input and policy. Costs
// depending on provisioned pages must still use the individual candidate.
inline void run_capacities(const std::string& jobs, int np, int nd, const std::string& file,
                           int links, const Options& opt) {
    if (opt.out.empty() || opt.trace || opt.branch || !opt.flow.empty() ||
        !opt.decode.empty() || opt.route.policy != "builtin" || opt.route.target_attempt)
        throw std::invalid_argument("grid needs builtin homogeneous Serial and --out only, no trace, flow, decode or branch");
    if (np < 1 || nd < 1 || links < 1) throw std::invalid_argument("invalid worker or link count");
    std::ifstream input(file);
    std::vector<int> candidates;
    for (std::string token; input >> token;) candidates.push_back(number(token));
    if (input.bad() || candidates.empty()) throw std::invalid_argument("empty or unreadable capacity grid");
    const auto scenario = read_scenario(jobs, {});
    const auto& graph = scenario.work.graph();
    int required = 0;
    for (int i = 0; i < graph.size(); ++i)
        required = std::max(required, 1 + (graph.at(i).prompt - 1) / 16);

    new_directory(opt.out);
    auto table = output(opt.out / "grid.csv");
    table << "pages,representative,min_pages,max_pages,drained_ns,probes,failures,"
             "first_probe,first_id,first_ns,first_required,tight_probe,tight_id,tight_ns,tight_required\n";
    auto run = [&](int cap) {
        Serial sim(scenario, np, nd, cap, links, opt);
        sim.finish(nullptr);
        return sim;
    };
    auto failure = [&](const auto& r) {
        if (r) table << ',' << r->probe << ',' << r->id << ',' << r->time_ns << ',' << r->required;
        else table << ",,,,";
    };
    std::size_t executed = 0, feasible = 0;
    sweep_capacities(candidates, required, run, [&](int cap, int representative, const Serial* result) {
        table << cap << ',' << representative;
        if (!result) {
            table << ",,,,,,,,,,,,,\n";
            return;
        }
        ++feasible;
        if (cap == representative) {
            ++executed;
            const auto path = opt.out / std::to_string(cap);
            new_directory(path);
            result->save(path, false);
        }
        const auto& b = result->capacity_band();
        table << ',' << b.lower() << ',' << b.upper() << ',' << result->drained_ns()
              << ',' << b.probes() << ',' << b.failures();
        failure(b.first_failure());
        failure(b.tightest_failure());
        table << '\n';
    });
    table.close();
    std::cout << "candidates,feasible,executed\n" << candidates.size() << ',' << feasible << ',' << executed << '\n';
}
} // namespace sf21
