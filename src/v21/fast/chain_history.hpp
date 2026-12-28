#pragma once
#include "../flow/native_history.hpp"
#include <algorithm>
#include <memory>

namespace sf21 {

// C's private adapter. The prompt view is valid until the next submission.
// Immutable labels may be shared by a fork. Branch-local turns are indexed,
// so neither a new winner nor a late tool completion can rewrite a child.
class ChainHistory {
    using Tokens=std::shared_ptr<const TokenSequence>;
    struct Edge {
        int parent=-1;
        Tokens output, response;
    };
    struct Turn {
        int tenant=-1;
        std::size_t physical=0, extent=0;
        Edge prefix;
        Tokens output,response;
    };
    std::optional<NativeHistory> flat_;
    std::shared_ptr<const std::vector<TokenSequence>> suffix_;
    std::vector<Turn> turns_;
    TokenSequence scratch_;
    static std::size_t count(const Tokens& p) { return p ? p->size() : 0; }
public:
    ChainHistory(std::vector<TokenSequence> labels,bool compact) {
        if (!compact) flat_.emplace(std::move(labels));
        else {
            turns_.resize(labels.size());
            suffix_=std::make_shared<const std::vector<TokenSequence>>(std::move(labels));
        }
    }
    ChainHistory(const ChainHistory& old)
        : flat_(old.flat_), suffix_(old.suffix_), turns_(old.turns_) {}

    const TokenSequence& prompt(const FlowArrival& a,int parent,const FlowResult& node) {
        if (flat_) return flat_->prompt(a,parent,node);
        auto& t=turns_.at(a.id);
        if (!a.attempt) {
            if (t.tenant!=-1) throw std::logic_error("duplicate first prompt");
            t.tenant=a.tenant;
            if (node.history_tokens) {
                const int id=node.winner<0 ? parent : node.winner;
                const auto& p=turns_.at(id);
                if (p.tenant!=a.tenant || !count(p.output) ||
                    p.extent+count(p.output)+count(p.response)!=std::size_t(node.history_tokens))
                    throw std::logic_error("unavailable native history");
                t.prefix={id,p.output,p.response};
            }
            t.extent=node.history_tokens+suffix_->at(a.id).size();
        }
        if (t.extent!=std::size_t(a.prompt) || t.tenant!=a.tenant)
            throw std::logic_error("content differs from dispatched prompt");
        scratch_.resize(t.extent);
        auto at=scratch_.end();
        auto prepend=[&](const TokenSequence& part) {
            at=std::copy_backward(part.begin(),part.end(),at);
        };
        for (int id=a.id; id>=0;) {
            prepend((*suffix_)[id]);
            const auto& e=turns_[id].prefix;
            if (e.response) prepend(*e.response);
            if (e.output) prepend(*e.output);
            id=e.parent;
        }
        return scratch_;
    }
    void terminal(PdStepSource& source,const ModelAttempt& m) {
        if (flat_) return flat_->terminal(source,m);
        source.close(int(m.input.dispatch_id));
        if (m.result==Outcome::Success) {
            auto& t=turns_[m.input.id];
            t.output=std::make_shared<const TokenSequence>(source.completed(m));
            t.physical=m.input.dispatch_id;
        }
    }
    int tool_reply(const ToolAttempt& call,const ModelAttempt& m,TokenSequence tokens) {
        if (flat_) return flat_->tool_reply(call,m,std::move(tokens));
        auto& t=turns_.at(m.input.id);
        if (call.timeout || call.id!=m.input.id || call.attempt!=m.input.attempt ||
            m.result!=Outcome::Success || t.physical!=m.input.dispatch_id ||
            !count(t.output) || t.response)
            throw std::logic_error("stale or duplicate tool response");
        if (tokens.size()>std::size_t(std::numeric_limits<int>::max()))
            throw std::length_error("tool response exceeds token range");
        t.response=std::make_shared<const TokenSequence>(std::move(tokens));
        return int(t.response->size());
    }
    std::size_t scratch_slots() const { return scratch_.capacity(); }
    std::size_t turn_bytes() const { return sizeof(Turn)*turns_.capacity(); }
};
} // namespace sf21
