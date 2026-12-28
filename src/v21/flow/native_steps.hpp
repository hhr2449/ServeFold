#pragma once

#include "workload.hpp"
#include <memory>
#include <optional>
#include <span>

namespace sf21 {

// A generation attempt is not a template. Physical IDs are assigned by submit.
struct StepKey {
    int id, attempt, physical, step;
    bool operator==(const StepKey&) const = default;
};

struct StepOffer {
    StepKey key;
    int before, past, width; // emitted so far (incl. P), KV positions, verified positions
};

struct StepReply {
    int accepted;           // length of matching draft prefix, before any stopping
    int stop_after = 0;     // one-based emitted position in this step, zero disables
    std::vector<std::uint64_t> target{}; // optional observed target outputs in this step
};

// Compare an actual verifier output against its draft. A target computed
// beyond the first mismatch used rejected context and cannot be committed.
inline StepReply verify_tokens(std::span<const std::uint64_t> draft,
                               std::span<const std::uint64_t> target,
                               std::optional<std::uint64_t> eos = std::nullopt) {
    if (draft.empty() || target.size()!=draft.size() ||
        draft.size()>std::size_t(std::numeric_limits<int>::max()))
        throw std::invalid_argument("verification needs equally sized nonempty sequences");
    StepReply r{};
    for (std::size_t i=0;i<draft.size();++i) {
        const bool same=draft[i]==target[i];
        r.target.push_back(target[i]);
        r.accepted+=same;
        if (eos && target[i]==*eos) r.stop_after=int(i+1);
        if (!same || r.stop_after) break;
    }
    return r;
}

struct StepResult {
    StepOffer offer;
    int accepted, corrected, emitted, rejected, returned;
    bool stop, cancelled;
    // Materialized KV inputs include the preceding output but exclude the new tail.
    std::vector<std::uint64_t> inputs, outputs;
    int bonus=0, ordinary=0;
    bool target_slot=false, retain=false;
};

struct StepPlan {
    int width = 1, accept = 1; // default is ordinary one-position D service
    int stop_ppm = 0;
    std::uint64_t seed = 0;
    std::vector<StepReply> script; // optional fixed replies, read only on retirement
    int draw_id = -1;
    // Frozen only after input validation. Copies never share a mutable cursor.
    std::shared_ptr<const std::vector<StepReply>> shared;
    bool target_slot=false, retain=false;
    const std::vector<StepReply>& replies() const { return shared ? *shared : script; }
    void freeze() {
        if (!script.empty())
            shared=std::make_shared<const std::vector<StepReply>>(std::move(script));
    }
    int stream_key(int logical) const { return draw_id < 0 ? logical : draw_id; }
};

// One instance per physical attempt. The caller owns the P completion, D credits,
// time, scheduling, and physical release. Reading width never consumes a reply.
class NativeSteps {
    StepKey next_;
    int prompt_, limit_, before_ = 1;
    std::uint64_t tail_;
    StepPlan plan_;
    bool done_ = false;
    void check(StepKey key) const {
        if (done_ || key != next_) throw std::logic_error("stale native generation step");
    }
    bool stop_at(int position) const {
        const auto u=flow_draw(plan_.seed,plan_.stream_key(next_.id),next_.attempt,position,0);
        return std::uint64_t(u)*1000000 < (std::uint64_t(plan_.stop_ppm)<<32);
    }
public:
    // first_token labels the P output; no D step exists for a one-output request.
    NativeSteps(int id, int attempt, int physical, int prompt, int limit,
                std::uint64_t first_token, StepPlan plan = {})
        : next_{id,attempt,physical,0}, prompt_(prompt), limit_(limit), tail_(first_token),
          plan_(std::move(plan)), done_(limit==1) {
        if (id<0 || attempt<0 || physical<0 || prompt<=0 || limit<=0 ||
            prompt>std::numeric_limits<int>::max()-(limit-1) || plan_.width<1 ||
            plan_.accept<0 || plan_.stop_ppm<0 || plan_.stop_ppm>1000000)
            throw std::invalid_argument("invalid native generation plan");
    }

    StepOffer offer(StepKey key) const {
        check(key);
        const int past=prompt_+(before_-1);
        return {key,before_,past,std::min(plan_.width,plan_.target_slot ? 524288-past : limit_-before_)};
    }

    // Only the physical prefill retirement may decide whether there is any D work.
    bool stop_first() {
        if (before_!=1 || next_.step!=0) throw std::logic_error("late first token decision");
        if (!done_ && plan_.replies().empty() && plan_.stop_ppm) done_=stop_at(1);
        return done_;
    }

    // External verifiers may provide actual target token IDs for this retirement.
    // The accepted prefix and optional target correction are the only visible outputs.
    StepResult settle(StepKey key, int width, const StepReply& reply, std::span<const std::uint64_t> tokens = {},
                      bool cancelled = false) {
        auto a=offer(key);
        if (width<=0 || width>a.width) throw std::invalid_argument("invalid native grant width");
        a.width=width; // a worker may grant a shorter final chunk
        if (cancelled) {
            done_=true;
            return {a,0,0,0,width-int(plan_.target_slot),width,true,true,{},{},0,0,plan_.target_slot,plan_.retain};
        }
        const int drafted=width-int(plan_.target_slot);
        if (reply.accepted<0 || reply.accepted>drafted)
            throw std::invalid_argument("invalid accepted prefix");
        const int available=reply.accepted+(reply.accepted<width);
        if (reply.stop_after<0 || reply.stop_after>available)
            throw std::invalid_argument("stop beyond committed prefix");
        const int n=std::min(limit_-before_,reply.stop_after ? reply.stop_after : available);
        const int keep=std::min(n,reply.accepted);
        if (tokens.empty()) tokens=reply.target;
        if (!tokens.empty() && tokens.size()<static_cast<std::size_t>(n))
            throw std::invalid_argument("missing target tokens");
        const int bonus=plan_.target_slot && drafted>0 && keep==drafted && n>keep;
        const int ordinary=plan_.target_slot && !drafted && n;
        StepResult r{a,keep,n-keep-bonus-ordinary,n,drafted-keep,width-n,
                     reply.stop_after!=0 || n==limit_-before_,false,{},{},bonus,ordinary,
                     plan_.target_slot,plan_.retain};
        r.inputs.reserve(n);
        r.outputs.reserve(n);
        auto tail=tail_;
        for (int i=0;i<n;++i) {
            r.inputs.push_back(tail);
            tail=tokens.empty() ? synthetic(before_+i+1) : tokens[i];
            r.outputs.push_back(tail);
        }
        tail_=tail;
        before_+=n;
        ++next_.step;
        done_=r.stop;
        return r;
    }

    // Deterministic content labels are synthetic. They are independent of placement.
    std::uint64_t synthetic(int position) const {
        return flow_draw(plan_.seed,plan_.stream_key(next_.id),next_.attempt,position,2);
    }

    StepResult retire(StepKey key, int width, bool cancelled=false) {
        check(key);
        if (cancelled) return settle(key,width,{}, {},true);
        if (width<1 || width>offer(key).width)
            throw std::invalid_argument("invalid native grant width");
        if (!plan_.replies().empty())
            return settle(key,width,plan_.replies().at(key.step));
        const int accept=std::min(plan_.accept,width);
        StepReply answer{accept};
        if (plan_.stop_ppm) {
            const int available=accept+(accept<width);
            for (int i=1;i<=available;++i) {
                if (stop_at(before_+i)) {
                    answer.stop_after=i;
                    break;
                }
            }
        }
        return settle(key,width,answer);
    }

    int produced() const { return before_; }
    bool done() const { return done_; }
};

} // namespace sf21
