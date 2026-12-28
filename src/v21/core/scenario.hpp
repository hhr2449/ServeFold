#pragma once
#include <tuple>
#include "options.hpp"
#include "prefill.hpp"
#include "../flow/rollout.hpp"
#include "../flow/generation.hpp"
#include "../flow/candidate_race.hpp"

namespace sf21 {
template<class... T> void fields(std::istream& in, T&... values) {
    if (!(in >> ... >> values) || !(in >> std::ws).eof())
        throw std::invalid_argument("malformed scenario row");
}

inline const char* outcome_name(Outcome result) {
    switch (result) {
    case Outcome::Success: return "success";
    case Outcome::ModelTimeout: return "model_timeout";
    case Outcome::ToolTimeout: return "tool_timeout";
    case Outcome::ModelFailure: return "model_failure";
    case Outcome::Skipped: return "skipped";
    case Outcome::Cancelled: return "cancelled";
    case Outcome::Pending: return "pending";
    }
    throw std::logic_error("unknown flow outcome");
}

struct Objective {
    int root, terminal;
    Time model_ns, end_ns;
};

struct Controls {
    PoolPlan pool;
    std::map<std::pair<int, int>, std::vector<int>> eligible;
    std::map<std::pair<int, int>, std::vector<int>> decoders;
    std::vector<std::pair<Time,CandidateRace>> races;
    std::map<int,std::size_t> contest;
    std::optional<Rollouts> waves;
    Time cutoff = 0;
    int policy = 0, slots = 0;
    std::uint64_t seed = 0;
    std::vector<GenerationPolicy> generation;
    std::vector<Objective> objectives;
};

struct Scenario {
    Time pf, dec, setup, per_page;
    Workload work;
    Controls controls;
};

inline Scenario read_scenario(const std::string& path, const std::string& plan, bool native_pd = false) {
    std::ifstream input(path);
    std::string line;
    if (!std::getline(input, line)) throw std::invalid_argument("missing cost header");
    Time pf, dec, setup, per_page;
    std::istringstream header(line);
    fields(header, pf, dec, setup, per_page);
    std::vector<Request> jobs;
    while (std::getline(input, line)) {
        std::istringstream row(line);
        Request r{};
        fields(row, r.id, r.parent, r.delay_ns, r.prompt, r.output);
        jobs.push_back(r);
    }
    if (input.bad() || jobs.empty()) throw std::invalid_argument("unreadable or empty workload");

    int servers = 0;
    Controls controls;
    std::vector<RolloutMember> members;
    RolloutMode mode{};
    bool mixed = false;
    int stable_seeds = -1;
    std::vector<Dependency> edges;
    std::vector<std::tuple<int,int,Time>> lags;
    std::vector<FollowUp> turns;
    std::vector<FlowRule> rules;
    if (!plan.empty()) {
        rules.resize(jobs.size());
        std::ifstream file(plan);
        if (!std::getline(file, line)) throw std::invalid_argument("missing tool server count");
        std::istringstream count(line);
        fields(count, servers);
        while (std::getline(file, line)) {
            std::istringstream row(line);
            std::string kind;
            if (!(row >> kind)) throw std::invalid_argument("expected flow directive");
            if (native_pd && kind == "stable-input") {
                if (stable_seeds >= 0) throw std::invalid_argument("duplicate stable-input");
                fields(row, stable_seeds);
                if (stable_seeds < 0 || std::size_t(stable_seeds) > jobs.size())
                    throw std::invalid_argument("stable-input requires the seed count");
                continue;
            }
            if (native_pd && kind != "task" && kind != "tool" && kind != "retry" &&
                kind != "edge" && kind != "when" && kind != "slo" && kind != "waves" && kind != "sample" &&
                kind != "allow" && kind != "allow-d" && kind != "follow" && kind != "best" && kind != "score" &&
                kind != "race" && kind != "lag")
                throw std::invalid_argument("unsupported native PD flow directive: " + kind);
            if (native_pd && kind == "race") {
                Time latency;
                if (!(row >> latency) || latency < 1) throw std::invalid_argument("invalid race latency");
                std::vector<int> ids;
                std::string token;
                while (row >> token) {
                    const int id = number(token);
                    if (id >= int(jobs.size()) || !controls.contest.emplace(id,controls.races.size()).second)
                        throw std::invalid_argument("invalid or repeated candidate");
                    ids.push_back(id);
                }
                if (ids.size() < 2) throw std::invalid_argument("race requires two or more candidates");
                controls.races.emplace_back(latency, CandidateRace(std::move(ids)));
                continue;
            }
            if (kind == "allow" || (native_pd && kind == "allow-d")) {
                int tenant, model, p;
                fields(row, tenant, model, p);
                if (tenant < 0 || model < 0 || p < 0) throw std::invalid_argument("invalid worker eligibility");
                auto& pool = kind == "allow" ? controls.eligible : controls.decoders;
                pool[{tenant, model}].push_back(p);
                continue;
            }
            auto& pool = controls.pool;
            if (kind == "pool") {
                fields(row, pool.width, pool.budget, pool.chunk);
                if (pool.width < 1 || pool.budget < 1 || pool.chunk < 1)
                    throw std::invalid_argument("expected positive P width, budget and chunk");
                continue;
            }
            if (kind == "cold" || kind == "budget" || kind == "drain") {
                PoolPlan::Change change{};
                if (kind == "budget") {
                    change.kind = PoolPlan::Kind::Budget;
                    fields(row, change.at, change.worker, change.value);
                } else {
                    change.kind = kind == "cold" ? PoolPlan::Kind::Warm : PoolPlan::Kind::Drain;
                    fields(row, change.at, change.worker);
                }
                pool.changes.push_back(change);
                continue;
            }
            if (kind == "waves") {
                std::string name;
                fields(row, name, controls.cutoff, controls.policy);
                mixed = name.starts_with("mixed-");
                if (mixed) name.erase(0,6);
                if (!members.empty() || controls.cutoff < 0 || controls.policy < 0 ||
                    (name != "barrier" && name != "async"))
                    throw std::invalid_argument("invalid waves directive");
                mode = name == "barrier" ? RolloutMode::Barrier : RolloutMode::Async;
                members.resize(jobs.size(), {-1, 0});
                continue;
            }
            if (kind == "generation") {
                std::string seed;
                fields(row, controls.slots, seed);
                if (controls.slots < 1 || !controls.generation.empty())
                    throw std::invalid_argument("invalid generation arena");
                controls.seed = number<std::uint64_t>(seed);
                controls.generation.resize(jobs.size());
                continue;
            }
            int id;
            if (!(row >> id)) throw std::invalid_argument("expected flow ID");
            if (kind == "follow") {
                FollowUp t{};
                t.parent = id;
                fields(row, t.delay_ns, t.new_tokens, t.output_limit, t.model, t.if_shorter_than);
                turns.push_back(t);
                continue;
            }
            auto& rule = rules.at(id);
            if (kind == "priority") {
                if (pool.priority.empty()) pool.priority.resize(jobs.size());
                fields(row, pool.priority[id]);
            } else if (kind == "best") {
                if (!(row >> std::ws).eof()) throw std::invalid_argument("extra best arguments");
                rule.best_of = true;
            } else if (kind == "score") {
                fields(row, rule.score);
            } else if (kind == "sample") {
                auto& m = members.at(id);
                fields(row, m.group, m.policy);
            } else if (kind == "generate") {
                auto& p = controls.generation.at(id);
                fields(row, p.width, p.fixed_accept, p.draft_token_ns, p.stop_ppm, p.cancel_after_ns);
            } else if (kind == "slo") {
                Objective o{id, 0, 0, 0};
                fields(row, o.terminal, o.model_ns, o.end_ns);
                if (jobs[id].parent != -1 || o.model_ns < 0 || o.end_ns < 0)
                    throw std::invalid_argument("SLO requires a root and nonnegative limits");
                controls.objectives.push_back(o);
            } else if (native_pd && kind == "lag") {
                int child;
                Time delay;
                fields(row,child,delay);
                lags.emplace_back(id,child,delay);
            } else if (kind == "edge") {
                int child;
                fields(row, child);
                edges.push_back({id, child});
            } else if (kind == "tool") {
                ToolStep step{};
                fields(row, step.server, step.duration_ns, step.timeout_ns, step.backoff_ns);
                rule.tool.push_back(step);
            } else if (kind == "retry") {
                fields(row, rule.model_timeout_ns, rule.retries, rule.backoff_ns);
            } else if (kind == "task") {
                fields(row, rule.task, rule.tenant, rule.model);
            } else if (kind == "when") {
                std::string name;
                fields(row, name);
                if (name == "model_timeout") rule.when = Outcome::ModelTimeout;
                else if (name == "tool_timeout") rule.when = Outcome::ToolTimeout;
                else if (name == "model_failure") rule.when = Outcome::ModelFailure;
                else if (name == "cancelled") rule.when = Outcome::Cancelled;
                else if (name == "success") rule.when = Outcome::Success;
                else throw std::invalid_argument("unknown dependency outcome: " + name);
            } else throw std::invalid_argument("unknown flow directive: " + kind);
        }
        if (file.bad()) throw std::runtime_error("flow plan read failed");
    }
    if (!members.empty()) {
        controls.waves.emplace(mode, std::move(members),mixed);
    }
    auto graph = controls.waves ? controls.waves->graph(std::move(jobs),std::move(edges))
                                : Flow(std::move(jobs), std::move(edges));
    Workload work(std::move(graph), std::move(rules), servers, std::move(turns));
    for (auto [parent,child,delay]:lags) work.edge_lag(parent,child,delay);
    if (stable_seeds >= 0) work.stable_input(stable_seeds);
    for (auto o : controls.objectives)
        if (o.terminal != o.root && work.graph().at(o.terminal).parent != o.root)
            throw std::invalid_argument("SLO terminal must be the root itself or its direct child");
    if (controls.pool.width) controls.pool.priority.resize(work.graph().size());
    else if (!controls.pool.priority.empty() || !controls.pool.changes.empty())
        throw std::invalid_argument("priority and worker controls require pool");
    if (controls.slots) controls.generation.resize(work.graph().size());
    return {pf, dec, setup, per_page, std::move(work), std::move(controls)};
}

inline Scenario load_scenario(const std::string& jobs, const Options& opt) {
    auto scenario = read_scenario(jobs, opt.flow, !opt.pd_jobs.empty());
    if (opt.tool_jitter) scenario.work.tool_jitter(opt.tool_jitter->first, opt.tool_jitter->second);
    return scenario;
}

template<class Sample>
void save_samples(const std::filesystem::path& dir, const Controls& controls, const std::vector<Sample>& samples) {
    auto out = output(dir / "samples.csv");
    out << "id,group,policy,cutoff_ns,at_cutoff,wait_ns,released_ns,effective,"
           "attempts,generated,prefill_ns,decode_ns,tool_ns\n";
    for (std::size_t id = 0; id < samples.size(); ++id) {
        const auto& s = samples[id];
        const auto m = controls.waves->members()[id];
        if (m.group < 0) continue;
        out << id << ',' << m.group << ',' << m.policy << ',' << controls.cutoff << ','
            << outcome_name(s.at_cutoff) << ',' << s.wait_ns << ',' << s.released_ns << ','
            << s.effective << ',' << s.attempts << ',' << s.generated << ',';
        if constexpr (requires { s.prefill_ns; s.decode_ns; }) out << s.prefill_ns << ',' << s.decode_ns;
        else out << ','; // Native batch durations belong to rounds, not to each member.
        out << ',' << s.tool_ns << '\n';
    }
    out.close();
}

inline void save_flow(const std::filesystem::path& dir, const Workload& work, const Controls& controls) {
    if (!work.edge_lags().empty()) {
        auto edges=output(dir/"lags.csv");
        edges << "parent,child,lag_ns,parent_end_ns,bound_ns,child_arrival_ns\n";
        for (const auto& [key,delay]:work.edge_lags()) {
            const auto [p,c]=key;
            const auto end=work.results().at(p).end_ns;
            edges << p << ',' << c << ',' << delay << ',' << end << ',' << flow_after(end,delay)
                  << ',' << work.results().at(c).arrival_ns << '\n';
        }
        edges.close();
    }
    auto models = output(dir / "models.csv");
    models << "dispatch_id,id,attempt,task,tenant,model,arrival_ns,finish_ns,generated,result\n";
    for (const auto& m : work.models()) {
        const auto& a = m.input;
        models << a.dispatch_id << ',' << a.id << ',' << a.attempt << ',' << a.task << ','
               << a.tenant << ',' << a.model << ',' << a.arrival_ns << ',' << m.finish_ns
               << ',' << m.generated << ',' << outcome_name(m.result) << '\n';
    }
    models.close();
    auto tools = output(dir / "tools.csv");
    tools << "id,attempt,tool_attempt,server,submit_ns,start_ns,end_ns,wait_ns,service_ns,timeout,requested_ns\n";
    for (const auto& t : work.calls())
        tools << t.id << ',' << t.attempt << ',' << t.tool_attempt << ',' << t.server
              << ',' << t.submit_ns << ',' << t.start_ns << ',' << t.end_ns << ','
              << t.wait_ns() << ',' << t.service_ns() << ',' << t.timeout << ',' << t.requested_ns << '\n';
    tools.close();
    auto nodes = output(dir / "nodes.csv");
    nodes << "id,parent,last_parent,arrival_ns,end_ns,result,winner,created_ns,history_tokens,prompt\n";
    for (int id = 0; id < work.graph().size(); ++id) {
        const auto& r = work.results()[id];
        nodes << id << ',' << work.graph().at(id).parent << ',' << r.last_parent << ','
              << r.arrival_ns << ',' << r.end_ns << ',' << outcome_name(r.result) << ','
              << r.winner << ',' << r.created_ns << ',' << r.history_tokens << ','
              << work.graph().at(id).prompt << '\n';
    }
    nodes.close();
    if (!controls.objectives.empty()) {
        std::vector<Time> success(work.graph().size(), -1);
        std::vector<int> tenant(work.graph().size());
        for (const auto& m : work.models()) {
            tenant[m.input.id] = m.input.tenant;
            if (m.result == Outcome::Success) success[m.input.id] = m.finish_ns;
        }
        std::map<int, std::pair<std::size_t, std::size_t>> counts;
        auto slo = output(dir / "slo.csv");
        slo << "root,terminal,start_ns,model_finish_ns,end_ns,model_limit_ns,end_limit_ns,model_ok,end_ok,joint_ok,tenant\n";
        for (auto o : controls.objectives) {
            const auto& root = work.results()[o.root];
            const auto& leaf = work.results()[o.terminal];
            const auto at = root.arrival_ns, model = success[o.root];
            const bool early = model >= 0 && model - at <= o.model_ns;
            const bool done = root.result == Outcome::Success && leaf.result == Outcome::Success
                           && leaf.end_ns - at <= o.end_ns;
            slo << o.root << ',' << o.terminal << ',' << at << ',' << model << ',' << leaf.end_ns
                << ',' << o.model_ns << ',' << o.end_ns << ',' << early << ',' << done
                << ',' << (early && done) << ',' << tenant[o.root] << '\n';
            auto& [total, failed] = counts[tenant[o.root]];
            ++total;
            if (!(early && done)) ++failed;
        }
        slo.close();
        auto tenants = output(dir / "tenants.csv");
        tenants << "tenant,objectives,failed,failure_rate\n";
        for (auto [id, c] : counts)
            tenants << id << ',' << c.first << ',' << c.second << ',' << double(c.second) / c.first << '\n';
        tenants.close();
    }
}
} // namespace sf21
