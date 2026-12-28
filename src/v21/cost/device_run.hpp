#pragma once

#include "wire.hpp"
#include <map>
#include <utility>
#include <vector>

namespace sf21 {

struct DeviceSend {
    int node;
    WireRequest wire;
};

// A node is an exclusive compute interval on one rank, a message whose
// completion belongs to the network, or a zero-time dependency barrier.
// Nodes are appended in topological order. No borrowed grants or callbacks.
struct DeviceNode {
    int rank;                         // -1 for message or barrier
    std::int64_t ns;
    WireRequest wire;                 // bytes=0 for compute and barriers
    std::vector<int> after;
    std::int64_t start_ns = -1, end_ns = -1;
};

class DevicePlan {
    friend class DeviceRun;
    std::vector<DeviceNode> nodes_;
    std::map<int, int> tail_;

    int append(DeviceNode n) {
        const int index = int(nodes_.size());
        for (int p : n.after)
            if (p < 0 || p >= index) throw std::invalid_argument("invalid device predecessor");
        nodes_.push_back(std::move(n));
        return index;
    }

public:
    // Insertion order is FIFO on one rank, different ranks may overlap.
    int compute(int rank, std::int64_t ns, std::vector<int> after = {}) {
        if (rank < 0 || ns <= 0) throw std::invalid_argument("invalid device compute");
        auto it = tail_.find(rank);
        if (it != tail_.end() && std::find(after.begin(), after.end(), it->second) == after.end())
            after.push_back(it->second);
        int i = append({rank, ns, {}, std::move(after)});
        tail_[rank] = i;
        return i;
    }

    int send(WireKind kind, std::int64_t phase, int from, int to, std::int64_t bytes,
             std::vector<int> after = {}) {
        if (bytes <= 0 || from < 0 || to < 0 || from == to)
            throw std::invalid_argument("invalid device send");
        return append({-1, 0, {kind, phase, from, to, -1, bytes}, std::move(after)});
    }

    int barrier(std::vector<int> after) {
        if (after.empty()) throw std::invalid_argument("empty device barrier");
        if (after.size() == 1) {
            const int id = after.front();
            if (id < 0 || id >= int(nodes_.size())) throw std::invalid_argument("invalid device predecessor");
            return id;
        }
        return append({-1, 0, {}, std::move(after)});
    }

    // Rebase a stage (e.g. TP or EP inside a pipeline). Only external
    // roots wait for 'after'. Return one handle joining all stage outputs.
    int stage(DevicePlan part, int base, std::vector<int> after = {}) {
        if (base < 0 || part.nodes_.empty()) throw std::invalid_argument("invalid subplan");
        const int offset = int(nodes_.size());
        std::vector<bool> leaf(part.nodes_.size(), true);
        auto rank = [base](int i) {
            if (i > std::numeric_limits<int>::max() - base)
                throw std::overflow_error("rank overflow");
            return base + i;
        };
        for (auto& n : part.nodes_) {
            for (int& p : n.after) {
                leaf[p] = false;
                p += offset;
            }
            if (n.after.empty()) n.after = after;
            const auto& w = n.wire;
            if (w.bytes) send(w.kind, w.phase, rank(w.src), rank(w.dst), w.bytes, std::move(n.after));
            else if (n.ns) compute(rank(n.rank), n.ns, std::move(n.after));
            else append(std::move(n));
        }
        std::vector<int> ends;
        for (int i = 0; i < int(leaf.size()); ++i)
            if (leaf[i]) ends.push_back(offset+i);
        return barrier(std::move(ends));
    }
};

class DeviceRun {
    using Ns = std::int64_t;
    static constexpr Ns never = std::numeric_limits<Ns>::max();
    std::vector<DeviceNode> nodes_;
    std::vector<std::vector<int>> children_;
    std::vector<int> pending_, ready_;
    std::multimap<Ns, int> local_;
    std::size_t remaining_;
    Ns now_, next_;

    void retire(int i, Ns now) {
        nodes_[i].end_ns = now;
        --remaining_;
        for (int c : children_[i])
            if (!--pending_[c]) ready_.push_back(c);
    }

public:
    DeviceRun(DevicePlan plan, Ns start_ns)
        : nodes_(std::move(plan.nodes_)), children_(nodes_.size()), remaining_(nodes_.size()),
          now_(start_ns), next_(start_ns) {
        if (start_ns < 0 || nodes_.empty()) throw std::invalid_argument("invalid device round");
        for (int i = 0; i < int(nodes_.size()); ++i) {
            const auto& after = nodes_[i].after;
            pending_.push_back(int(after.size()));
            if (after.empty()) ready_.push_back(i);
            for (int p : after) children_[p].push_back(i);
        }
    }

    bool done() const { return !remaining_; }
    Ns next_ns() const { return next_; }  // local only, never when waiting for network
    const std::vector<DeviceNode>& nodes() const { return nodes_; }

    // Supply the complete set of final-hop receipts for this timestamp.
    // New sends become eligible only after all old intervals have retired.
    std::vector<DeviceSend> advance(Ns now, std::span<const int> completed_nodes = {}) {
        if (now < now_ || now > next_ || done())
            throw std::logic_error("invalid device event time");
        now_ = now;
        for (int i : completed_nodes) {
            const auto& n = nodes_.at(i);
            if (!n.wire.bytes || n.start_ns < 0 || n.start_ns >= now || n.end_ns >= 0)
                throw std::logic_error("stale or unissued device receipt");
            retire(i, now);
        }
        while (!local_.empty() && local_.begin()->first == now) {
            retire(local_.begin()->second, now);
            local_.erase(local_.begin());
        }
        std::vector<DeviceSend> sends;
        for (std::size_t k = 0; k < ready_.size(); ++k) {
            const int i = ready_[k];
            auto& n = nodes_[i];
            n.start_ns = now;
            if (n.wire.bytes) {
                n.wire.ready_ns = now;
                sends.push_back({i, n.wire});
            } else if (n.ns) {
                local_.emplace(cost_detail::add(now, n.ns), i);
            } else {
                retire(i, now);
            }
        }
        ready_.clear();
        next_ = local_.empty() ? never : local_.begin()->first;
        return sends;
    }
};

} // namespace sf21
