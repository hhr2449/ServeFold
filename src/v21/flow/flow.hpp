#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace sf21 {

struct Request {
    int id;
    int parent;
    std::int64_t delay_ns; // Absolute arrival for roots, wait after parent Finish otherwise.
    int prompt;
    int output;
};

// Extra arcs supplement Request::parent. A root never has incoming arcs.
struct Dependency {
    int parent, child;
};

class Flow {
    friend class Workload;
    friend class Rollouts;
    bool rollout_ = false;
    std::vector<Request> requests_;
    std::vector<int> roots_;
    std::vector<int> group_;
    std::vector<std::vector<int>> children_; // All leaves share group zero.
    std::vector<int> degree_; // Empty for the original forest representation.
    std::vector<int> wave_sizes_; // In barrier mode, peers share an outgoing list.
    // Only mixed workflows use these. Agent edges remain on the individual
    // producer, including when a sample is also a best-of candidate.
    std::vector<int> sample_group_;
    std::vector<std::vector<int>> wave_children_;

    // Reserve a stable ID, not a model submission. Only a completed conversation
    // can bind the history length and turn this template into an actual request.
    void reserve_turn(Request prototype) {
        int& slot = group_.at(prototype.parent);
        if (!slot) {
            slot = static_cast<int>(children_.size());
            children_.emplace_back();
        }
        children_[slot].push_back(prototype.id);
        group_.push_back(0);
        if (!sample_group_.empty()) sample_group_.push_back(-1);
        if (!degree_.empty()) degree_.push_back(1);
        requests_.push_back(prototype);
    }

public:
    explicit Flow(std::vector<Request> requests, std::vector<Dependency> extra = {})
        : requests_(std::move(requests)) {
        if (requests_.size() > std::numeric_limits<int>::max())
            throw std::length_error("too many requests");
        const int n = static_cast<int>(requests_.size());
        group_.resize(n);
        std::size_t parents = 0;
        for (int id = 0; id < n; ++id) {
            const auto& r = requests_[id];
            if (r.id != id)
                throw std::invalid_argument("expected consecutive request ID " + std::to_string(id));
            if (r.parent < -1 || r.parent >= n)
                throw std::invalid_argument("invalid parent for request " + std::to_string(id));
            if (r.delay_ns < 0)
                throw std::invalid_argument("negative delay for request " + std::to_string(id));
            if (r.prompt <= 0 || r.output <= 0)
                throw std::invalid_argument("nonpositive token count for request " + std::to_string(id));
            if (r.parent == -1) roots_.push_back(id);
            else if (++group_[r.parent] == 1) ++parents;
        }
        if (!extra.empty()) {
            degree_.reserve(n);
            for (const auto& r : requests_) degree_.push_back(r.parent != -1);
            std::sort(extra.begin(), extra.end(), [](Dependency a, Dependency b) {
                return a.child != b.child ? a.child < b.child : a.parent < b.parent;
            });
            Dependency last{-1, -1};
            for (auto [p, c] : extra) {
                if (p < 0 || p >= n || c < 0 || c >= n || requests_[c].parent == -1)
                    throw std::invalid_argument("invalid additional dependency");
                if (p == requests_[c].parent || (last.child == c && last.parent == p))
                    throw std::invalid_argument("duplicate dependency");
                last = {p, c};
                ++degree_[c];
                if (++group_[p] == 1) ++parents;
            }
        }

        // Convert child counts to indices and allocate only nonempty lists.
        children_.resize(parents + 1);
        int next = 0;
        for (int& slot : group_) {
            if (!slot) continue;
            children_[++next].reserve(slot);
            slot = next;
        }
        auto edge = extra.begin();
        for (const auto& r : requests_) {
            if (r.parent != -1) children_[group_[r.parent]].push_back(r.id);
            while (edge != extra.end() && edge->child == r.id) {
                children_[group_[edge->parent]].push_back(r.id);
                ++edge;
            }
        }

        // Kahn traversal. A reachable cycle may also have an edge from a root.
        auto remaining = degree_;
        std::size_t reached = roots_.size();
        std::vector<int> pending;
        for (int root : roots_)
            if (group_[root]) pending.push_back(root);
        while (!pending.empty()) {
            const auto& ids = children(pending.back());
            pending.pop_back();
            for (int id : ids) {
                if (!remaining.empty() && --remaining[id] != 0) continue;
                ++reached;
                if (group_[id]) pending.push_back(id);
            }
        }
        if (reached != requests_.size())
            throw std::invalid_argument("cycle in request dependencies");
    }

    int size() const { return static_cast<int>(requests_.size()); }
    int parents(int id) const { return degree_.empty() ? at(id).parent != -1 : degree_.at(id); }
    const std::vector<int>& roots() const { return roots_; }
    const std::vector<int>& children(int id) const { return children_[group_.at(id)]; }
    const Request& at(int id) const { return requests_.at(id); }
};

} // namespace sf21
