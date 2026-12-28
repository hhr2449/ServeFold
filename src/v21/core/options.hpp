#pragma once
#include "routing.hpp"
#include "../fabric/pd_engine.hpp"
#include <charconv>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string_view>

namespace sf21 {
template<class T = int> T number(std::string_view s) {
    T value;
    const char* end = s.data() + s.size();
    const auto [p, ec] = std::from_chars(s.data(), end, value);
    if (ec != std::errc{} || p != end || value < 0 || s.front() == '-')
        throw std::invalid_argument("expected nonnegative integer: " + std::string(s));
    return value;
}

struct Options {
    RouteOptions route;
    std::vector<int> sibling_p;
    std::string sweep_plan, sweep_mode;
    int width_id=-1;
    std::string width_rule;
    std::filesystem::path out;
    bool trace = false, branch = false, reuse = false, native_fork = false;
    std::string flow, pd_jobs, steps, decode, clock, memory;
    Time draft_ns = -1;
    std::string step_execution;
    std::optional<std::pair<std::uint64_t, std::uint32_t>> tool_jitter;
    PdCachePolicy cache;
    PdPagePolicy page_policy = PdPagePolicy::Whole;
    bool recheck_writes = false, retry_stats = false;
    bool no_feedback_stats = false;
    bool chain_history = false, share_prefix = false, keep_steps = false, step_stats = false;
    Time cancel_move = -1;
    std::vector<std::pair<int, Time>> cancellations;
    bool fold_pd = false, merge_pd = false, audit_owners = false, single_proposal = false;
    bool audit_g05 = false;
    bool colocate = false, redirect = false, feedback = false;
    std::string paths, windows, wire_routes;
    bool share_links = false, select_output = false;
    struct Loan { int worker, floor, limit; };
    std::vector<Loan> loans;
};

inline Options options(int argc, char** argv, int pos, bool pd) {
    Options opt;
    auto next = [&]() -> std::string_view {
        if (pos == argc) throw std::invalid_argument("missing option argument");
        return argv[pos++];
    };
    auto selector = next();
    if (selector == "index") opt.route.mode = LeastMode::Index;
    else if (selector == "cursor") opt.route.mode = LeastMode::Cursor;
    else if (selector == "auto") opt.route.mode = LeastMode::Auto;
    else if (selector != "scan") throw std::invalid_argument("expected scan, index, cursor or auto");
    if (pos < argc && !std::string_view(argv[pos]).starts_with("--")) {
        opt.route.target_id = number(next());
        opt.route.target_p = number(next());
    }
    bool online = false;
    int attempt_options = 0;
    std::vector<int> replay_p;
    while (pos < argc) {
        auto key = next();
        if (key == "--online20" && !online) {
            online = true;
            opt.route.policy = next();
            opt.route.period = number<Time>(next());
            opt.route.delay = number<Time>(next());
        } else if (pd && key == "--sweep" && opt.sweep_mode.empty()) {
            opt.sweep_plan = next();
            opt.sweep_mode = next();
            if (opt.sweep_mode != "cold" && opt.sweep_mode != "warm" &&
                opt.sweep_mode != "copy" && opt.sweep_mode != "share" && opt.sweep_mode != "deep" &&
                opt.sweep_mode != "reuse")
                throw std::invalid_argument("--sweep PLAN cold|warm|copy|share|deep|reuse");
        } else if (key == "--out" && opt.out.empty()) {
            opt.out = next();
            if (opt.out.empty()) throw std::invalid_argument("empty output path");
        } else if (key == "--tool-jitter" && !opt.tool_jitter) {
            const auto seed = number<std::uint64_t>(next());
            opt.tool_jitter.emplace(seed, number<std::uint32_t>(next()));
        } else if (pd && key == "--clock" && opt.clock.empty()) {
            opt.clock = next();
            if (opt.clock.empty()) throw std::invalid_argument("empty batch clock");
        } else if (pd && key == "--select-output") {
            opt.select_output = true;
        } else if (pd && key == "--share-links") {
            opt.share_links = true;
        } else if (pd && key == "--borrow") {
            opt.loans.push_back({number(next()),number(next()),number(next())});
        } else if (pd && key == "--wire-routes" && opt.wire_routes.empty()) {
            opt.wire_routes = next();
            if (opt.wire_routes.empty()) throw std::invalid_argument("empty device route map");
        } else if (pd && key == "--memory") {
            opt.memory = next();
            if (opt.memory.empty()) throw std::invalid_argument("empty rank layout");
        } else if (pd && key == "--pd-pages") {
            auto mode = next();
            if (mode == "fifo") opt.page_policy = PdPagePolicy::FIFO;
            else if (mode == "long") opt.page_policy = PdPagePolicy::LongFirst;
            else throw std::invalid_argument("expected fifo or long");
        } else if (pd && key == "--cache") {
            auto mode = next();
            if (mode == "demand") opt.cache.mode = PdCacheMode::Demand;
            else if (mode == "prefetch") opt.cache.mode = PdCacheMode::Prefetch;
            else if (mode == "watch" || mode.starts_with("watch:")) {
                opt.cache.mode = PdCacheMode::Prefetch;
                opt.cache.watch_load = true;
                if (mode != "watch") opt.cache.probe_ns = number<Time>(mode.substr(6));
            } else throw std::invalid_argument("expected demand, prefetch, watch or watch:NS");
            opt.cache.budget_pages = number<Time>(next());
            opt.cache.report_delay_ns = number<Time>(next());
            opt.cache.ttl_ns = number<Time>(next());
            auto action = next();
            if (action != "copy" && action != "move") throw std::invalid_argument("expected copy or move");
            opt.cache.move_source = action == "move";
        } else if (pd && key == "--cache-idle") opt.cache.idle_only = true;
        else if (pd && key == "--cancel-move") opt.cancel_move = number<Time>(next());
        else if (pd && key == "--cancel") {
            const int id = number(next());
            opt.cancellations.emplace_back(id, number<Time>(next()));
        }
        else if (pd && key == "--pd-flow" && opt.pd_jobs.empty()) {
            opt.pd_jobs = next();
            opt.flow = next();
            if (opt.pd_jobs.empty() || opt.flow.empty()) throw std::invalid_argument("expected jobs and rules");
        }
        else if (pd && key == "--pd-steps" && opt.steps.empty()) {
            opt.steps = next();
            if (opt.steps.empty()) throw std::invalid_argument("empty step plan");
        }
        else if (pd && key == "--draft-token-ns" && opt.draft_ns < 0) opt.draft_ns = number<Time>(next());
        else if (pd && key == "--single-proposal") opt.single_proposal = true;
        else if (pd && key == "--colocate") opt.colocate = true;
        else if (pd && key == "--recheck-writes") opt.recheck_writes = true;
        else if (pd && key == "--retry-stats") opt.retry_stats = true;
        else if (pd && key == "--no-feedback-stats") opt.no_feedback_stats = true;
        else if (pd && key == "--feedback-pd") opt.feedback = true;
        else if (pd && key == "--redirect-on-drain") opt.redirect = true;
        else if (pd && key == "--fold-pd") opt.fold_pd = true;
        else if (pd && key == "--merge-pd") opt.fold_pd = opt.merge_pd = true;
        else if (pd && key == "--audit-owners") opt.audit_owners = true;
        else if (pd && key == "--audit-g05") opt.audit_g05 = true;
        else if (pd && key == "--windows") {
            opt.windows = next();
            if (opt.windows.empty()) throw std::invalid_argument("empty PD windows path");
        }
        else if (!pd && key == "--trace") opt.trace = true;
        else if (key == "--branch" && !opt.branch) opt.branch = true;
        else if (pd && key == "--share-prefix") opt.share_prefix = true;
        else if (pd && key == "--keep-steps") opt.keep_steps = true;
        else if (pd && key == "--step-stats") opt.step_stats = true;
        else if (pd && key == "--chain-history") opt.chain_history = true;
        else if (pd && key == "--first-dispatch-id") opt.route.first_dispatch_id = true;
        else if (pd && key == "--fork" && !opt.branch) opt.branch = opt.native_fork = true;
        else if (!pd && key == "--reuse") opt.reuse = true;
        else if (!pd && key == "--flow") opt.flow = next();
        else if (key == "--attempt" && opt.route.target_id >= 0) {
            ++attempt_options;
            opt.route.target_attempt = number(next());
        }
        else if (pd && key == "--fork-p") opt.sibling_p.push_back(number(next()));
        else if (pd && key == "--replay-p") replay_p.push_back(number(next()));
        else if (!pd && key == "--decode") {
            opt.decode = next();
            if (opt.decode != "step" && opt.decode != "fold")
                throw std::invalid_argument("expected step or fold");
        } else throw std::invalid_argument("unsupported option: " + std::string(key));
    }
    if (pd && opt.pd_jobs.empty() && opt.route.target_attempt)
        throw std::invalid_argument("PD retries require --pd-flow");
    if (opt.tool_jitter && opt.flow.empty())
        throw std::invalid_argument("tool jitter requires --flow or --pd-flow");
    if (!opt.loans.empty() && !opt.colocate)
        throw std::invalid_argument("--borrow WORKER P_FLOOR LIMIT requires --colocate");
    if ((opt.redirect || opt.colocate) && opt.pd_jobs.empty())
        throw std::invalid_argument("colocation and redirection require --pd-flow");
    if (opt.colocate && opt.steps.empty() && opt.fold_pd)
        throw std::invalid_argument("paired P and D require per-round scheduling");
    if (opt.redirect && opt.windows.empty())
        throw std::invalid_argument("--redirect-on-drain needs --windows");
    if (opt.feedback && (opt.steps.empty() || opt.fold_pd))
        throw std::invalid_argument("--feedback-pd needs --pd-steps without fold or merge");
    if (!opt.steps.empty()) {
        if (opt.pd_jobs.empty()) throw std::invalid_argument("--pd-steps needs --pd-flow");
        if (opt.clock.empty()) opt.clock = "position";
        if (opt.clock != "position" && !opt.clock.starts_with("tensor:") &&
            !opt.clock.starts_with("pipeline:") && !opt.clock.starts_with("expert:") &&
            !opt.clock.starts_with("fleet:"))
            throw std::invalid_argument("step verification needs position, synthetic parallel or fleet (wide D requires explicit table rows)");
        opt.step_execution = opt.feedback ? "feedback" : opt.merge_pd ? "merge" : opt.fold_pd ? "fold" : "step";
        opt.fold_pd = opt.merge_pd = false;
    } else if (opt.draft_ns >= 0) throw std::invalid_argument("--draft-token-ns needs --pd-steps");
    if (opt.fold_pd && !opt.clock.empty()) throw std::invalid_argument("PD folding needs the native clock");
    if (opt.merge_pd && opt.audit_owners)
        throw std::invalid_argument("asynchronous PD merging excludes per-step ownership audit");
    if (opt.audit_g05 && !opt.route.policy.starts_with("so21:"))
        throw std::invalid_argument("--audit-g05 requires a so21: router");
    if (opt.share_prefix && !opt.native_fork)
        throw std::invalid_argument("--share-prefix requires --fork");
    if ((opt.keep_steps || opt.step_stats || opt.chain_history) && opt.steps.empty())
        throw std::invalid_argument("step retention flags require --pd-steps");
    if (opt.reuse && (!opt.branch || !opt.flow.empty()))
        throw std::invalid_argument("reuse requires --branch without --flow");
    if (opt.cancel_move >= 0 && opt.cache.mode == PdCacheMode::Local)
        throw std::invalid_argument("migration cancellation needs --cache");
    if (opt.cancel_move >= 0 && opt.branch)
        throw std::invalid_argument("migration serials may change after a branch, use --cancel-move on one arm");
    if (opt.page_policy != PdPagePolicy::Whole && !opt.share_links)
        throw std::invalid_argument("--pd-pages requires --share-links");
    if (opt.cache.idle_only && opt.cache.mode == PdCacheMode::Local)
        throw std::invalid_argument("--cache-idle needs --cache");
    if (pd && opt.branch && attempt_options > 1)
        throw std::invalid_argument("one attempt per PD branch pair");
    if (opt.branch && (opt.route.target_id < 0 || opt.trace))
        throw std::invalid_argument("branch needs ID P without --trace");
    if (!replay_p.empty()) {
        if (!opt.branch || opt.native_fork || !opt.sibling_p.empty())
            throw std::invalid_argument("--replay-p requires --branch without --fork-p");
        opt.sibling_p.swap(replay_p);
    } else if (!opt.sibling_p.empty() && !opt.native_fork)
        throw std::invalid_argument("--fork-p requires --fork");
    if (!opt.sibling_p.empty()) {
        if (opt.pd_jobs.empty())
            throw std::invalid_argument("sibling overrides require --pd-flow");
        auto workers = opt.sibling_p;
        workers.push_back(opt.route.target_p);
        std::sort(workers.begin(),workers.end());
        if (std::adjacent_find(workers.begin(),workers.end()) != workers.end())
            throw std::invalid_argument("duplicate same-cut worker");
    }
    if (opt.route.policy.starts_with("so21:") && opt.pd_jobs.empty())
        throw std::invalid_argument("so21: requires --pd-flow");
    if (opt.route.first_dispatch_id && !opt.route.policy.starts_with("so21:"))
        throw std::invalid_argument("--first-dispatch-id requires so21: routing");
    if (!pd && opt.branch && opt.route.policy != "builtin")
        throw std::invalid_argument("synthetic branch requires builtin routing");
    if (pd && opt.branch && opt.fold_pd)
        throw std::invalid_argument("native branch prefix audit requires per-step scheduling");
    if (opt.out.empty() && (pd || opt.branch || !opt.flow.empty() || !opt.decode.empty()))
        throw std::invalid_argument("this mode needs --out NEW_DIRECTORY");
    if (!opt.sweep_mode.empty() && (opt.branch || opt.route.target_id >= 0 || opt.pd_jobs.empty() ||
        opt.route.policy != "builtin" || opt.steps.empty() || opt.cancel_move >= 0 ||
        opt.select_output || opt.step_stats || opt.merge_pd || opt.fold_pd))
        throw std::invalid_argument("sweep needs a full-output builtin step workflow without other overrides");
    return opt;
}

inline void new_directory(const std::filesystem::path& path) {
    if (!std::filesystem::create_directory(path))
        throw std::invalid_argument("output directory already exists: " + path.string());
}

inline std::ofstream output(const std::filesystem::path& path, bool append = false) {
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(path, append ? std::ios::app : std::ios::trunc);
    return out;
}
} // namespace sf21
