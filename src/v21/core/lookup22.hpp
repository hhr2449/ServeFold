#pragma once
#include "../flow/native_steps.hpp"
#include "../fabric/step_kv.hpp"

namespace sf21 {

// Proposal code receives no verifier targets or stopping length.
inline std::vector<std::uint64_t> suffix_draft(std::span<const std::uint64_t> seen, int width) {
    std::vector<std::uint64_t> proposal(width,0);
    for (std::size_t n=4;n>0;--n) {
        if (seen.size()<=n) continue;
        auto last=seen.last(n);
        for (auto end=seen.size()-1;end>=n;--end) {
            if (!std::equal(last.begin(),last.end(),seen.begin()+(end-n))) continue;
            std::copy_n(seen.begin()+end,std::min(proposal.size(),seen.size()-end),proposal.begin());
            return proposal;
        }
    }
    return proposal;
}

// Longest suffix of up to three tokens. Ties go to the earliest prior match.
inline std::vector<std::uint64_t> ngram_draft(std::span<const std::uint64_t> seen,int limit) {
    for (int n=3;n>0;--n) {
        for (int end=n;end<int(seen.size());++end) {
            if (!std::equal(seen.end()-n,seen.end(),seen.begin()+end-n)) continue;
            return {seen.begin()+end,seen.begin()+std::min(end+limit,int(seen.size()))};
        }
    }
    return {};
}

// This object has no reference to target tokens. The first scheduling probe
// chooses a grant. A blocked probe and every fork keep that same choice.
struct WidthPolicy {
    std::string rule;
    static bool valid(const std::string& s) {
        return s=="scalar" || s=="fixed" || s=="once" || s=="prefix" || s=="adaptive";
    }
    int hits=0, trials=0, free=0, others=0, candidate=0;
    std::int64_t probe=0;
    std::vector<std::uint64_t> offer(std::span<const std::uint64_t> seen,
                                     const PdStep& s,int cap) {
        free=s.free_pages;
        others=s.contenders;
        probe=s.time_ns;
        auto draft=ngram_draft(seen,cap-1);
        candidate=int(draft.size());
        if (rule=="scalar" || (rule=="once" && s.index)) return {};
        if (rule=="fixed") draft.resize(cap-1,0);
        if (rule=="adaptive") {
            // Explore one position after poor yield. Under competition avoid
            // acquiring a new page for drafts when only one free page remains.
            int n=candidate;
            if (trials && hits*2<trials) n=std::min(n,1);
            if (others && free<=1) n=std::min(n,std::max(0,16*s.held_pages-s.past()-1));
            draft.resize(n);
        }
        return draft;
    }
};

// The checkpoint copies this functor by value. Its prefix contains the prompt
// and only the outputs that this physical attempt has actually committed.
struct PromptLookup {
    std::uint64_t eos;
    std::vector<std::uint64_t> targets, visible, proposal;
    WidthPolicy policy{};
    WidthPolicy retired{};
    std::vector<std::uint64_t> retired_proposal;
    int raw_hits=0, raw=0, prior_hits=0, prior_trials=0, ceiling=0;

    int choose(const PdStep& s,int cap) {
        proposal=policy.offer(visible,s,cap);
        return 1+int(proposal.size());
    }

    StepReply operator()(const StepOffer& offer,std::uint64_t tail) {
        if (visible.size()!=std::size_t(offer.past)+1 || visible.back()!=tail)
            throw std::logic_error("lookup prefix or committed tail changed");
        const bool slot=!policy.rule.empty();
        if (!slot) proposal = suffix_draft(visible,offer.width);
        if (int(proposal.size())!=offer.width-int(slot)) throw std::logic_error("changed pending draft");
        StepReply reply{};
        for (int k=0;k<offer.width;++k) {
            auto token=targets.at(offer.before-1+k);
            reply.target.push_back(token);
            const bool match=k<int(proposal.size()) && token==proposal[k];
            reply.accepted+=match;
            if (!reply.stop_after && token==eos) reply.stop_after=k+1;
            if (!match || (!slot && reply.stop_after)) break;
        }
        raw_hits=reply.accepted;
        raw=int(reply.target.size());
        int n=raw;
        if (slot) {
            // The engine can choose the next grant before delivering this event.
            retired=policy;
            retired_proposal=std::move(proposal);
            policy.hits+=raw_hits;
            policy.trials+=int(retired_proposal.size());
            n=std::min(n,ceiling-offer.before);
            if (reply.stop_after) n=std::min(n,reply.stop_after);
        }
        visible.insert(visible.end(),reply.target.begin(),reply.target.begin()+n);
        return reply;
    }
};
} // namespace sf21
