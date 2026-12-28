#pragma once

#include "fpm_table.hpp"
#include "step4090.hpp"
#include "step_table.hpp"
#include <filesystem>
#include <memory>
#include <variant>
#include <vector>

namespace sf21 {

// All configured models are resident. Model sub-batches run serially in
// first-grant order. The native worker retires the whole round at one barrier.
struct FleetGroup {
    int model;
    Batch::Shape shape;
    int max_context;
    std::int64_t start_ns, end_ns;
    const char* support;
    bool mixed, base_interpolated, base_clamped, decode_interpolated;
};

struct FleetRound {
    std::int64_t ns = 0;
    std::vector<FleetGroup> groups;
};

class Fleet {
    using Key = std::pair<char, int>;
    using Price = std::variant<Step4090, FpmTable, StepTable>;
    using PricePtr = std::shared_ptr<const Price>;
    struct Worker {
        int ranks = 0;
        std::string device;
        std::map<int, PricePtr> models;
    };
    std::map<Key, Worker> workers_;
    std::vector<int> models_;

    static PricePtr load(const std::filesystem::path& dir, const std::string& name) {
        using Profile = Step4090::Profile;
        if (name == "4090-8b-tp1") return std::make_shared<Price>(Step4090(Profile::qwen3_8b_tp1));
        if (name == "4090-8b-tp2") return std::make_shared<Price>(Step4090(Profile::qwen3_8b_tp2));
        if (name == "4090-06b-tp1") return std::make_shared<Price>(Step4090(Profile::qwen3_06b_tp1));
        if (name.starts_with("table:"))
            return std::make_shared<Price>(std::in_place_type<StepTable>,
                                           (dir / name.substr(6)).string());
        if (name.starts_with("fit:"))
            return std::make_shared<Price>(Step4090::load((dir / name.substr(4)).string()));
        if (name.starts_with("fpm:"))
            return std::make_shared<Price>(std::in_place_type<FpmTable>,
                                           (dir / name.substr(4)).string(), FpmTable::h200_tp2);
        throw std::invalid_argument("unknown fleet price: " + name);
    }

    static FleetGroup price(int model, const Price& p, char side, std::span<const Grant> grants,
                            std::int64_t start) {
        const Batch batch(grants);
        auto shape = batch.shape();
        if (auto table = std::get_if<StepTable>(&p)) {
            if (side == 'D') {
                shape = {};
                for (auto g : grants) {
                    ++shape[3];
                    shape[4] = cost_detail::add(shape[4],g.past);
                }
            }
            return {model, shape, batch.max_context(), start,
                    cost_detail::add(start,table->lookup(side,grants)),
                    table->support(), false, false, false, false};
        }
        if (side == 'D')
            for (auto g : grants)
                if (g.tokens != 1)
                    throw std::invalid_argument("no measured multi-position verification cost");
        if (auto fit = std::get_if<Step4090>(&p)) {
            const auto x = fit->estimate(batch);
            using S = Step4090::Support;
            const auto scope = x.support == S::pure_bucket ? "pure_bucket" :
                               x.support == S::interpolated ? "interpolated" :
                               x.support == S::clamped ? "clamped" : "mixed";
            return {model, shape, batch.max_context(), start, cost_detail::add(start, x.ns),
                    scope, x.support == S::mixed, x.base_interpolated, x.base_clamped,
                    x.decode_interpolated};
        }
        const auto x = std::get<FpmTable>(p).estimate(batch);
        return {model, shape, batch.max_context(), start, cost_detail::add(start, x.ns),
                x.outside_marginals ? "outside_marginals" : "table", x.mixed, false, false, false};
    }

public:
    explicit Fleet(const std::filesystem::path& file) {
        std::ifstream in(file);
        if (!in) throw std::runtime_error("cannot open fleet file");
        std::map<std::string, PricePtr> cache;
        std::map<int, std::string> names;
        while (!(in >> std::ws).eof()) {
            char stage;
            int worker, model;
            std::string name;
            if (!(in >> stage >> worker >> model >> name) || (stage != 'P' && stage != 'D')
                || worker < 0 || model < 0)
                throw std::invalid_argument("invalid fleet row");
            auto& p = cache[name];
            if (!p) p = load(file.parent_path(), name);
            auto fit = std::get_if<Step4090>(p.get());
            auto table = std::get_if<StepTable>(p.get());
            const int ranks = table ? table->ranks() : fit ? fit->fit().tp : 2;
            const std::string device = table ? table->device() : fit ? "RTX4090" : "h200_sxm";
            const std::string identity = table ? table->identity() :
                                         fit ? fit->fit().model + "/BF16" : "Qwen3-32B-FP8/FP8";
            if (names.emplace(model, identity).first->second != identity)
                throw std::invalid_argument("logical model changes identity across workers");
            auto& w = workers_[{stage, worker}];
            if (w.ranks && (w.ranks != ranks || w.device != device))
                throw std::invalid_argument("inconsistent hardware within one worker");
            w.ranks = ranks;
            w.device = device;
            if (!w.models.emplace(model, p).second)
                throw std::invalid_argument("duplicate worker model");
        }
        if (workers_.empty()) throw std::invalid_argument("empty fleet");
    }

    int ranks(char stage, int worker) const { return workers_.at({stage, worker}).ranks; }

    // Paired P and D share physical devices, even when a P-only request
    // leaves all D prices unused. Each phase may expose a different model set.
    void require_pair(int worker) const {
        const auto& p = workers_.at({'P', worker});
        const auto& d = workers_.at({'D', worker});
        if (p.ranks != d.ranks || p.device != d.device)
            throw std::invalid_argument("paired workers require identical device type and rank count");
    }

    // Bind at physical submit, including every retry. Static traces use model 0.
    void bind(int model) { models_.push_back(model); }

    FleetRound schedule(char stage, int worker, std::int64_t start_ns,
                        std::span<const Grant> grants) const {
        if (start_ns < 0 || grants.empty()) throw std::invalid_argument("invalid fleet round");
        const auto& w = workers_.at({stage, worker});
        std::vector<std::pair<int, std::vector<Grant>>> groups;
        for (auto g : grants) {
            int id = models_.empty() ? 0 : models_.at(g.id);
            auto it = std::find_if(groups.begin(), groups.end(),
                                   [id](const auto& a) { return a.first == id; });
            if (it == groups.end()) groups.push_back({id, {g}});
            else it->second.push_back(g);
        }
        FleetRound run;
        auto t = start_ns;
        for (const auto& [id, tokens] : groups) {
            auto it = w.models.find(id);
            if (it == w.models.end()) throw std::invalid_argument("model not resident on selected worker");
            auto x = price(id, *it->second, stage, tokens, t);
            t = x.end_ns;
            run.groups.push_back(x);
        }
        run.ns = t - start_ns;
        return run;
    }

    void describe(std::ostream& out) const {
        for (const auto& [key, w] : workers_)
            for (const auto& [id, p] : w.models) {
                out << key.first << key.second << '\t' << id << '\t';
                if (auto fit = std::get_if<Step4090>(p.get())) {
                    const auto& f = fit->fit();
                    out << "RTX4090\t" << f.model << '\t' << f.tp << '\t'
                        << f.train_sha256 << '\t' << f.step_sha256;
                } else if (auto table = std::get_if<StepTable>(p.get()))
                    out << table->manifest();
                else out << std::get<FpmTable>(*p).manifest();
                out << '\n';
            }
    }
};

} // namespace sf21
