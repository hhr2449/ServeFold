#pragma once

#include "generation.hpp"
#include "../cost/model.hpp"
#include "../fabric/fabric.hpp"
#include "../fast/least.hpp"
#include <deque>
#include <map>

namespace sf21 {

struct FlowMachine {
    int prefillers, decoders, capacity_pages, links;
    FlowTime setup_ns, per_page_ns;
    Cost cost;
    bool indexed = false;
    // (tenant, model) -> eligible P workers. The D pool remains shared.
    std::map<std::pair<int, int>, std::vector<int>> pools{};
};

struct FlowMove {
    int id = -1, target_p = -1, attempt = 0;
};

struct FlowPlacement {
    int proposed, p, d = -1, link = -1;
    FlowTime ready_ns = -1, reserved_ns = -1, tx_start_ns = -1;
    FlowTime delivered_ns = -1, decode_start_ns = -1, first_ns = -1;
    FlowTime prefill_ns = 0, decode_ns = 0;
};

inline int flow_proposal(const Least& visible, const std::vector<int>& pool) {
    if (pool.empty()) throw std::invalid_argument("empty tenant/model pool");
    int best = pool.front();
    for (int p : pool)
        if (std::pair{visible.load(p), p} < std::pair{visible.load(best), best}) best = p;
    return best;
}

// G-side entry for C's Calendar and the 0.1 service contract. Use a fresh Workload
// for each arm. Index placements by models()[i].input.dispatch_id, never by input ID.
inline std::vector<FlowPlacement> execute_flow(Workload& work, const FlowMachine& m,
                                               FlowMove move = {}, Generation* generation = nullptr) {
    Fabric fabric(m.prefillers, m.decoders, m.capacity_pages, m.links, m.setup_ns, m.per_page_ns);
    Least least(m.prefillers, m.indexed);
    Override action(move.id, move.target_p, m.prefillers);
    if (move.attempt < 0) throw std::invalid_argument("negative override attempt");
    Calendar events;
    work.begin(events);
    std::vector<FlowTime> p_tail(m.prefillers), d_tail(m.decoders);
    std::vector<FlowPlacement> rows;
    std::vector<std::size_t> current(work.graph().size());
    std::deque<int> waiting;
    FlowTime retry_at = -1;
    auto pages = [&](int id) { return 1 + (work.graph().at(id).prompt - 1) / 16; };
    auto reserve = [&] {
        while (!waiting.empty()) {
            const int id = waiting.front(), size = pages(id);
            int dest = -1;
            for (int d = 0; d < m.decoders; ++d)
                if (fabric.can_reserve(d, size) &&
                    (dest == -1 || fabric.used(d) < fabric.used(dest))) dest = d;
            if (dest == -1) return;
            auto& row = rows[current[id]];
            const auto tx = fabric.send(id, row.p, dest, size, events.now());
            row.d = dest;
            row.link = tx.link;
            row.reserved_ns = events.now();
            row.tx_start_ns = tx.start_ns;
            events.push({tx.end_ns, Phase::Delivered, id, dest});
            waiting.pop_front();
        }
    };

    while (!events.empty()) {
        const auto e = events.pop();
        if (work.handle(events, e)) continue;
        const auto [now, phase, id, worker] = e;
        switch (phase) {
        case Phase::Control:
            throw std::logic_error("worker lifecycle controls require C Serial");
        case Phase::Arrival: {
            if (pages(id) > m.capacity_pages) throw std::invalid_argument("prompt exceeds capacity");
            const auto input = work.dispatch(id, now);
            const auto* pool = m.pools.empty() ? nullptr : &m.pools.at({input.tenant, input.model});
            const int proposed = pool ? flow_proposal(least, *pool) : least.choose();
            const int p = input.attempt == move.attempt ? action.apply(id, proposed) : proposed;
            if (pool && p != proposed && std::find(pool->begin(), pool->end(), p) == pool->end())
                throw std::invalid_argument("override outside tenant/model pool");
            least.add(p, 1);
            current[id] = input.dispatch_id;
            auto& row = rows.emplace_back(FlowPlacement{proposed, p});
            row.prefill_ns = m.cost.prefill(input.prompt);
            row.ready_ns = flow_after(std::max(now, p_tail[p]), row.prefill_ns);
            p_tail[p] = row.ready_ns;
            events.push({row.ready_ns, Phase::Schedule, id, p});
            break;
        }
        case Phase::Schedule:
            if (worker == -1) reserve();
            else {
                waiting.push_back(id);
                if (waiting.size() == 1) reserve();
            }
            break;
        case Phase::Delivered: {
            auto& row = rows[current[id]];
            fabric.deliver(id, now);
            least.add(row.p, -1);
            row.delivered_ns = now;
            if (generation) {
                generation->deliver(events, worker, work.models()[current[id]].input,
                                    work.graph().at(id).output);
                break;
            }
            row.decode_start_ns = std::max(now, d_tail[worker]);
            row.first_ns = flow_after(row.decode_start_ns, m.cost.decode(1));
            row.decode_ns = m.cost.decode(work.graph().at(id).output);
            d_tail[worker] = flow_after(row.decode_start_ns, row.decode_ns);
            events.push({d_tail[worker], Phase::Finish, id, worker});
            break;
        }
        case Phase::Finish: {
            auto result = Outcome::Success;
            int generated = work.graph().at(id).output;
            if (generation) {
                const auto done = generation->finish(events, id, worker);
                if (!done) break;
                auto& row = rows[current[id]];
                row.decode_start_ns = done->start_ns;
                row.first_ns = done->first_ns;
                row.decode_ns = now - done->start_ns;
                generated = done->generated;
                result = done->result;
            }
            fabric.release(id);
            work.finish(events, id, generated, result);
            if (!waiting.empty() && retry_at != now) {
                retry_at = now;
                events.push({now, Phase::Schedule, id, -1});
            }
            break;
        }
        }
    }
    action.verify();
    if (!work.drained() || !waiting.empty() || !fabric.drained() ||
        (generation && !generation->drained()))
        throw std::logic_error("undrained flow or fabric");
    for (int p = 0; p < m.prefillers; ++p)
        if (least.load(p)) throw std::logic_error("unreleased source");
    return rows;
}

} // namespace sf21
