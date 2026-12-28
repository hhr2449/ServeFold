#pragma once

#include <algorithm>
#include <cstdint>
#include <functional>
#include <stdexcept>
#include <vector>

namespace sf21 {

// Physical dispatch identity. The workflow owns logical ID and attempt.
struct PdStep {
    int id, d, index, prompt, before, limit;
    std::int64_t time_ns; // start for width(), retirement for retire()
    int free_pages=0, contenders=0, held_pages=0;
    int past() const { return prompt + before - 1; }
};

struct PdStepResult {
    int emitted;
    bool stop;
    // Optional identities of the *inputs* materialized by this step.
    // First is the previous last output. Never include a rejected draft.
    std::vector<std::uint64_t> inputs{};
    bool retain=false;
};

struct PdGeneration {
    std::function<int(const PdStep&)> width;
    std::function<PdStepResult(const PdStep&, int granted, bool cancelled)> retire;
    std::function<bool(int)> stop_first{}; // only when P actually emits its first token
};

struct PdStepEvent {
    PdStep step;
    std::int64_t start_ns;
    int granted, emitted, pages_before, pages_staged, pages_after;
    bool cancelled, terminal;
    int held_before, held_peak, held_after;
};

// One append-only physical sequence. Pages here are logical extents;
// the enclosing decoder accounts for shared references and DMA locks.
class PdStepKV {
    int id_, prompt_, limit_, before_=1, index_=0, staged_=0;
    std::int64_t start_=-1;
    bool terminal_=false;
    int retained_=0;
    static int pages(int length) { return (length+15)/16; }

    void current(const PdStep& s) const {
        if (terminal_ || s.id!=id_ || s.index!=index_ || s.before!=before_ ||
            s.prompt!=prompt_ || s.limit!=limit_)
            throw std::logic_error("stale PD generation step");
    }
public:
    PdStepKV(int physical, int prompt, int limit)
        : id_(physical), prompt_(prompt), limit_(limit), terminal_(limit==1) {
        if (physical<0 || prompt<1 || prompt>524288 || limit<1 || limit>524288-prompt)
            throw std::invalid_argument("invalid PD sequence");
    }
    PdStep step(int d, std::int64_t now) const {
        return {id_,d,index_,prompt_,before_,limit_,now};
    }
    int outputs() const { return before_; }
    int past() const { return prompt_+before_-1; }
    int held() const { return std::max(retained_,pages(past()+staged_)); }
    int staged() const { return staged_; }
    bool terminal() const { return terminal_; }
    int extra(int width) const {
        if (width<1 || width>524288-past() || terminal_) throw std::invalid_argument("invalid PD step width");
        return std::max(0,pages(past()+width)-held());
    }
    // Failed probes do not start a round or consume a feedback item.
    bool stage(const PdStep& s, int width, int free_pages) {
        current(s);
        if (staged_) throw std::logic_error("PD step already in flight");
        if (extra(width)>free_pages) return false;
        staged_=width;
        start_=s.time_ns;
        return true;
    }
    PdStepEvent complete(const PdStep& s, const PdStepResult& result, bool cancelled=false) {
        current(s);
        if (!staged_ || s.time_ns<=start_) throw std::logic_error("invalid PD retirement");
        if (result.emitted<0 || result.emitted>staged_ || result.emitted>limit_-before_ || (cancelled && result.emitted) ||
            (!cancelled && !result.emitted && !result.stop) ||
            (!result.inputs.empty() && int(result.inputs.size())!=result.emitted))
            throw std::invalid_argument("invalid PD commit");
        const int old=pages(past()), peak=held(), width=staged_, prior=std::max(old,retained_);
        const int paid=pages(past()+width);
        before_+=result.emitted;
        ++index_;
        staged_=0;
        terminal_=cancelled || result.stop || before_==limit_;
        retained_=(result.retain && !terminal_) ? peak : 0;
        // A terminal row is followed by release of its logical pages by the owner.
        return {s,start_,width,result.emitted,old,paid,pages(past()),cancelled,terminal_,
                prior,peak,terminal_ ? 0 : held()};
    }
};

} // namespace sf21
