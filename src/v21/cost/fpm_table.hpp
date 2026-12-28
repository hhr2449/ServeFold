#pragma once

#include "batch.hpp"
#include <cstdint>
#include <fstream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace sf21 {

// Exact lookup of a frozen SF18_FPM1 export, one nonempty rank round at a time.
class FpmTable {
public:
    using Shape = Batch::Shape;
    static constexpr int context_limit = 40960;
    static constexpr std::string_view h200_tp2 =
        "SF18_FPM1\t0.15.0\tQwen/Qwen3-32B-FP8\th200_sxm\tvllm\t0.34.0\t2\t"
        "d52be03b2c3b986921674122d5402eed6a2b8af2\t"
        "9daa1ac9e5ae0d3e485123c85008c3feed28da7a214c98cdfefa696503dce520";

    // Marginal bounds only. Even a pure in-range export may be interpolated.
    struct Estimate {
        std::int64_t ns;
        bool mixed, above_prefill_count, outside_marginals;
    };

private:
    std::map<Shape, std::int64_t> prices_;
    std::string manifest_;

public:
    FpmTable(const std::string& path, std::string_view expected_manifest) {
        std::ifstream in(path);
        std::string line;
        if (!std::getline(in, line)) throw std::runtime_error("missing fee table header: " + path);
        if (line.ends_with('\r')) line.pop_back();
        if (!line.starts_with("SF18_FPM1\t") || line != expected_manifest)
            throw std::invalid_argument("unexpected SF18_FPM1 manifest");
        manifest_ = line;

        while (std::getline(in, line)) {
            std::istringstream row(line);
            Shape k;
            std::int64_t ns;
            if (!(row >> k[0] >> k[1] >> k[2] >> k[3] >> k[4] >> ns) ||
                !(row >> std::ws).eof() || ns <= 0)
                throw std::invalid_argument("invalid SF18_FPM1 row");
            const auto [np, p, pkv, nd, dkv] = k;
            if (np < 0 || nd < 0 || p < np || pkv < 0 || dkv < 0 ||
                (np == 0 && nd == 0) || (np == 0 && (p || pkv)) || (nd == 0 && dkv))
                throw std::invalid_argument("invalid SF18_FPM1 shape");
            if (prices_.emplace(k, ns).first->second != ns)
                throw std::invalid_argument("conflicting SF18_FPM1 prices");
        }
        if (in.bad()) throw std::runtime_error("error reading fee table: " + path);
        if (prices_.empty()) throw std::invalid_argument("empty SF18_FPM1 table");
    }

    std::int64_t round(const Shape& shape) const {
        auto it = prices_.find(shape);
        if (it == prices_.end()) {
            std::string message = "uncovered SF18_FPM1 shape";
            for (auto value : shape) message += " " + std::to_string(value);
            throw std::out_of_range(message);
        }
        return it->second;
    }

    const std::string& manifest() const { return manifest_; }

    Estimate estimate(const Batch& batch) const {
        if (manifest_ != h200_tp2)
            throw std::invalid_argument("unsupported batch estimator manifest");
        if (batch.max_context() > context_limit)
            throw std::out_of_range("Qwen3-32B-FP8 context exceeds 40960");
        const auto [np, p, pkv, nd, dkv] = batch.shape();
        return {round(batch.shape()), np > 0 && nd > 0, np > 4,
                np > 4 || p > 8192 || nd > 256 || (nd && (dkv < 2 || dkv > 872927))};
    }

    std::int64_t round(const Batch& batch) const { return estimate(batch).ns; }
};

} // namespace sf21
