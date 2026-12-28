#pragma once
#include "../fast/diagnostics.hpp"
#include "billing.hpp"
#include "scenario.hpp"
#include "lookup22.hpp"
#include "../fast/chain_history.hpp"

namespace sf21 {

// Owned by the baseline collector. No target tape is passed to a shadow rule.
struct WidthEvidence {
    std::string original;
    std::map<std::string,int> mismatch;
    int probes=0;
    void observe(const WidthPolicy& policy, std::span<const std::uint64_t> visible,
                 const PdStep& s, int cap, const std::vector<std::uint64_t>& proposal) {
        ++probes;
        for (auto& [rule,first]:mismatch) if (first<0) {
            auto shadow=policy;
            shadow.rule=rule;
            if (shadow.offer(visible,s,cap)!=proposal) first=s.index;
        }
    }
};

// The program is private to the runtime. Only width() and retire() are
// registered with the engine. The online selector never receives a plan.
class StepProgram {
    struct Verification {
        std::uint64_t eos;
        TokenSequence positions; // draft, then target, with the same number of positions
    };
    struct Plan {
        StepPlan steps;
        std::optional<std::uint64_t> first;
        int context_index = -1;
        std::uint64_t context = 0;
        std::map<std::uint64_t,std::vector<Verification>> cases;
        // Content transitions are consumed at retirement, never by the scheduler.
        std::map<std::uint64_t,std::pair<std::uint64_t,std::uint64_t>> edges;
        std::optional<std::uint64_t> eos;
        bool context_first = false;
    };
    using Key = std::pair<int,int>;
    std::map<Key,Plan> plans_;
    std::map<Key,PromptLookup> lookups_;
    std::map<std::tuple<int,int,int>,TokenSequence> replies_;
    std::optional<ChainHistory> history_;
    PdStepSource source_;
    // Intentionally omitted from the copy constructor. Forks do not observe.
    std::map<int,WidthEvidence*> tracked_;
    Billing& billing_;
    struct Attempt {
        bool speculative;
        std::optional<VerificationLedger> bill;
    };
    std::vector<Attempt> attempts_;
    std::size_t next_ = 0, snapshot_rows_ = 0;
    bool step_stats_ = false;
    std::ofstream lookup_log_;
    std::ofstream grants_, switches_;
    bool slots_=false;
    std::ofstream steps_, tokens_, commits_, ledger_, staged_, prompts_, redirects_, responses_;
    CsvRows steps_rows{steps_}, tokens_rows{tokens_}, staged_rows{staged_}, commits_rows{commits_};

    static TokenSequence labels(std::istream& row) {
        TokenSequence out;
        std::string token;
        while (row >> token) out.push_back(number<std::uint64_t>(token));
        return out;
    }

    void read(const std::string& file, int count, bool compact) {
        std::ifstream in(file);
        std::string line;
        std::vector<TokenSequence> prompts(count);
        bool explicit_prompts = false;
        while (std::getline(in, line)) {
            std::istringstream row(line);
            std::string kind;
            int id, attempt;
            if (!(row >> kind >> id) || id < 0 || id >= count)
                throw std::invalid_argument("invalid generation row: " + line);
            if (kind == "tokens") {
                if (!prompts[id].empty()) throw std::invalid_argument("duplicate prompt");
                prompts[id] = labels(row);
                if (prompts[id].empty()) throw std::invalid_argument("missing prompt labels");
                explicit_prompts = true;
                continue;
            }
            if (!(row >> attempt) || attempt < 0) throw std::invalid_argument("invalid step attempt");
            Key key{id, attempt};
            if (kind == "plan") {
                auto [it, inserted] = plans_.try_emplace(key);
                if (!inserted) throw std::invalid_argument("duplicate generation plan");
                auto& p = it->second.steps;
                std::string seed, first;
                fields(row, p.width, p.accept, p.stop_ppm, seed, first);
                p.seed = number<std::uint64_t>(seed);
                it->second.first = number<std::uint64_t>(first);
            } else if (kind == "ngram") {
                std::string eos,rule,mem;
                if (!plans_.contains(key) || lookups_.contains(key) || !(row>>eos>>rule>>mem) ||
                    !WidthPolicy::valid(rule) ||
                    (mem!="hold" && mem!="trim"))
                    throw std::invalid_argument("ngram requires plan, id attempt eos rule hold|trim targets...");
                auto& step=plans_.at(key).steps;
                if (step.width>64 || step.accept) throw std::invalid_argument("ngram needs width <= 64 and zero preset hits");
                step.target_slot=slots_=true;
                step.retain=mem=="hold";
                lookups_.emplace(key,PromptLookup{number<std::uint64_t>(eos),labels(row),{},{},WidthPolicy{rule}});
            } else if (kind == "lookup") {
                std::string eos;
                if (!plans_.contains(key) || lookups_.contains(key) || !(row>>eos))
                    throw std::invalid_argument("expected one lookup id attempt eos targets...");
                lookups_.emplace(key,PromptLookup{number<std::uint64_t>(eos),labels(row),{},{}});
            } else if (kind == "next") {
                auto& p = plans_.at(key);
                const auto edge = labels(row);
                if (edge.size()!=4 || (p.eos && *p.eos!=edge[3]) ||
                    !p.edges.emplace(edge[0],std::pair{edge[1],edge[2]}).second)
                    throw std::invalid_argument("expected unique next id attempt previous draft target eos");
                p.eos = edge[3];
            } else if (kind == "context") {
                auto& p = plans_.at(key);
                if (p.context_index>=0) throw std::invalid_argument("duplicate initial context");
                fields(row,p.context_index);
                if (p.context_index<0) throw std::invalid_argument("context requires a prompt index");
                p.context_first = true;
            } else if (kind == "response") {
                int tool;
                if (!(row >> tool) || tool < 0) throw std::invalid_argument("missing tool attempt");
                auto data = labels(row);
                if (data.empty() || !replies_.emplace(std::tuple{id,attempt,tool},std::move(data)).second)
                    throw std::invalid_argument("empty or duplicate tool response");
            } else if (kind == "verify") {
                auto& plan = plans_.at(key);
                int index;
                std::string value, eos;
                if (!(row >> index >> value >> eos) || index < 0 ||
                    (plan.context_index >= 0 && plan.context_index != index))
                    throw std::invalid_argument("verify requires one context position per attempt");
                plan.context_index = index;
                auto data = labels(row);
                if (data.empty() || data.size()%2)
                    throw std::invalid_argument("verify requires equal draft and target lengths");
                plan.cases[number<std::uint64_t>(value)].push_back(
                    {number<std::uint64_t>(eos), std::move(data)});
            } else if (kind == "reply") {
                StepReply r{};
                if (!(row >> r.accepted >> r.stop_after) || !plans_.contains(key))
                    throw std::invalid_argument("reply needs a matching plan, acceptance and stop position");
                r.target = labels(row);
                plans_.at(key).steps.script.push_back(std::move(r));
            } else throw std::invalid_argument("unknown generation directive: " + kind);
        }
        if (!in.eof()) throw std::invalid_argument("cannot read generation file " + file);
        for (const auto& [key,p] : plans_) {
            if (lookups_.contains(key) && (!explicit_prompts || p.steps.width<=1 || p.eos || !p.cases.empty() ||
                             p.steps.stop_ppm || !p.steps.script.empty()))
                throw std::invalid_argument("lookup requires tokens, a draft width and one target stream");
            if (p.context_first && !p.eos)
                throw std::invalid_argument("context requires next rules");
            if (p.eos && (!explicit_prompts || !p.cases.empty() || !p.steps.script.empty() || p.steps.stop_ppm))
                throw std::invalid_argument("next requires tokens and exclusive content-driven stopping");
        }
        if (explicit_prompts) history_.emplace(std::move(prompts), compact);
        else if (compact) throw std::invalid_argument("--chain-history requires explicit prompt tokens");
        else if (!replies_.empty() || std::any_of(plans_.begin(),plans_.end(),
                     [](const auto& p){return !p.second.cases.empty();}))
            throw std::invalid_argument("response and verify require explicit prompt tokens");
    }

public:
    StepProgram(const StepProgram& other, Billing& billing)
        : plans_(other.plans_), lookups_(other.lookups_), replies_(other.replies_), history_(other.history_), source_(other.source_),
          billing_(billing), attempts_(other.attempts_), next_(other.next_),
          snapshot_rows_(other.source_.records().size()), step_stats_(other.step_stats_), slots_(other.slots_) {}
    void track(int id,WidthEvidence& proof) {
        auto* v=source_.verifier_as<PromptLookup>(id);
        if (!v || v->policy.rule.empty()) throw std::invalid_argument("width action needs an ngram request");
        proof.original=v->policy.rule;
        tracked_.emplace(id,&proof);
    }
    PdGeneration hooks() {
        auto h=source_.hooks();
        if (slots_) h.width=[this](const PdStep& s) {
            const int cap=source_.width(s);
            auto* v=source_.verifier_as<PromptLookup>(s.id);
            if (v && !v->policy.rule.empty()) {
                const int width=v->choose(s,cap);
                if (auto it=tracked_.find(s.id);it!=tracked_.end())
                    it->second->observe(v->policy,v->visible,s,cap,v->proposal);
                return width;
            }
            return cap;
        };
        return h;
    }
    void apply_width(int id,Time time,const std::string& rule) {
        auto* v=source_.verifier_as<PromptLookup>(id);
        if (!v || v->policy.rule.empty()) throw std::invalid_argument("width action needs an ngram request");
        switches_ << id << ',' << time << ',' << v->policy.rule << ',' << rule << '\n';
        v->policy.rule=rule;
    }
    void resume(const std::filesystem::path& dir) {
        steps_ = output(dir / "steps.csv", true);
        if (!billing_.selection()) tokens_ = output(dir / "step_tokens.csv", true);
        if (!billing_.selection()) commits_ = output(dir / "committed.csv", true);
        ledger_ = output(dir / "generation.csv", true);
        if (!billing_.selection()) staged_ = output(dir / "staged.csv", true);
        redirects_ = output(dir / "redirects.csv", true);
        if (history_) prompts_ = output(dir / "prompts.csv", true);
        if (!replies_.empty()) responses_ = output(dir / "responses.csv", true);
        if (!lookups_.empty()) lookup_log_ = output(dir / "lookup.csv", true);
        if (slots_) grants_ = output(dir / "drafts.csv", true);
        if (slots_) switches_ = output(dir / "switches.csv", true);
    }
    StepProgram(PdEngine& pd, Billing& billing, const Options& opt)
        : billing_(billing), steps_(output(opt.out / "steps.csv")),
          ledger_(output(opt.out / "generation.csv")) {
        if (!billing.selection()) {
            tokens_=output(opt.out / "step_tokens.csv");
            commits_=output(opt.out / "committed.csv");
            staged_=output(opt.out / "staged.csv");
        }
        read(opt.steps, pd.templates(), opt.chain_history);
        if (!opt.sweep_mode.empty() && opt.sweep_mode!="deep")
            for (auto& [key,plan]:plans_) plan.steps.freeze();
        if (!lookups_.empty()) {
            if (billing.selection()) throw std::invalid_argument("lookup requires detailed output");
            lookup_log_ = output(opt.out/"lookup.csv");
            lookup_log_ << "time_ns,dispatch_id,step,offset,proposal\n";
        }
        if (slots_) {
            switches_=output(opt.out/"switches.csv");
            switches_ << "dispatch_id,time_ns,previous,chosen\n";
            grants_=output(opt.out/"drafts.csv");
            grants_ << "dispatch_id,step,rule,retain,probe_ns,free,others,prior_hits,prior_trials,candidate,drafted,raw_hits,raw,bonus,ordinary,held_before,held_peak,held_after\n";
        }
        redirects_ = output(opt.out / "redirects.csv");
        redirects_ << "time_ns,dispatch_id,from_d,to_d\n";
        if (history_) {
            prompts_ = output(opt.out / "prompts.csv");
            prompts_ << "dispatch_id,id,attempt,tenant,model,history_tokens,prompt,tokens\n";
        }
        if (!replies_.empty()) {
            responses_ = output(opt.out / "responses.csv");
            responses_ << "time_ns,dispatch_id,id,attempt,tool_attempt,count,tokens\n";
        }
        billing.verification(opt);
        step_stats_=opt.step_stats;
        if (!opt.keep_steps) source_.retention(history_ ? PdStepSource::Keep::LiveTokens : PdStepSource::Keep::Ledger);
        pd.generation(hooks());
        auto cfg = output(opt.out / "execution.csv");
        cfg << "requested,effective,reason,draft_token_ns,explicit_content\n"
            << opt.step_execution << ','
            << (opt.feedback && !opt.loans.empty() ? "step,borrow" :
                opt.feedback && opt.share_links && opt.wire_routes.empty() ? "step,shared_links" :
                opt.feedback && opt.share_links ? "feedback,settled_device" :
                opt.feedback && opt.cache.watch_load && opt.cache.budget_pages ? "step,watch_load" :
                opt.feedback ? "feedback,two_clocks" :
                opt.step_execution == "step" ? "step,requested" : "step,retirement_feedback") << ','
            << std::max<Time>(0,opt.draft_ns) << ',' << bool(history_) << '\n';
        cfg.close();
        steps_ << "time_ns,dispatch_id,id,attempt,step,d,start_ns,past,granted,accepted,corrected,emitted,rejected,returned,pages_before,pages_staged,pages_after,terminal,cancelled\n";
        if (!billing.selection()) tokens_ << "dispatch_id,step,offset,kv_input,output\n";
        if (!billing.selection()) commits_ << "time_ns,dispatch_id,d,key,end_page,reused\n";
        ledger_ << "dispatch_id,id,attempt,generated,verified,drafted,accepted,corrected,rejected,returned,capacity,result,first_token\n";
        if (!billing.selection()) staged_ << "time_ns,dispatch_id,d,step,granted,pages_before,pages_staged\n";
    }
    int response(const ToolAttempt& u, const ModelAttempt& m) {
        auto it = replies_.find({u.id,u.attempt,u.tool_attempt});
        if (it == replies_.end()) return 0;
        const auto& data = it->second;
        responses_ << u.end_ns << ',' << m.input.dispatch_id << ',' << u.id << ',' << u.attempt << ','
                   << u.tool_attempt << ',' << data.size() << ',';
        for (std::size_t i=0; i<data.size(); ++i) responses_ << (i ? " " : "") << data[i];
        responses_ << '\n';
        return history_->tool_reply(u,m,data);
    }
    int submit(PdEngine& pd, const FlowArrival& a, int parent, const FlowResult& node) {
        if (history_) {
            const auto& seq = history_->prompt(a, parent, node);
            auto& plan = plans_[{a.id,a.attempt}];
            if (auto it=lookups_.find({a.id,a.attempt}); it!=lookups_.end()) it->second.visible=seq;
            if (plan.context_index >= 0) plan.context = seq.at(plan.context_index);
            prompts_ << a.dispatch_id << ',' << a.id << ',' << a.attempt << ',' << a.tenant << ','
                     << a.model << ',' << node.history_tokens << ',' << a.prompt << ',';
            for (std::size_t i = 0; i < seq.size(); ++i) prompts_ << (i ? " " : "") << seq[i];
            prompts_ << '\n';
            return pd.submit_content(a.id, seq, a.model, a.tenant);
        }
        if (node.history_tokens) throw std::invalid_argument("history requires tokens for every input suffix");
        const int physical = pd.submit(a.id);
        pd.content(physical, a.tenant, a.model);
        return physical;
    }
    void bind(const Workload& w, const FlowArrival& a) {
        auto& plan = plans_[{a.id,a.attempt}];
        plan.steps.draw_id = w.stable_ids().key(a.id);
        const auto& job = w.graph().at(a.id);
        const bool draft = plan.steps.width > 1;
        PdStepSource::Verifier verifier;
        int ceiling = job.output;
        if (auto it=lookups_.find({a.id,a.attempt}); it!=lookups_.end()) {
            auto& state = it->second;
            state.visible.push_back(*plan.first);
            if (state.visible.back()==state.eos) ceiling=1;
            state.ceiling=ceiling;
            verifier=std::move(state);
        } else if (plan.eos) {
            if (plan.context_first) plan.first = plan.edges.at(plan.context).second;
            if (plan.first==plan.eos) ceiling=1;
            verifier = [table=std::move(plan.edges),eos=*plan.eos,draft](const StepOffer& offer, std::uint64_t tail) {
                StepReply r{};
                for (int i=0; i<offer.width; ++i) {
                    const auto it = table.find(tail);
                    if (it==table.end()) throw std::invalid_argument("missing transition for committed token");
                    const auto [proposal,target] = it->second;
                    const bool same = !draft || proposal==target;
                    r.target.push_back(target);
                    r.accepted += same;
                    if (target==eos) r.stop_after=i+1;
                    // The entire grant is charged. Never expose speculative suffixes.
                    if (!same || r.stop_after) break;
                    tail = target;
                }
                return r;
            };
        } else if (!plan.cases.empty()) {
            // Capture values only. A fork can retire the same in-flight grant
            // independently even after the original workflow has drained.
            verifier = [key=plan.context, cases=std::move(plan.cases)](const StepOffer& offer, std::uint64_t) {
                auto it = cases.find(key);
                if (it == cases.end() || std::size_t(offer.key.step) >= it->second.size())
                    throw std::invalid_argument("no verifier record for this context and step");
                const auto& v = it->second[offer.key.step];
                std::span<const std::uint64_t> tokens(v.positions);
                if (tokens.size() != 2*std::size_t(offer.width))
                    throw std::invalid_argument("verifier width differs from granted positions");
                return verify_tokens(tokens.first(offer.width), tokens.last(offer.width), v.eos);
            };
        }
        const bool slot=plan.steps.target_slot;
        source_.bind(a, ceiling, std::move(plan.steps), plan.first, std::move(verifier));
        attempts_.push_back({draft, {}});
        billing_.bind_step(draft,slot);
    }
    void stage(const PdChanges& c) {
        if (billing_.selection()) return;
        for (const auto& x : c.staged)
            staged_rows.row(x.step.time_ns, ',', x.step.id, ',', x.step.d, ',', x.step.index, ',', x.granted, ',', x.pages_before, ',', x.pages_staged);
    }
    void retire(const PdChanges& c) {
        for (auto x : c.redirected)
            redirects_ << c.time_ns << ',' << x.id << ',' << x.from << ',' << x.to << '\n';
        for (const auto& e : c.steps) {
            const auto& row = source_.records().at(next_++);
            const auto& r = row.result;
            const auto& k = r.offer.key;
            const auto& s = e.step;
            if (row.time_ns != c.time_ns || s.id != k.physical || s.index != k.step || s.d != row.d ||
                e.granted != r.offer.width || e.emitted != r.emitted || e.cancelled != r.cancelled ||
                e.terminal != r.stop || s.past() != r.offer.past)
                throw std::logic_error("physical and generated step disagree");
            auto& a = attempts_.at(s.id);
            if (!a.bill) a.bill.emplace(s.id);
            a.bill->retire(r, a.speculative);
            if (!lookups_.empty() && (!r.cancelled || r.target_slot)) {
                if (const auto* state=source_.verifier_as<PromptLookup>(s.id)) {
                    const int drafted=r.offer.width-int(r.target_slot);
                    if (r.target_slot) {
                        const auto& p=r.cancelled ? state->policy : state->retired;
                        grants_ << s.id << ',' << k.step << ',' << p.rule << ',' << r.retain << ','
                                << p.probe << ',' << p.free << ',' << p.others << ',' << p.hits << ','
                                << p.trials << ',' << p.candidate << ',' << drafted << ','
                                << (r.cancelled ? 0 : state->raw_hits) << ',' << (r.cancelled ? 0 : state->raw)
                                << ',' << r.bonus << ',' << r.ordinary << ',' << e.held_before << ','
                                << e.held_peak << ',' << e.held_after << '\n';
                    }
                    for (int j=0;j<drafted;++j)
                        lookup_log_ << c.time_ns << ',' << s.id << ',' << k.step << ',' << j << ','
                                    << (r.target_slot && !r.cancelled ? state->retired_proposal : state->proposal).at(j) << '\n';
                }
            }
            steps_rows.row(c.time_ns, ',', s.id, ',', k.id, ',', k.attempt, ',', k.step, ',', s.d, ',', e.start_ns, ',', s.past(), ',', e.granted, ',', r.accepted, ',', r.corrected, ',', r.emitted, ',', r.rejected, ',', r.returned, ',', e.pages_before, ',', e.pages_staged, ',', e.pages_after, ',', e.terminal, ',', e.cancelled);
            if (!billing_.selection()) for (int i = 0; i < r.emitted; ++i)
                tokens_rows.row(s.id, ',', k.step, ',', i, ',', r.inputs[i], ',', r.outputs[i]);
        }
        if (next_ != source_.records().size()) throw std::logic_error("missing physical step event");
        if (source_.streaming()) {
            source_.consume();
            next_=0;
        }
        if (!billing_.selection()) for (auto x : c.committed)
            commits_rows.row(c.time_ns, ',', x.id, ',', x.d, ',', x.key, ',', x.end, ',', x.reused);
    }
    void terminal(const ModelAttempt& m, bool capacity) {
        const auto& a = m.input;
        if (history_) history_->terminal(source_,m);
        else source_.close(int(a.dispatch_id));
        source_.release(int(a.dispatch_id));
        const auto& b = attempts_.at(a.dispatch_id).bill;
        if (b && b->outputs() != m.generated) throw std::logic_error("step output ledger drift");
        ledger_ << a.dispatch_id << ',' << a.id << ',' << a.attempt << ',' << m.generated << ',';
        if (b) ledger_ << b->verified() << ',' << b->drafted() << ',' << b->accepted() << ','
                       << b->corrected() << ',' << b->rejected() << ',' << b->returned();
        else ledger_ << "0,0,0,0,0,0";
        ledger_ << ',' << capacity << ',' << outcome_name(m.result) << ',';
        if (m.generated) ledger_ << source_.first_committed(m);
        ledger_ << '\n';
    }
    void close(const std::filesystem::path& dir) {
        if (step_stats_) {
            auto stats=output(dir/"retention.csv");
            stats << "stream,content,record_bytes,vector_slots,remaining_rows,fork_rows,scratch_slots,turn_bytes\n"
                  << source_.streaming() << ',' << bool(history_) << ',' << sizeof(StepRecord)
                  << ',' << source_.records().capacity() << ',' << source_.records().size()
                  << ',' << snapshot_rows_ << ',' << (history_ ? history_->scratch_slots() : 0)
                  << ',' << (history_ ? history_->turn_bytes() : 0) << '\n';
            stats.close();
        }
        steps_rows.flush(); tokens_rows.flush(); staged_rows.flush(); commits_rows.flush();
        if (responses_.is_open()) responses_.close();
        if (lookup_log_.is_open()) lookup_log_.close();
        if (grants_.is_open()) grants_.close();
        if (switches_.is_open()) switches_.close();
        redirects_.close();
        if (prompts_.is_open()) prompts_.close();
        steps_.close(); ledger_.close();
        if (!billing_.selection()) { tokens_.close(); commits_.close(); staged_.close(); }
    }
    void flush() {
        steps_rows.flush(); tokens_rows.flush(); staged_rows.flush(); commits_rows.flush();
        if (responses_.is_open()) responses_.flush();
        if (lookup_log_.is_open()) lookup_log_.flush();
        if (grants_.is_open()) grants_.flush();
        if (switches_.is_open()) switches_.flush();
        redirects_.flush();
        if (prompts_.is_open()) prompts_.flush();
        steps_.flush(); ledger_.flush();
        if (!billing_.selection()) { tokens_.flush(); commits_.flush(); staged_.flush(); }
    }
};
} // namespace sf21
