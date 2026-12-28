#pragma once

#include "plugin_state.hpp"
#include "router21.h"
#include <algorithm>
#include <cstdint>
#include <stdexcept>
#include <tuple>
#include <vector>

namespace sf21 {

// Host-side witness for the G05 v1 protocol. Local to one pd_arm, never
// retained by Routing, and never a source of worker feedback for the plugin.
class RouteReceipt {
    using Image = std::vector<std::uint8_t>;
    using U = std::uint64_t;
    Image expected_, scratch_;
    U offered_ = 0, zero_ = 0;
    std::int64_t sample_ = 0;
    SFAssignment21 proposal_{};

    static void require(bool ok, const char* reason) {
        if (!ok) throw std::runtime_error(reason);
    }
    U word(int slot) const {
        U n = 0;
        for (int i = 7; i >= 0; --i)
            n = n * 256 + expected_[8 * slot + i];
        return n;
    }
    void put(int slot, U value) {
        for (int i = 0; i < 8; ++i, value /= 256)
            expected_[8 * slot + i] = static_cast<std::uint8_t>(value);
    }
    template<class Library>
    void check(Library& plugin, std::size_t count) {
        require(!offered_ && word(1) == count, "G06 missing assignment or wrong committed prefix");
        // A short or no-op SAVE must not pass on stale bytes left by LOAD.
        scratch_ = expected_;
        for (auto& byte : scratch_) byte ^= 255;
        plugin.transfer(SF21_SAVE, scratch_);
        require(scratch_ == expected_, "G06 plugin image differs from accepted history");
    }

public:
    template<class Library>
    void begin(Library& plugin, const Image* seed, std::size_t count, int workers) {
        require(plugin.assigned != nullptr, "G06 requires sf_route21_assigned");
        plugin.reset();
        plugin.transfer(SF21_SAVE, scratch_);
        require(scratch_.size() >= 40 && scratch_[0] == 'G' && scratch_[1] == '0' &&
                scratch_[2] == '5' && scratch_[3] == 1 && workers > 0 &&
                scratch_[4] >= workers && scratch_[4] <= 64 && scratch_[5] <= 1 &&
                scratch_.size() == 32u + 8u * scratch_[4], "G06 requires G05 v1");
        expected_ = scratch_;
        std::fill(expected_.begin()+6, expected_.end(), 0);
        require(scratch_ == expected_, "G06 RESET retained state");
        if (seed) {
            require(seed->size() == expected_.size() &&
                    std::equal(expected_.begin(), expected_.begin()+8, seed->begin()),
                    "G06 wrong policy or incompatible seed");
            expected_ = *seed;
            scratch_ = *seed;
            plugin.transfer(SF21_LOAD, scratch_);
            require(scratch_ == *seed, "G06 LOAD modified its input");
        }
        check(plugin, count);
    }

    // Called on the actual post-report view, before the plugin borrows it.
    void proposing(const SFRoute21& v) {
        require(!offered_ && v.dispatch_id >= 0 && word(1) == U(v.dispatch_id) &&
                v.sample_ns >= 0 && v.send_ns >= v.sample_ns &&
                U(v.send_ns) >= word(2) && U(v.sample_ns) >= word(3) &&
                v.prompt > 0 && v.count > 0, "G06 invalid proposal sequence");
        using Rank = std::tuple<std::int64_t,U,int>;
        Rank best{};
        for (int i = 0; i < v.count; ++i) {
            const auto [count,p] = v.workers[i];
            require(p >= 0 && p < expected_[4] && count >= 0, "G06 invalid offered worker");
            const U bit = U(1) << p;
            require(!(offered_ & bit), "G06 duplicate worker");
            offered_ |= bit;
            if (!count) zero_ |= bit;
            // When enabled, max(T,t) has the same ordering as max(T-t,0).
            const U score = !expected_[5] && count && v.sample_ns < v.send_ns
                          ? std::max(word(4+p), U(v.send_ns)) : U(v.send_ns);
            const Rank rank{count,score,p};
            if (!i || rank < best) best = rank;
        }
        sample_ = v.sample_ns;
        proposal_ = {v.send_ns,v.dispatch_id,v.id,v.attempt,v.prompt,std::get<2>(best),-1};
    }

    template<class Library>
    void assigned(Library& plugin, const SFAssignment21& a, int proposed, int actual) {
        const auto& v = proposal_;
        require(offered_ && a.send_ns == v.send_ns && a.dispatch_id == v.dispatch_id &&
                a.id == v.id && a.attempt == v.attempt && a.prompt == v.prompt &&
                a.proposed == v.proposed && proposed == v.proposed && actual == a.actual &&
                actual >= 0 && actual < expected_[4] && (offered_ & (U(1) << actual)),
                "G06 proposal or actual assignment mismatch");
        plugin.assigned(&a);
        if (!expected_[5]) {
            for (int p = 0; p < expected_[4]; ++p)
                if (zero_ & (U(1) << p)) put(4+p,0);
            const U start = std::max(U(v.send_ns),word(4+actual));
            const U n = U(v.prompt);
            put(4+actual, std::min(U(INT64_MAX),start + (n*n+n)/2));
        }
        put(1,U(v.dispatch_id)+1);
        put(2,U(v.send_ns));
        put(3,U(sample_));
        offered_ = zero_ = 0;
        check(plugin,U(v.dispatch_id)+1);
    }

    template<class Library>
    void cut(Library& plugin, Image& image, std::size_t count) {
        check(plugin,count);
        image = scratch_;
    }
    template<class Library>
    void finish(Library& plugin, std::size_t count) {
        check(plugin,count);
    }
};
} // namespace sf21
