#pragma once
#include "options.hpp"
#include "../fast/diagnostics.hpp"
#include "../cost/device_batch.hpp"
#include "../fabric/pd_engine.hpp"
#include "../cost/fpm_table.hpp"
#include "../cost/step4090.hpp"
#include "../cost/pipeline.hpp"
#include "../cost/collective.hpp"
#include "../cost/verification.hpp"
#include "../cost/wire_routes.hpp"
#include "../cost/fleet.hpp"
#include <optional>

namespace sf21 {
class Billing {
    std::optional<FpmTable> table_;
    std::optional<Step4090> fit_;
    std::optional<Fleet> fleet_;
    std::optional<Pipeline> pipeline_;
    std::optional<TensorParallel> tensor_;
    std::optional<ExpertParallel> expert_;
    std::map<std::pair<int, int>, ExpertToken> routes_;
    std::vector<int> template_ids_;
    int ranks_ = 0;
    std::ofstream rounds_, grants_, intervals_;
    std::ofstream verification_;
    CsvRows verification_rows{verification_}, rounds_rows{rounds_}, grants_rows{grants_};
    bool select_output_ = false;
    Time draft_ns_ = 0;
    enum class Draft { None, Full, TargetSlot };
    std::vector<Draft> drafts_;
    std::optional<WireRoutes> wires_;
    PdEngine* engine_ = nullptr;
    std::ofstream messages_;
    std::uint64_t index_ = 0;

    struct Live {
        DeviceBatch work;
        Time begin;
        Batch::Shape shape;
        int context;
        Time verified, drafted, draft_cost;
    };
    bool async_ = false;
    std::map<std::pair<char,int>,Live> live_;
    std::ofstream nodes_;
    std::vector<ExpertToken> expert_tokens(const PdRound& r) const {
        std::vector<ExpertToken> tokens;
        for (auto g : r.grants) {
            const int id = template_ids_.empty() ? g.id : template_ids_.at(g.id);
            for (int i = 0; i < g.tokens; ++i)
                tokens.push_back(routes_.at({id, g.past+i}));
        }
        return tokens;
    }

    Time charge(const PdRound& r) {
        const Batch batch(r.grants);
        auto [np, p, pkv, nd, dkv] = batch.shape();
        Time ns;
        const char* scope;
        const char stage = r.stage == PdStage::Prefill ? 'P' : 'D';
        const bool verify = verification_.is_open() && stage == 'D';
        Time verified = 0, drafted = 0, draft_cost = 0;
        if (verify) {
            // Multi-position D verification is not prefill. Count recipients
            // and pre-grant contexts here, all positions in verification.csv.
            np = p = pkv = nd = dkv = 0;
            for (auto g : r.grants) {
                ++nd;
                dkv += g.past;
                verified += g.tokens;
                const auto kind=drafts_.at(g.id);
                if (kind!=Draft::None) drafted += g.tokens-int(kind==Draft::TargetSlot);
            }
            draft_cost = cost_detail::multiply(drafted, draft_ns_);
        }
        const Time start = cost_detail::add(r.start_ns,draft_cost);
        if (async_) {
            DevicePlan plan;
            if (tensor_) plan = tensor_->plan(batch,verify);
            else if (pipeline_) plan = pipeline_->plan(r.grants,verify);
            else plan = expert_->plan(batch,expert_tokens(r));
            if (!select_output_) for (const auto& g : r.grants)
                grants_rows.row(index_, ',', g.id, ',', g.tokens, ',', g.past, ',', g.outputs);
            Live x{DeviceBatch(std::move(plan),start,index_++,stage,r.worker), r.start_ns,
                   {np,p,pkv,nd,dkv},batch.max_context(),verified,drafted,draft_cost};
            auto [it,fresh] = live_.emplace(std::pair{stage,r.worker},std::move(x));
            if (!fresh) throw std::logic_error("overlapping device batches on one worker");
            return it->second.work.advance(*engine_,*wires_,r.start_ns);
        }
        const auto reserve = wires_ ? wires_->bind(*engine_, stage, r.worker, index_, messages_) : ReserveWire{};
        if (fleet_) {
            const auto run = fleet_->schedule(stage, r.worker, start, r.grants);
            ns = run.ns;
            scope = "fleet";
            for (const auto& g : run.groups) {
                intervals_ << index_ << ',' << g.model;
                for (auto n : g.shape) intervals_ << ',' << n;
                intervals_ << ',' << g.max_context << ',' << g.start_ns << ',' << g.end_ns << ','
                           << g.support << ',' << g.mixed << ',' << g.base_interpolated << ','
                           << g.base_clamped << ',' << g.decode_interpolated << '\n';
            }
        } else if (table_) {
            const auto estimate = table_->estimate(batch);
            ns = estimate.ns;
            scope = estimate.outside_marginals ? "outside_marginals" : "table";
        } else if (fit_) {
            const auto estimate = fit_->estimate(batch);
            ns = estimate.ns;
            using Support = Step4090::Support;
            scope = estimate.support == Support::clamped ? "clamped" :
                    estimate.support == Support::interpolated ? "interpolated" :
                    estimate.support == Support::mixed ? "mixed" : "pure_bucket";
        } else if (tensor_) {
            const auto run = tensor_->schedule(start, batch, reserve, verify);
            ns = run.end_ns() - start;
            scope = "synthetic_tensor";
            intervals_ << index_ << ',' << run.ready_ns << ',' << run.local_end_ns << ','
                       << run.reduce_end_ns << ',' << run.phases << ',' << run.phase_ns << ','
                       << run.shard_bytes << ',' << run.wire_bytes << ',' << run.overlap_ns() << '\n';
        } else if (expert_) {
            std::vector<ExpertToken> tokens;
            for (auto g : r.grants) {
                // Expert assignments belong to the input template. A retry
                // or reordering changes the physical grant ID, not its tokens.
                const int id = template_ids_.empty() ? g.id : template_ids_.at(g.id);
                for (int i = 0; i < g.tokens; ++i) {
                    const int pos = g.past + i;
                    auto it = routes_.find({id, pos});
                    if (it == routes_.end())
                        throw std::invalid_argument("missing expert route for ID " + std::to_string(id)
                                                    + " position " + std::to_string(pos));
                    tokens.push_back(it->second);
                }
            }
            const auto run = expert_->schedule(start, batch, tokens, reserve);
            ns = run.end_ns() - start;
            scope = "synthetic_expert";
            auto transfers = [&](const char* kind, const Exchange& x) {
                for (auto s : x.sends)
                    intervals_ << index_ << ',' << kind << ',' << s.src << ',' << s.dst << ','
                               << s.bytes << ',' << s.start_ns << ',' << s.end_ns << '\n';
            };
            transfers("dispatch", run.dispatch);
            for (int rank = 0; rank < ranks_; ++rank)
                intervals_ << index_ << ",compute," << rank << ',' << rank << ",0,"
                           << run.dispatch.end_ns << ',' << run.dispatch.end_ns + run.rank_busy_ns[rank] << '\n';
            transfers("combine", run.combine);
        } else if (pipeline_) {
            const auto run = pipeline_->schedule(start, r.grants, reserve, verify);
            ns = run.end_ns - start;
            scope = "synthetic_pipeline";
            for (auto i : run.intervals)
                intervals_ << index_ << ',' << i.micro << ',' << i.stage << ',' << i.first_grant
                           << ',' << i.count << ',' << i.activation << ',' << i.start_ns << ','
                           << i.end_ns << ',' << i.bytes << '\n';
        } else if (verify) {
            ns = verification_price(r.grants, r.launch_ns, r.token_ns, 0, 0).target_ns;
            scope = "verification";
        } else {
            ns = PositionCost(r.launch_ns, r.token_ns).round(batch);
            scope = "position";
        }
        if (verify) {
            verification_rows.row(index_, ',', r.worker, ',', r.start_ns, ',', cost_detail::add(start,ns), ',', verified, ',', drafted, ',', draft_cost, ',', ns);
            ns = cost_detail::add(draft_cost,ns);
        }
        rounds_rows.row(index_, ',', r.start_ns, ',', stage, ',', r.worker, ',', np, ',', p, ',', pkv, ',', nd, ',', dkv, ',', batch.max_context(), ',', ns, ',', scope);
        if (!select_output_) for (const auto& g : r.grants)
            grants_rows.row(index_, ',', g.id, ',', g.tokens, ',', g.past, ',', g.outputs);
        ++index_;
        return ns;
    }
public:
    Billing() = default;
    Billing(const Billing& b)
        : table_(b.table_), fit_(b.fit_), fleet_(b.fleet_), pipeline_(b.pipeline_), tensor_(b.tensor_),
          expert_(b.expert_), routes_(b.routes_), template_ids_(b.template_ids_), ranks_(b.ranks_),
          select_output_(b.select_output_), draft_ns_(b.draft_ns_), drafts_(b.drafts_), wires_(b.wires_), index_(b.index_), async_(b.async_), live_(b.live_) {}
    PdProgress progress() {
        if (!async_) return {};
        return [this](PdStage s, int worker, Time now, std::span<const Time> delivered) -> Time {
            const char side = s == PdStage::Prefill ? 'P' : 'D';
            const auto key = std::pair{side,worker};
            auto& x = live_.at(key);
            auto& b = x.work;
            const auto delta = b.advance(*engine_,*wires_,now,delivered);
            if (delta) return delta;
            b.write_wire(messages_);
            b.write_nodes(nodes_);
            rounds_ << b.round << ',' << x.begin << ',' << side << ',' << worker;
            for (auto k : x.shape) rounds_ << ',' << k;
            rounds_ << ',' << x.context << ',' << now-x.begin << ','
                    << (tensor_ ? "flow_tensor" : pipeline_ ? "flow_pipeline" : "flow_expert") << '\n';
            if (x.verified)
                verification_ << b.round << ',' << worker << ',' << x.begin << ',' << now << ','
                              << x.verified << ',' << x.drafted << ',' << x.draft_cost << ','
                              << now-b.start_ns << '\n';
            live_.erase(key);
            return 0;
        };
    }
    void enable_async(PdEngine& pd, const std::filesystem::path& path) {
        async_ = true;
        nodes_ = output(path / "device_nodes.csv");
        nodes_ << DeviceBatch::header;
        pd.progress(progress());
    }

    PdClock callback() {
        return [this](const PdRound& r) { return charge(r); };
    }
    void resume(PdEngine& engine, const std::filesystem::path& dir) {
        engine_ = &engine;
        if (std::filesystem::exists(dir / "rounds.csv")) {
            rounds_ = output(dir / "rounds.csv", true);
            if (!select_output_) grants_ = output(dir / "grants.csv", true);
        }
        if (std::filesystem::exists(dir / "verification.csv"))
            verification_ = output(dir / "verification.csv", true);
        if (async_) nodes_ = output(dir / "device_nodes.csv", true);
        if (wires_) messages_ = output(dir / "wire.csv", true);
        if (fleet_) intervals_ = output(dir / "groups.csv", true);
        if (tensor_ || expert_ || pipeline_)
            intervals_ = output(dir / (tensor_ ? "tensor.csv" : expert_ ? "expert.csv" : "pipeline.csv"), true);
    }
    void route(PdEngine& pd, const std::string& file, const std::filesystem::path& dir) {
        if (!tensor_ && !pipeline_ && !expert_)
            throw std::invalid_argument("--wire-routes requires a tensor, expert or pipeline clock");
        engine_ = &pd;
        wires_.emplace(file);
        messages_ = output(dir / "wire.csv");
        messages_ << WireRoutes::header;
    }
    void verification(const Options& opt) {
        draft_ns_ = std::max<Time>(0, opt.draft_ns);
        verification_ = output(opt.out / "verification.csv");
        verification_ << "round,d,start_ns,end_ns,verified,drafted,draft_ns,target_ns\n";
    }
    void bind_step(bool speculative,bool target_slot=false) {
        drafts_.push_back(target_slot ? Draft::TargetSlot : speculative ? Draft::Full : Draft::None);
    }
    void bind_template(int id, int model) {
        if (expert_) template_ids_.push_back(id);
        if (fleet_) fleet_->bind(model);
    }

    void check_fleet(int np, int nd, bool paired, const std::vector<ReplicaBudget>& replicas) const {
        if (!fleet_) return;
        for (int i = 0; i < np + nd; ++i) {
            const int n = i < np ? fleet_->ranks('P', i) : fleet_->ranks('D', i-np);
            if (paired && i >= np) fleet_->require_pair(i-np);
            if (!replicas.empty() && n != replicas[paired ? i % np : i].ranks)
                throw std::invalid_argument("fleet rank mismatch");
        }
    }

    int ranks() const { return ranks_; }
    bool selection() const { return select_output_; }
    PdClock configure(const std::string& name, const std::filesystem::path& dir, bool selection) {
        select_output_ = selection;
        auto manifest = output(dir / "clock.txt");
        manifest << (name.empty() ? "native-position" : name) << '\n';
        if (name.empty()) {
            manifest.close();
            return {};
        }
        using Profile = Step4090::Profile;
        if (name.starts_with("fleet:")) {
            fleet_.emplace(name.substr(6));
            fleet_->describe(manifest);
            intervals_ = output(dir / "groups.csv");
            intervals_ << "round,model,np,p,pkv,nd,dkv,max_context,start_ns,end_ns,support,mixed,base_interpolated,base_clamped,decode_interpolated\n";
        } else if (name.starts_with("fpm:")) {
            table_.emplace(name.substr(4), FpmTable::h200_tp2);
            ranks_ = 2;
            manifest << table_->manifest() << '\n';
        } else if (name.starts_with("tensor:")) {
            std::ifstream file(name.substr(7));
            Time p, d, bytes, setup, rate, local;
            if (!(file >> ranks_ >> p >> d >> bytes >> setup >> rate >> local) || !(file >> std::ws).eof())
                throw std::invalid_argument("invalid tensor configuration");
            tensor_.emplace(ranks_, Cost(p, d), bytes, WirePrice(setup, rate), local);
            intervals_ = output(dir / "tensor.csv");
            intervals_ << "round,ready_ns,local_end_ns,reduce_end_ns,phases,phase_ns,shard_bytes,wire_bytes,overlap_ns\n";
        } else if (name.starts_with("expert:")) {
            std::ifstream file(name.substr(7));
            int top, count;
            Time bytes, setup, rate;
            if (!(file >> ranks_ >> top >> count >> bytes >> setup >> rate) || count <= 0)
                throw std::invalid_argument("invalid expert header");
            std::vector<Expert> experts;
            for (int i = 0; i < count; ++i) {
                Expert e;
                if (!(file >> e.rank >> e.ns_per_token)) throw std::invalid_argument("invalid expert");
                experts.push_back(e);
            }
            expert_.emplace(ranks_, top, std::move(experts), bytes, WirePrice(setup, rate));
            while (!(file >> std::ws).eof()) {
                int id, pos;
                ExpertToken token;
                if (!(file >> id >> pos >> token.origin) || id < 0 || pos < 0)
                    throw std::invalid_argument("invalid token route");
                token.experts.resize(top);
                for (int& target : token.experts)
                    if (!(file >> target)) throw std::invalid_argument("missing top-k expert");
                if (!routes_.emplace(std::pair{id, pos}, std::move(token)).second)
                    throw std::invalid_argument("duplicate token route");
            }
            intervals_ = output(dir / "expert.csv");
            intervals_ << "round,kind,src,dst,bytes,start_ns,end_ns\n";
        } else if (name.starts_with("pipeline:")) {
            std::ifstream file(name.substr(9));
            int count, width;
            if (!(file >> count >> width) || count < 1) throw std::invalid_argument("invalid pipeline header");
            std::vector<PipelineStage> stages;
            std::vector<ActivationLink> links;
            Time a, b, c;
            for (int i = 0; i < count; ++i) {
                if (!(file >> a >> b >> c)) throw std::invalid_argument("missing pipeline stage");
                stages.push_back({Cost(a, b), c});
            }
            for (int i = 1; i < count; ++i) {
                if (!(file >> a >> b >> c)) throw std::invalid_argument("missing activation link");
                links.push_back({WirePrice(a, b), c});
            }
            if (!(file >> std::ws).eof()) throw std::invalid_argument("extra pipeline parameters");
            pipeline_.emplace(std::move(stages), std::move(links), width);
            ranks_ = count;
            intervals_ = output(dir / "pipeline.csv");
            intervals_ << "round,micro,stage,first_grant,count,activation,start_ns,end_ns,bytes\n";
        } else if (name == "4090-8b-tp1") fit_.emplace(Profile::qwen3_8b_tp1);
        else if (name == "4090-8b-tp2") fit_.emplace(Profile::qwen3_8b_tp2);
        else if (name == "4090-06b-tp1") fit_.emplace(Profile::qwen3_06b_tp1);
        else if (name != "position") throw std::invalid_argument("unknown PD batch clock: " + name);
        if (fit_) {
            const auto& f = fit_->fit();
            ranks_ = f.tp;
            manifest << "estimated engine.step transferred to PD, chunked prefill allowed\n"
                     << f.model << '\t' << f.tp << '\t'
                     << f.train_sha256 << '\t' << f.step_sha256 << '\n';
        }
        manifest.close();
        rounds_ = output(dir / "rounds.csv");
        if (!select_output_) grants_ = output(dir / "grants.csv");
        rounds_ << "round,start_ns,stage,worker,np,p,pkv,nd,dkv,max_context,ns,scope\n";
        if (!select_output_) grants_ << "round,id,tokens,past,outputs\n";
        return callback();
    }
    void flush() {
        verification_rows.flush(); rounds_rows.flush(); grants_rows.flush();
        for (auto* file : {&rounds_, &grants_, &intervals_, &verification_, &messages_, &nodes_})
            if (file->is_open()) file->flush();
    }
    void close() {
        verification_rows.flush(); rounds_rows.flush(); grants_rows.flush();
        if (nodes_.is_open()) nodes_.close();
        if (messages_.is_open()) messages_.close();
        if (verification_.is_open()) verification_.close();
        if (intervals_.is_open()) intervals_.close();
        if (rounds_.is_open()) {
            rounds_.close();
            if (!select_output_) grants_.close();
        }
    }
};
} // namespace sf21
