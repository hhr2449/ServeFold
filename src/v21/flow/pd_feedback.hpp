#pragma once

#include "workload.hpp"
#include "../fabric/pd_engine.hpp"
#include <functional>

namespace sf21 {

// Boundary v1. G owns releases and tools. The caller owns the engine, routing
// and exactly one begin/schedule pair at each merged timestamp.
class PdFeedback {
public:
    // Called only at a real arrival. The template describes the new suffix.
    // A history-aware submitter binds full content before native placement.
    using Submit = std::function<int(PdEngine&,const FlowArrival&,int,const FlowResult&)>;

private:
    Workload work_;
    Calendar events_;
    Submit submit_;

    void complete(int physical, FlowTime now, int generated, Outcome result) {
        const auto& attempt = work_.models().at(physical);
        if (attempt.result != Outcome::Pending)
            throw std::logic_error("duplicate native completion");
        work_.finish_at(events_, now, attempt.input.id, generated, result);
    }

public:
    PdFeedback(PdEngine& pd, Workload work, Submit submit = {})
        : work_(std::move(work)), submit_(std::move(submit)) {
        pd.dynamic();
        const auto& graph = work_.graph();
        if (pd.templates() != graph.size() || (!submit_ && !work_.fixed_shapes()))
            throw std::invalid_argument("native feedback requires one fixed template per input ID");
        for (int id = 0; id < graph.size(); ++id) {
            const auto& r = graph.at(id);
            if (pd.shape(id) != std::pair{r.prompt, r.output})
                throw std::invalid_argument("native template shape mismatch at " + std::to_string(id));
        }
        work_.begin(events_);
    }

    // Rebind after copying a live driver. Do not call begin() again or
    // recreate the calendar: pending tools and FIFO serials belong to the fork.
    void rebind(Submit submit) {
        if (!submit && !work_.fixed_shapes())
            throw std::invalid_argument("history-aware fork requires a submit callback");
        submit_=std::move(submit);
    }

    FlowTime next_ns(FlowTime native_ns = -1) const {
        if (events_.empty()) return native_ns;
        const auto external = events_.peek().time_ns;
        return native_ns < 0 ? external : std::min(native_ns, external);
    }

    // Neither DMA booking, first token nor source unlock is a model terminal.
    template<class Model, class Tool>
    void retire(const PdChanges& changes, Model&& model, Tool&& tool,
                const Workload::ToolReply& reply = {}) {
        for (const auto& f : changes.finished) {
            if (f.finish_ns != changes.time_ns)
                throw std::logic_error("late native finish");
            complete(f.id, f.finish_ns, f.output, f.capacity ? Outcome::ModelFailure : Outcome::Success);
            model(f);
        }
        for (const auto& c : changes.cancelled) {
            if (c.released_ns != changes.time_ns)
                throw std::logic_error("late native cancellation");
            complete(c.id, c.released_ns, c.outputs, Outcome::Cancelled);
            model(c);
        }
        while (!events_.empty()) {
            auto e = events_.peek();
            if (e.time_ns != changes.time_ns || e.phase != Phase::Finish) break;
            if (!work_.handle(events_, events_.pop(), reply))
                throw std::logic_error("unexpected external Finish");
            tool(e.id);
        }
    }

    void retire(const PdChanges& changes) {
        retire(changes, [](const auto&) {}, [](int) {});
    }

    // Opt in after retire(). Legacy calendars keep their FIFO serials.
    // No new Finish can occur between assignments at this timestamp.
    void order_arrivals(FlowTime now) {
        std::vector<int> ids;
        while (!events_.empty() && events_.peek().time_ns == now) {
            if (events_.peek().phase != Phase::Arrival)
                throw std::logic_error("order arrivals after retire");
            ids.push_back(events_.pop().id);
        }
        std::sort(ids.begin(), ids.end());
        for (int id : ids) events_.push({now, Phase::Arrival, id, -1});
    }

    // Submit only the next visible arrival. Caller must assign before looping.
    std::optional<FlowArrival> submit(PdEngine& pd, FlowTime now) {
        if (events_.empty() || events_.peek().time_ns > now) return std::nullopt;
        const auto e = events_.pop();
        if (e.time_ns != now || e.phase != Phase::Arrival)
            throw std::logic_error("missed flow release");
        const auto a = work_.dispatch(e.id, now);
        const auto physical = submit_ ?
            submit_(pd,a,work_.graph().at(e.id).parent,work_.results()[e.id]) : pd.submit(e.id);
        if (static_cast<std::size_t>(physical) != a.dispatch_id)
            throw std::logic_error("native and flow dispatch IDs disagree");
        return a;
    }

    bool drained() const { return events_.empty() && work_.drained(); }
    const Workload& workload() const { return work_; }
};

} // namespace sf21
