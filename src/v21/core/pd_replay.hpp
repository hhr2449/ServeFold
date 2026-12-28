#pragma once
#include "options.hpp"
#include <array>
#include <chrono>
#include <map>

namespace sf21 {

// Either rebuild from immutable inputs or resume a live session copy.
// Check the entire output prefix before overriding the pending arrival.
class PdReplay {
    using Clock = std::chrono::steady_clock;
    using Files = std::map<std::filesystem::path,std::uintmax_t>;
    std::filesystem::path base_;
    Files files_;
    std::ofstream timings_;
    Clock::time_point started_;
    bool reached_ = false;
    enum class Phase { Fresh, Base, Copying, Prepared, Ready, Changed, Done };
    Phase phase_ = Phase::Fresh;
    std::filesystem::path sibling_;
    std::array<int,2> target_{};
    int primary_p_ = -1;
    int physical_ = -1;
    Time time_ = -1;
    bool fork_, share_;

    static void compare(const std::filesystem::path& base, const std::filesystem::path& candidate,
                        std::uintmax_t n) {
        std::ifstream a(base,std::ios::binary), b(candidate,std::ios::binary);
        std::array<char,16384> x,y;
        for (std::uintmax_t at = 0; at < n;) {
            const auto count = static_cast<std::streamsize>(std::min<std::uintmax_t>(x.size(),n-at));
            if (!a.read(x.data(),count) || !b.read(y.data(),count)) throw std::runtime_error("short checkpoint prefix");
            const auto it = std::mismatch(x.begin(),x.begin()+count,y.begin()).first;
            if (it != x.begin()+count)
                throw std::logic_error("checkpoint divergence in " + candidate.string() +
                                       " at byte " + std::to_string(at + (it-x.begin())));
            at += count;
        }
    }

public:
    PdReplay(const std::filesystem::path& root, bool fork, bool share)
        : timings_(output(root / "replay.csv")), fork_(fork), share_(share) {
        timings_ << "arm,method,id,attempt,dispatch_id,at_ns,files,bytes,build_prefix_wall_ns,checkpoint_wall_ns\n";
    }
    void start(const Options& opt, const std::string& label, bool resume) {
        const std::array<int,2> target{opt.route.target_id,opt.route.target_attempt};
        if (fork_ != opt.native_fork || share_ != opt.share_prefix)
            throw std::logic_error("PD branch mode changed");
        if (phase_ == Phase::Fresh && label == "base" && !resume) {
            target_ = target;
            primary_p_ = opt.route.target_p;
            phase_ = Phase::Base;
        } else if (phase_ == Phase::Ready && label == "changed" && resume == fork_ &&
                   (sibling_.empty() ? opt.out / "base" == base_ && opt.route.target_p == primary_p_
                                     : opt.out == sibling_) &&
                   target == target_) {
            phase_ = Phase::Changed;
        } else throw std::logic_error("expected one PD base and its matching changed arm");
        reached_ = false;
        started_ = Clock::now();
    }
    void finish() {
        const bool base = phase_ == (fork_ ? Phase::Prepared : Phase::Base);
        if (!reached_ || (!base && phase_ != Phase::Changed))
            throw std::invalid_argument("missing or already closed PD branch point");
        phase_ = (base || !sibling_.empty()) ? Phase::Ready : Phase::Done;
        sibling_.clear();
    }
    template<class Save>
    void cut(const std::filesystem::path& path, int id, int attempt, int physical, Time t, Save save) {
        if (reached_) throw std::logic_error("repeated branch point");
        if (id != target_[0] || attempt != target_[1])
            throw std::logic_error("second PD cut needs a new pair");
        if (phase_ == Phase::Base) {
            physical_ = physical;
            time_ = t;
        } else if (phase_ != Phase::Changed || physical != physical_ || t != time_)
            throw std::logic_error("PD cut dispatch or time changed");
        const auto begin = Clock::now();
        auto state = output(path / "cut.txt");
        state << "pending " << id << ' ' << attempt << ' ' << physical << ' ' << t << '\n';
        save(state);
        state.close();
        Files files;
        std::uintmax_t total = 0;
        for (const auto& entry : std::filesystem::directory_iterator(path)) {
            const auto bytes = entry.file_size();
            files.emplace(entry.path().filename(),bytes);
            total += bytes;
        }
        if (base_.empty()) {
            base_ = path;
            files_ = files;
            auto index = output(path.parent_path() / "prefix.csv");
            index << "file,bytes\n";
            for (const auto& [name,n] : files) index << name.string() << ',' << n << '\n';
            index.close();
        } else {
            if (share_) {
                // Both arms read exactly the same flushed prefix. Only the pending
                // checkpoint itself is generated independently after rebinding.
                for (auto& [name,n] : files) {
                    if (name=="cut.txt") continue;
                    if (n) throw std::logic_error("resumed writer emitted data before the cut");
                    n=files_.at(name);
                    total+=n;
                }
            }
            if (files_ != files) throw std::logic_error("checkpoint output set or length differs");
            for (const auto& [name,n] : files)
                if (!share_ || name=="cut.txt") compare(base_ / name,path / name,n);
        }
        const auto end = Clock::now();
        using Ns = std::chrono::nanoseconds;
        timings_ << (share_ && !base_.empty() && path!=base_ ? "changed" : path.filename().string()) << (share_ ? ",shared_prefix," : fork_ ? ",native_fork," : ",full_replay,")
                 << id << ',' << attempt << ',' << physical
                 << ',' << t << ',' << files.size() << ',' << total << ','
                 << std::chrono::duration_cast<Ns>(begin-started_).count() << ','
                 << std::chrono::duration_cast<Ns>(end-begin).count() << '\n';
        timings_.flush();
        reached_ = true;
    }
    // The base has finished. A new session must independently reproduce
    // the complete pending prefix before this sibling can override it.
    void replay_sibling(const std::filesystem::path& root) {
        if (fork_ || phase_ != Phase::Ready || !sibling_.empty() ||
            root == base_.parent_path())
            throw std::logic_error("replay needs a fresh sibling after a completed base");
        sibling_ = root;
    }
    template<class Copy>
    void fork(const std::filesystem::path& dest, Copy copy) {
        const bool first = phase_ == Phase::Base;
        if (!fork_ || !reached_ || (!first && phase_ != Phase::Ready) ||
            !sibling_.empty() || dest.filename() != "changed" ||
            first != (dest.parent_path() == base_.parent_path()))
            throw std::logic_error("fork needs the original pending image and a fresh destination");
        // Only an entirely written prefix may be consumed. An exception
        // leaves the pair in Copying and cannot be retried as a completed cut.
        phase_ = Phase::Copying;
        const auto before = Clock::now();
        copy();
        const auto middle = Clock::now();
        new_directory(dest);
        if (share_) new_directory(dest/"suffix");
        // The cut owns exactly n bytes, including platform line endings. Copy
        // only data, not filesystem metadata. Never copy the parent's suffix.
        std::array<char,32768> buffer;
        for (const auto& [name,n] : files_) {
            if (name == "cut.txt") continue;
            if (share_) {
                // Presence drives conditional resume of rounds, verification and grants.
                output(dest/"suffix"/name).close();
                continue;
            }
            std::ifstream source(base_ / name, std::ios::binary);
            std::ofstream sink(dest / name, std::ios::binary);
            for (auto remaining = n; remaining;) {
                const auto count = std::min<std::uintmax_t>(remaining, buffer.size());
                if (!source.read(buffer.data(),count)) throw std::runtime_error("short fork prefix " + name.string());
                sink.write(buffer.data(),count);
                remaining -= count;
            }
            sink.close();
            if (!sink) throw std::runtime_error("failed to copy fork prefix " + name.string());
        }
        const auto end = Clock::now();
        auto out = output(dest.parent_path() / "copy.csv");
        using Ns = std::chrono::nanoseconds;
        out << "state_wall_ns,prefix_files_wall_ns\n"
            << std::chrono::duration_cast<Ns>(middle-before).count() << ','
            << std::chrono::duration_cast<Ns>(end-middle).count() << '\n';
        out.close();
        if (!first) sibling_ = dest.parent_path();
        phase_ = first ? Phase::Prepared : Phase::Ready;
    }
};
} // namespace sf21
