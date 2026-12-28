#pragma once

#include "wire.hpp"
#include "device_run.hpp"
#include "model.hpp"
#include <map>
#include <utility>
#include <vector>

namespace sf21 {

// One synchronized forward region. All ranks produce an equal-sized partial
// result. The independent branch starts only after that partial is ready.
struct TensorRun {
    std::int64_t start_ns, ready_ns, local_end_ns, reduce_end_ns;
    std::int64_t phases, phase_ns, shard_bytes, wire_bytes; // phase_ns = -1 for routed phases

    std::int64_t end_ns() const { return std::max(local_end_ns, reduce_end_ns); }
    // Includes time queued for the reduction. Use hop intervals to measure
    // overlap with actual link service when sharing the route with DMA.
    std::int64_t overlap_ns() const { return std::min(local_end_ns, reduce_end_ns) - ready_ns; }
};

class TensorParallel {
    int ranks_;
    Cost partial_;
    std::int64_t bytes_, independent_ns_;
    WirePrice link_;

public:
    TensorParallel(int ranks, Cost partial_per_rank, std::int64_t bytes_per_token,
                   WirePrice ring_link, std::int64_t independent_ns_per_token)
        : ranks_(ranks), partial_(partial_per_rank), bytes_(bytes_per_token),
          independent_ns_(independent_ns_per_token), link_(ring_link) {
        if (ranks <= 0 || bytes_ <= 0 || independent_ns_ < 0)
            throw std::invalid_argument("invalid tensor parallel stage");
    }

    // Compute only the local terms here. Transport has no estimated duration.
    DevicePlan plan(const Batch& batch, bool verification = false) const {
        using namespace cost_detail;
        const auto tokens = add(batch.shape()[1], batch.shape()[3]);
        const auto partial = partial_.round(batch, verification);
        const auto local = multiply(tokens, independent_ns_);
        DevicePlan out;
        std::vector<int> deps;
        for (int rank = 0; rank < ranks_; ++rank)
            deps.push_back(out.compute(rank, partial));
        int fence = out.barrier(std::move(deps));
        if (local)
            for (int rank = 0; rank < ranks_; ++rank) out.compute(rank, local, {fence});
        if (ranks_ == 1) return out;
        const auto shard = 1 + (multiply(bytes_, tokens) - 1) / ranks_;
        for (std::int64_t phase = 0; phase < 2LL * (ranks_ - 1); ++phase) {
            std::vector<int> sends;
            for (int src = 0; src < ranks_; ++src)
                sends.push_back(out.send(WireKind::Reduce, phase, src, (src+1)%ranks_, shard, {fence}));
            fence = out.barrier(std::move(sends));
        }
        return out;
    }

    TensorRun schedule(std::int64_t start_ns, const Batch& batch,
                       const ReserveWire& reserve = {}, bool verification = false) const {
        using namespace cost_detail;
        if (start_ns < 0) throw std::invalid_argument("negative tensor start");
        auto tokens = add(batch.shape()[1], batch.shape()[3]);
        auto ready = add(start_ns, partial_.round(batch, verification));
        auto local = add(ready, multiply(tokens, independent_ns_));
        // Ring reduce-scatter then all-gather. Each link sends one padded
        // chunk per phase concurrently. Setup is paid once per link per phase.
        auto phases = 2LL * (ranks_ - 1);
        auto shard = phases ? 1 + (multiply(bytes_, tokens) - 1) / ranks_ : 0;
        auto bytes = multiply(multiply(phases, ranks_), shard);
        if (!reserve || !phases) {
            auto ns = link_.duration(shard);
            return {start_ns, ready, local, add(ready, multiply(phases, ns)),
                    phases, ns, shard, bytes};
        }
        auto end = ready;
        for (std::int64_t phase = 0; phase < phases; ++phase) {
            const auto begin = end;
            for (int src = 0; src < ranks_; ++src) {
                auto slot = transfer(reserve, link_, {WireKind::Reduce, phase,
                    src, (src + 1) % ranks_, begin, shard});
                end = std::max(end, slot.end_ns);
            }
        }
        return {start_ns, ready, local, end, phases, -1, shard, bytes};
    }
};

// Direct, full-duplex pair exchange. Each nonzero cyclic offset is a phase.
// A rank can send once and receive once in a phase. All ranks then rendezvous.
using ByteMatrix = std::map<std::pair<int, int>, std::int64_t>;

struct Exchange {
    struct Send {
        int offset, src, dst;
        std::int64_t bytes, start_ns, end_ns;
    };
    std::int64_t start_ns, end_ns, wire_bytes;
    std::vector<Send> sends;
};

inline Exchange all_to_all(int ranks, WirePrice link, std::int64_t start_ns,
                           const ByteMatrix& matrix, const ReserveWire& reserve = {},
                           WireKind kind = WireKind::Dispatch) {
    using cost_detail::add;
    if (ranks <= 0 || start_ns < 0) throw std::invalid_argument("invalid exchange");
    Exchange out{start_ns, start_ns, 0, {}};
    std::map<int, std::vector<Exchange::Send>> groups;
    for (const auto& [edge, bytes] : matrix) {
        auto [src, dst] = edge;
        if (src < 0 || src >= ranks || dst < 0 || dst >= ranks || bytes < 0)
            throw std::invalid_argument("invalid exchange entry");
        if (!bytes || src == dst) continue;
        int offset = dst > src ? dst - src : ranks - (src - dst);
        groups[offset].push_back({offset, src, dst, bytes, 0, 0});
    }
    for (const auto& [offset, sends] : groups) {
        auto begin = out.end_ns;
        for (auto s : sends) {
            auto slot = cost_detail::transfer(reserve, link,
                {kind, offset, s.src, s.dst, begin, s.bytes});
            s.start_ns = slot.start_ns;
            s.end_ns = slot.end_ns;
            out.end_ns = std::max(out.end_ns, s.end_ns);
            out.wire_bytes = add(out.wire_bytes, s.bytes);
            out.sends.push_back(s);
        }
    }
    return out;
}

struct Expert {
    int rank;
    std::int64_t ns_per_token;
};

struct ExpertToken {
    int origin;
    std::vector<int> experts;   // distinct top-k choices for one granted token
};

struct ExpertRun {
    Exchange dispatch, combine;
    std::vector<std::int64_t> expert_tokens, rank_busy_ns;
    std::int64_t end_ns() const { return combine.end_ns; }
};

// Explicit routing, no capacity drops. Expert kernels serialize within a rank.
// Local assignments consume compute but no wire. Remote outputs return to origin.
class ExpertParallel {
    int ranks_, top_k_;
    std::vector<Expert> experts_;
    std::int64_t bytes_;
    WirePrice link_;

public:
    ExpertParallel(int ranks, int top_k, std::vector<Expert> experts,
                   std::int64_t bytes_per_assignment, WirePrice link)
        : ranks_(ranks), top_k_(top_k), experts_(std::move(experts)),
          bytes_(bytes_per_assignment), link_(link) {
        if (ranks <= 0 || top_k <= 0 || std::size_t(top_k) > experts_.size() || bytes_ <= 0)
            throw std::invalid_argument("invalid expert layout");
        for (const auto& e : experts_)
            if (e.rank < 0 || e.rank >= ranks || e.ns_per_token <= 0)
                throw std::invalid_argument("invalid expert");
    }

private:
    struct Load {
        ByteMatrix send, back;
        std::vector<std::int64_t> counts, busy;
    };

    Load load(const Batch& batch, std::span<const ExpertToken> routes) const {
        using cost_detail::add;
        auto tokens = add(batch.shape()[1], batch.shape()[3]);
        if (std::cmp_not_equal(tokens, routes.size()))
            throw std::invalid_argument("need one expert route per granted token");
        std::vector<std::int64_t> counts(experts_.size()), busy(ranks_);
        std::vector<std::size_t> seen(experts_.size(), routes.size());
        ByteMatrix send, back;
        for (std::size_t i = 0; i < routes.size(); ++i) {
            const auto& t = routes[i];
            if (t.origin < 0 || t.origin >= ranks_ || std::cmp_not_equal(top_k_, t.experts.size()))
                throw std::invalid_argument("invalid token route");
            for (int id : t.experts) {
                const auto& e = experts_.at(id);
                if (seen[id] == i) throw std::invalid_argument("duplicate top-k expert");
                seen[id] = i;
                ++counts[id];
                busy[e.rank] = add(busy[e.rank], e.ns_per_token);
                if (t.origin == e.rank) continue;
                auto& bytes = send[{t.origin, e.rank}];
                bytes = add(bytes, bytes_);
                back[{e.rank, t.origin}] = bytes;
            }
        }
        return {std::move(send), std::move(back), std::move(counts), std::move(busy)};
    }

public:
    // Baseline uses the same cyclic exchange barriers as schedule(). With
    // per_rank=true each rank consumes its own inputs and returns its outputs
    // independently. The fabric then arbitrates concurrent nonlocal edges.
    DevicePlan plan(const Batch& batch, std::span<const ExpertToken> routes,
                    bool per_rank = false) const {
        auto layout = load(batch, routes);
        DevicePlan out;
        const auto phase = [&](int a, int b) { return b > a ? b-a : ranks_-(a-b); };
        if (per_rank) {
            std::vector<std::vector<int>> inputs(ranks_);
            for (auto [edge, bytes] : layout.send) {
                auto [src, dst] = edge;
                inputs[dst].push_back(out.send(WireKind::Dispatch, phase(src,dst), src,dst,bytes));
            }
            std::vector<int> results(ranks_);
            for (int r = 0; r < ranks_; ++r)
                if (layout.busy[r]) results[r] = out.compute(r, layout.busy[r], std::move(inputs[r]));
            for (auto [edge, bytes] : layout.back) {
                auto [src, dst] = edge;
                out.send(WireKind::Combine, phase(src,dst), src,dst,bytes, {results[src]});
            }
        } else {
            auto exchange = [&](WireKind kind, const ByteMatrix& edges, std::vector<int> deps) {
                std::map<int, ByteMatrix> phases;
                for (auto [edge, bytes] : edges)
                    phases[phase(edge.first, edge.second)][edge] = bytes;
                for (const auto& [step, group] : phases) {
                    std::vector<int> sends;
                    for (auto [edge, bytes] : group)
                        sends.push_back(out.send(kind, step, edge.first, edge.second, bytes, deps));
                    deps = {out.barrier(std::move(sends))};
                }
                return deps;
            };
            auto deps = exchange(WireKind::Dispatch, layout.send, {});
            std::vector<int> busy;
            for (int r = 0; r < ranks_; ++r)
                if (layout.busy[r]) busy.push_back(out.compute(r, layout.busy[r], deps));
            exchange(WireKind::Combine, layout.back, {out.barrier(std::move(busy))});
        }
        return out;
    }

    ExpertRun schedule(std::int64_t start_ns, const Batch& batch,
                       std::span<const ExpertToken> routes, const ReserveWire& reserve = {}) const {
        using cost_detail::add;
        auto [send, back, counts, busy] = load(batch, routes);
        auto dispatch = all_to_all(ranks_, link_, start_ns, send, reserve);
        auto ready = add(dispatch.end_ns, *std::max_element(busy.begin(), busy.end()));
        auto combine = all_to_all(ranks_, link_, ready, back, reserve, WireKind::Combine);
        return {std::move(dispatch), std::move(combine), std::move(counts), std::move(busy)};
    }
};

} // namespace sf21
