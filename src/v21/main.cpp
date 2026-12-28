// Opt-in V21 integration driver. All service and transfer times are in ns.
#include "core/pd_driver.hpp"
#include "core/capacities.hpp"

namespace sf21 {
void run(int argc, char** argv) {
    if (argc > 1 && std::string_view(argv[1]) == "--pd20") return run_pd(argc, argv);
    if (argc < 7)
        throw std::invalid_argument("usage: servefold-v21 INPUT P D CAP_PAGES LINKS SELECTOR [ID TARGET_P] [options]");
    const auto opt = options(argc, argv, 6, false);
    const int np = number(argv[2]), nd = number(argv[3]);
    const int links = number(argv[5]);
    const std::string_view capacity = argv[4];
    if (capacity.starts_with("grid:"))
        return run_capacities(argv[1], np, nd, std::string(capacity.substr(5)), links, opt);
    const int cap = number(capacity);
    Serial sim(load_scenario(argv[1], opt), np, nd, cap, links, opt);
    Plugin plugin(opt.route.policy);
    const bool attempts = !opt.flow.empty();
    if (!opt.out.empty()) new_directory(opt.out);
    if (opt.branch) {
        sim.until_target(opt.route);
        auto baseline = sim;
        baseline.disable_override();
        baseline.finish(nullptr);
        new_directory(opt.out / "baseline");
        baseline.save(opt.out / "baseline", attempts);
        if (opt.reuse) {
            const bool reused = sim.reuse_output(baseline, opt.route.mode, links);
            auto report = output(opt.out / "reuse.csv");
            report << "completed_output_reused\n" << reused << '\n';
            report.close();
            if (reused) {
                new_directory(opt.out / "override");
                baseline.save(opt.out / "override", false);
                baseline.requests(std::cout, false);
                return;
            }
        }
    }
    sim.finish(plugin.call);
    if (opt.branch) {
        new_directory(opt.out / "override");
        sim.save(opt.out / "override", attempts);
    } else if (!opt.out.empty()) sim.save(opt.out, attempts);
    sim.requests(std::cout, attempts);
}
} // namespace sf21

int main(int argc, char** argv) {
    try {
        sf21::run(argc, argv);
        if (!std::cout.flush()) throw std::runtime_error("result write failed");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "servefold-v21: " << e.what() << '\n';
        return 1;
    }
}
