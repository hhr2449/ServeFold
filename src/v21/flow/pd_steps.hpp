#pragma once
#include "native_steps.hpp"
#include "../fabric/step_kv.hpp"
#include <functional>
#include <optional>

namespace sf21 {

struct StepRecord {
    FlowTime time_ns;
    int d;
    StepResult result;
};

// Keep this owner alive for the duration of the PdEngine callbacks.
// Rebind hooks() after copying a checkpoint. No accepted length is in width().
class PdStepSource {
public:
    enum class Keep { Records, LiveTokens, Ledger };
    using Verifier = std::function<StepReply(const StepOffer&,std::uint64_t)>;

private:
    struct Attempt {
        int id, attempt, prompt, limit;
        NativeSteps steps;
        std::uint64_t first;
        Verifier verify;
        // Record indices in Records mode, emitted token labels in LiveTokens.
        std::vector<std::uint64_t> rows{};
        bool closed=false;

        StepKey key(const PdStep& s) const {
            if (closed || prompt!=s.prompt || limit!=s.limit || steps.produced()!=s.before)
                throw std::logic_error("native attempt is no longer current");
            return {id,attempt,s.id,s.index};
        }
    };
    std::vector<Attempt> attempts_;
    std::vector<StepRecord> records_;
    Keep keep_=Keep::Records;

public:
    void retention(Keep keep) {
        if (!attempts_.empty()) throw std::logic_error("set retention before binding");
        keep_=keep;
    }
    bool streaming() const { return keep_!=Keep::Records; }
    void consume() {
        if (streaming()) records_.clear();
    }
    void release(int id) {
        if (keep_!=Keep::LiveTokens) return;
        auto& a=attempts_.at(id);
        if (!a.closed) throw std::logic_error("release after terminal history transfer");
        std::vector<std::uint64_t>().swap(a.rows);
        a.verify={};
    }
    // Call between PdFeedback::submit and scheduling. One binding per physical ID,
    // including P-only jobs and retries. The first token is a label, not a P event.
    void bind(const FlowArrival& a, int limit, StepPlan plan={},
              std::optional<std::uint64_t> first=std::nullopt, Verifier verify={}) {
        if (a.dispatch_id!=attempts_.size() || a.dispatch_id>std::numeric_limits<int>::max())
            throw std::logic_error("generation bindings must follow physical dispatch order");
        const auto token=first ? *first : flow_draw(plan.seed,plan.stream_key(a.id),a.attempt,1,2);
        if (verify && keep_==Keep::Ledger) throw std::logic_error("verifier needs live tokens");
        if (verify && (plan.stop_ppm || !plan.replies().empty()))
            throw std::invalid_argument("select one source of verification replies");
        attempts_.push_back({a.id,a.attempt,a.prompt,limit,
            NativeSteps(a.id,a.attempt,int(a.dispatch_id),a.prompt,limit,token,std::move(plan)),
            token,std::move(verify)});
    }

    // Also close P/DMA cancellations for which no staged D retirement exists.
    void close(int physical) { attempts_.at(physical).closed=true; }

    template<class T>
    T* verifier_as(int physical) {
        return attempts_.at(physical).verify.target<T>();
    }

    template<class T>
    const T* verifier_as(int physical) const {
        return attempts_.at(physical).verify.target<T>();
    }

    // A fork may own a different verifier context. Preserve the granted
    // width and all prior commits, and reject callbacks for a stale step.
    void rebind_verifier(StepKey key, Verifier verify) {
        auto& a=attempts_.at(key.physical);
        if (a.closed || !a.verify || !verify)
            throw std::logic_error("no live verifier to rebind");
        a.steps.offer(key);
        a.verify=std::move(verify);
    }

    bool stop_first(int physical) {
        auto& a=attempts_.at(physical);
        if (a.closed) throw std::logic_error("closed generation attempt");
        return a.steps.stop_first();
    }

    std::uint64_t first_committed(const ModelAttempt& m) const {
        const auto& a=attempts_.at(m.input.dispatch_id);
        if (!a.closed || m.generated<1 || m.input.id!=a.id || m.input.attempt!=a.attempt)
            throw std::logic_error("no committed prefill token for this attempt");
        return a.first;
    }

    std::vector<std::uint64_t> completed(const ModelAttempt& m) const {
        const auto& a=attempts_.at(m.input.dispatch_id);
        if (!a.closed || m.result!=Outcome::Success || m.input.id!=a.id ||
            m.input.attempt!=a.attempt || !a.steps.done() || a.steps.produced()!=m.generated)
            throw std::logic_error("no successful output for this attempt");
        std::vector<std::uint64_t> tokens;
        tokens.reserve(m.generated);
        tokens.push_back(a.first);
        if (keep_==Keep::LiveTokens) {
            if (a.rows.size()+1!=std::size_t(m.generated)) throw std::logic_error("incomplete live tokens");
            tokens.insert(tokens.end(),a.rows.begin(),a.rows.end());
            return tokens;
        }
        if (keep_==Keep::Ledger) throw std::logic_error("content not retained");
        for (auto index:a.rows) {
            const auto& out=records_[index].result.outputs;
            tokens.insert(tokens.end(),out.begin(),out.end());
        }
        return tokens;
    }

    int width(const PdStep& s) const {
        const auto& a=attempts_.at(s.id);
        return a.steps.offer(a.key(s)).width;
    }
    PdStepResult retire(const PdStep& s, int granted, bool cancelled) {
        auto& a=attempts_.at(s.id);
        auto key=a.key(s);
        auto r=[&] {
            if (!a.verify || cancelled) return a.steps.retire(key,granted,cancelled);
            auto offer=a.steps.offer(key);
            if (granted<1 || granted>offer.width) throw std::logic_error("invalid verifier width");
            offer.width=granted;
            auto tail=a.rows.empty() ? a.first : keep_==Keep::LiveTokens
                      ? a.rows.back() : records_[a.rows.back()].result.outputs.back();
            return a.steps.settle(key,granted,a.verify(offer,tail));
        }();
        PdStepResult result{r.emitted,r.stop,r.inputs,r.retain};
        if (keep_==Keep::Records) a.rows.push_back(records_.size());
        if (keep_==Keep::LiveTokens) a.rows.insert(a.rows.end(),r.outputs.begin(),r.outputs.end());
        records_.push_back({s.time_ns,s.d,std::move(r)});
        return result;
    }
    PdGeneration hooks() & {
        return {[this](const PdStep& s){ return width(s); },
                [this](const PdStep& s,int n,bool drop){ return retire(s,n,drop); },
                [this](int physical){ return stop_first(physical); }};
    }
    const auto& records() const { return records_; }
};

} // namespace sf21
