#pragma once

#include "pd_steps.hpp"

namespace sf21 {

// A suffix is user input, never a proposed draft. Only the selected successful
// attempt can contribute its newly generated tokens to a later prompt.
using TokenSequence = std::vector<std::uint64_t>;

class NativeHistory {
    struct Turn {
        TokenSequence prompt,output,response;
        int tenant=-1;
        std::size_t physical=0;
        bool delivered=false;
    };
    std::vector<TokenSequence> suffix_;
    std::vector<Turn> turns_;

public:
    explicit NativeHistory(std::vector<TokenSequence> suffix)
        : suffix_(std::move(suffix)),turns_(suffix_.size()) {}

    const TokenSequence& prompt(const FlowArrival& a,int parent,const FlowResult& node) {
        auto& turn=turns_.at(a.id);
        if (!a.attempt) {
            turn.tenant=a.tenant;
            if (node.history_tokens) {
                const auto& prev=turns_.at(node.winner<0 ? parent : node.winner);
                if (prev.tenant!=a.tenant || prev.output.empty() ||
                    prev.prompt.size()+prev.output.size()+prev.response.size()!=std::size_t(node.history_tokens))
                    throw std::logic_error("unavailable native history");
                turn.prompt=prev.prompt;
                turn.prompt.insert(turn.prompt.end(),prev.output.begin(),prev.output.end());
                turn.prompt.insert(turn.prompt.end(),prev.response.begin(),prev.response.end());
            }
            const auto& suffix=suffix_[a.id];
            turn.prompt.insert(turn.prompt.end(),suffix.begin(),suffix.end());
        }
        if (turn.prompt.size()!=std::size_t(a.prompt) || turn.tenant!=a.tenant)
            throw std::logic_error("content differs from dispatched prompt");
        return turn.prompt;
    }

    // Model success alone never creates an arrival. The workflow still owns
    // tool completion, conditional gates, candidate selection and delay.
    void terminal(PdStepSource& source,const ModelAttempt& m) {
        source.close(int(m.input.dispatch_id));
        if (m.result==Outcome::Success) {
            auto& turn=turns_[m.input.id];
            turn.output=source.completed(m);
            turn.physical=m.input.dispatch_id;
        }
    }

    // Use as the fourth PdFeedback::retire callback. The workflow calls it once
    // for the successful tool attempt, before computing the selected history.
    int tool_reply(const ToolAttempt& call,const ModelAttempt& m,TokenSequence tokens) {
        auto& turn=turns_.at(m.input.id);
        if (call.timeout || call.id!=m.input.id || call.attempt!=m.input.attempt ||
            m.result!=Outcome::Success || turn.physical!=m.input.dispatch_id ||
            turn.output.empty() || turn.delivered)
            throw std::logic_error("stale or duplicate tool response");
        if (tokens.size()>std::size_t(std::numeric_limits<int>::max()))
            throw std::length_error("tool response exceeds token range");
        turn.delivered=true;
        turn.response=std::move(tokens);
        return int(turn.response.size());
    }
};

} // namespace sf21
