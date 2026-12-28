#pragma once

#include "wire.hpp"
#include "device_run.hpp"
#include "model.hpp"
#include <utility>
#include <vector>

namespace sf21 {

struct PipelineStage {
    Cost tokens;                // synthetic price for this stage alone
    std::int64_t launch_ns;
};

struct ActivationLink {
    WirePrice wire;
    std::int64_t bytes_per_token;
};

struct PipelineRun {
    struct Interval {
        std::size_t micro, stage, first_grant, count;
        bool activation;        // true: link from stage to stage + 1
        std::int64_t start_ns, end_ns, bytes;
    };
    std::int64_t start_ns, end_ns;
    std::vector<Interval> intervals;
    // Routed link_busy_ns is the boundary's send-to-delivery occupation.
    // Count individual physical link service only from the reservation log.
    std::vector<std::int64_t> busy_ns, link_busy_ns;

    std::int64_t bubble_ns(std::size_t stage) const {
        return end_ns - start_ns - busy_ns.at(stage);
    }
};

// Forward only. Consecutive grants stay intact, with one FIFO per stage
// and one separate activation link per boundary. All stages drain per round.
class Pipeline {
    std::vector<PipelineStage> stages_;
    std::vector<ActivationLink> links_;
    std::size_t width_;

public:
    Pipeline(std::vector<PipelineStage> stages, std::vector<ActivationLink> links,
             int grants_per_micro)
        : stages_(std::move(stages)), links_(std::move(links)), width_(grants_per_micro) {
        if (stages_.empty() || links_.size() != stages_.size() - 1 || grants_per_micro <= 0)
            throw std::invalid_argument("invalid pipeline layout");
        for (const auto& s : stages_)
            if (s.launch_ns < 0) throw std::invalid_argument("negative stage launch");
        for (const auto& l : links_)
            if (l.bytes_per_token <= 0) throw std::invalid_argument("empty activation");
    }

    DevicePlan plan(std::span<const Grant> grants, bool verification = false) const {
        if (grants.empty()) throw std::invalid_argument("empty pipeline round");
        DevicePlan out;
        std::vector<int> link_tail(links_.size(), -1);
        for (std::size_t first = 0, m = 0; first < grants.size(); first += width_, ++m) {
            Batch batch(grants.subspan(first, std::min(width_, grants.size() - first)));
            const auto tokens = cost_detail::add(batch.shape()[1], batch.shape()[3]);
            std::vector<int> deps;
            for (std::size_t s = 0; s < stages_.size(); ++s) {
                const auto& stage = stages_[s];
                auto ns = cost_detail::add(stage.launch_ns, stage.tokens.round(batch, verification));
                int compute = out.compute(int(s), ns, std::move(deps));
                if (s == links_.size()) break;
                // One FIFO activation stream per boundary, separate from compute.
                std::vector<int> send{compute};
                if (link_tail[s] >= 0) send.push_back(link_tail[s]);
                const auto bytes = cost_detail::multiply(links_[s].bytes_per_token, tokens);
                link_tail[s] = out.send(WireKind::Activation, m, int(s), int(s+1), bytes, std::move(send));
                deps = {link_tail[s]};
            }
        }
        return out;
    }

    PipelineRun schedule(std::int64_t start_ns, std::span<const Grant> grants,
                         const ReserveWire& reserve = {}, bool verification = false) const {
        using namespace cost_detail;
        if (start_ns < 0 || grants.empty()) throw std::invalid_argument("invalid pipeline round");
        std::vector<std::int64_t> stage_end(stages_.size(), start_ns);
        std::vector<std::int64_t> link_end(links_.size(), start_ns);
        PipelineRun run{start_ns, start_ns, {}, {}, {}};
        run.busy_ns.resize(stages_.size());
        run.link_busy_ns.resize(links_.size());
        for (std::size_t first = 0, m = 0; first < grants.size(); ++m) {
            auto count = std::min(width_, grants.size() - first);
            Batch batch(grants.subspan(first, count));
            auto tokens = add(batch.shape()[1], batch.shape()[3]);
            auto ready = start_ns;
            for (std::size_t s = 0; s < stages_.size(); ++s) {
                const auto& stage = stages_[s];
                auto begin = std::max(ready, stage_end[s]);
                auto ns = add(stage.launch_ns, stage.tokens.round(batch, verification));
                ready = stage_end[s] = add(begin, ns);
                run.busy_ns[s] += ns;
                run.intervals.push_back({m, s, first, count, false, begin, ready, 0});
                if (s == links_.size()) break;
                const auto& link = links_[s];
                auto bytes = multiply(link.bytes_per_token, tokens);
                begin = std::max(ready, link_end[s]);
                const auto slot = transfer(reserve, link.wire, {WireKind::Activation,
                    std::int64_t(m), int(s), int(s + 1), begin, bytes});
                ready = link_end[s] = slot.end_ns;
                run.link_busy_ns[s] += ready - slot.start_ns;
                run.intervals.push_back({m, s, first, count, true, slot.start_ns, ready, bytes});
            }
            run.end_ns = ready;
            first += count;
        }
        return run;
    }
};

} // namespace sf21
