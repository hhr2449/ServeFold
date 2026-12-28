#pragma once

#include "batch.hpp"
#include <fstream>
#include <string>
#include <utility>

namespace sf21 {

// Frozen medians from core/device/*seal01/fit.json. RTX 4090, host A,
// synchronous eager vLLM 0.31.0, BF16, PP1, P16, APC. Includes TP communication.
class Step4090 {
public:
    static constexpr int context_limit = 2048;
    enum class Profile { qwen3_8b_tp1, qwen3_8b_tp2, qwen3_06b_tp1 };
    enum class Support { pure_bucket, mixed, interpolated, clamped };
    struct Estimate {
        std::int64_t ns;
        Support support;
        bool base_interpolated, base_clamped, decode_interpolated;
    };
    using Knots = std::array<int, 11>;
    struct Fit {
        std::string model;
        int tp;
        std::string train_sha256, step_sha256;
        Knots prefill_ns, decode_ns;
    };

private:
    static constexpr Knots prefill{32, 64, 96, 112, 128, 192, 224, 256, 320, 336, 384};
    static constexpr Knots decode{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12};
    Fit fit_;

    explicit Step4090(Fit fit) : fit_(std::move(fit)) {}

    static Fit select(Profile profile) {
        switch (profile) {
        // seal01/fit.json, 2026-12-26T03:05:16.332135+00:00
        case Profile::qwen3_8b_tp1:
            return {"Qwen3-8B", 1,
                    "15e435b940b2002c91ba1ff1812f192342041e61b1471cab702db649e082bb0d",
                    "80bdad6c2d572e32de0c889748bfa65b36b0a7089c89d49913b0c9e062f39850",
                    {22064629, 22008234, 23027516, 23697648, 24086548, 26596603, 27841376, 27957927, 40611288, 40714672, 41473528},
                    {22647906, 23299522, 23354417, 23308342, 23360177, 23317607, 23496608, 23345512, 23637128, 23557078, 23592918}};
        // tpseal01/fit.json, 2026-12-26T03:18:30.917782+00:00
        case Profile::qwen3_8b_tp2:
            return {"Qwen3-8B", 2,
                    "81599ca1daa1bb15a9882e755cbcd3f108fb627b9b5eabceb388f7e4b06adaac",
                    "2ac438c47666cf2656530db29612e3a29a13b0669b2496a0a377fcac767e3a51",
                    {26589234, 26159338, 26015892, 25481981, 25765151, 26786854, 28738458, 30562332, 36912230, 39565460, 41467424},
                    {26619804, 27524086, 27586806, 27401815, 27498926, 27447915, 27470396, 27550531, 27623706, 27632926, 27484846}};
        // u16/smallseal01/fit.json, 2026-12-26T03:59:18.494505+00:00
        case Profile::qwen3_06b_tp1:
            return {"Qwen3-0.6B", 1,
                    "8765091dd4c3870a420cc87e038a22344373ea3075c4a1b9ab42afd1a149eacb",
                    "614e929915bb15577089fe5b992dafb2bc561a63b1027ff25db0a950fdd7b71b",
                    {17857076, 17786436, 17925202, 19006159, 17753316, 16999694, 17101734, 16759114, 17127920, 16874474, 16895704},
                    {17428180, 18114362, 18130567, 18261086, 18366432, 18237807, 18441047, 18213362, 18400797, 18361767, 18253397}};
        }
        throw std::invalid_argument("unknown 4090 calibration");
    }

    // Python round() on the positive weighted average, including ties to even.
    static int interpolate(const Knots& x, const Knots& y, int n) {
        auto i = std::lower_bound(x.begin(), x.end(), n) - x.begin();
        if (!i) return y.front();
        if (i == static_cast<int>(x.size())) return y.back();
        int d = x[i] - x[i - 1];
        auto v = std::int64_t(x[i] - n) * y[i - 1] + std::int64_t(n - x[i - 1]) * y[i];
        int q = static_cast<int>(v / d), r = static_cast<int>(v % d);
        return q + (2 * r > d || (2 * r == d && q % 2));
    }

    int base(int n) const {
        int price = interpolate(prefill, fit_.prefill_ns, n);
        return n <= 12 ? std::min(price, interpolate(decode, fit_.decode_ns, n)) : price;
    }

public:
    explicit Step4090(Profile profile) : fit_(select(profile)) {}
    const Fit& fit() const { return fit_; }

    // Portable representation of the existing vLLM calibration grid.
    // Read the measured knots only. No held-out timing enters this import.
    static Step4090 load(const std::string& file) {
        std::ifstream in(file);
        std::string tag;
        Fit f;
        if (!(in >> tag >> f.model >> f.tp >> f.train_sha256 >> f.step_sha256) ||
            tag != "SF21_4090_B12_Q384_V1" || f.tp < 1 ||
            f.train_sha256.size() != 64 || f.step_sha256.size() != 64)
            throw std::invalid_argument("invalid 4090 fit header: " + file);
        auto read = [&](char kind, const Knots& grid, Knots& prices) {
            for (std::size_t i = 0; i < grid.size(); ++i) {
                char axis;
                int n;
                if (!(in >> axis >> n >> prices[i]) || axis != kind || n != grid[i] || prices[i] < 1)
                    throw std::invalid_argument("invalid 4090 fit knot: " + file);
            }
        };
        read('P', prefill, f.prefill_ns);
        read('D', decode, f.decode_ns);
        if (!(in >> std::ws).eof()) throw std::invalid_argument("extra 4090 fit data: " + file);
        return Step4090(std::move(f));
    }

    Estimate estimate(const Batch& batch) const {
        const auto [np, p, pkv, nd, dkv] = batch.shape();
        if (np + nd > 12 || p > 384 - nd || batch.max_context() > context_limit)
            throw std::out_of_range("4090 calibration requires B12 Q384 context <= 2048");
        int n = static_cast<int>(p + nd), b = static_cast<int>(nd);
        std::int64_t ns = base(n);
        if (b) ns += interpolate(decode, fit_.decode_ns, b) - base(b);
        bool clamp = n < prefill.front();
        bool interp = !clamp && !std::binary_search(prefill.begin(), prefill.end(), n);
        bool di = b && !std::binary_search(decode.begin(), decode.end(), b);
        // In pure decode, base(b) cancels exactly, even below the first P knot.
        auto support = p && b ? Support::mixed :
                       p && clamp ? Support::clamped :
                       interp || di ? Support::interpolated : Support::pure_bucket;
        return {ns, support, p && interp, p && clamp, di};
    }

    std::int64_t round(const Batch& batch) const { return estimate(batch).ns; }
};

} // namespace sf21
