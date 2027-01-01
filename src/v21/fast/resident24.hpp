#pragma once
#include <algorithm>
#include <bit>
#include <cstdint>
#include <deque>
#include <unordered_map>
#include <vector>

namespace sf24 {
// Presence is NOT closed under ancestry. A released prefix can leave holes.
// Consecutive keys may be checked together only if the labels are dense on
// this query. compile_plan allocates every parent ID before its children.
class ResidentIndex24 {
    using Word = std::uint64_t;
    struct Change {
        std::int64_t time;
        int p, group;
        Word touched, present;
    };
    std::deque<Change> queue_;
    std::vector<std::unordered_map<int,Word>> workers_;
    bool merge_;
public:
    explicit ResidentIndex24(int workers,bool merge=true)
        : workers_(workers),merge_(merge) {}
    std::size_t pending() const { return queue_.size(); }

    void change(std::int64_t now,int p,int key,bool present) {
        const int group = key >> 6;
        const Word bit = Word{1} << (key & 63);
        if (merge_ && !queue_.empty()) {
            auto& prev = queue_.back();
            if (prev.time==now && prev.p==p && prev.group==group) {
                prev.touched |= bit;
                if (present) prev.present |= bit;
                else prev.present &= ~bit;
                return;
            }
        }
        queue_.push_back({now,p,group,bit,present ? bit : Word{0}});
    }

    void deliver(std::int64_t cutoff) {
        while (!queue_.empty() && queue_.front().time<=cutoff) {
            const auto& e = queue_.front();
            auto& words = workers_[e.p];
            auto& bits = words[e.group];
            bits = (bits & ~e.touched) | e.present;
            if (!bits) words.erase(e.group);
            queue_.pop_front();
        }
    }

    int depth(int p,const std::vector<int>& keys,int limit) const {
        const auto& words = workers_[p];
        int i=0;
        while (i<limit) {
            const int key=keys[i], group=key>>6, off=key&63;
            const auto it=words.find(group);
            if (it==words.end()) break;
            const Word bits=it->second;
            const int n=std::min(limit-i,64-off);
            // In a strictly increasing sequence, distance n-1 proves all
            // n positions consecutive. Never rely on the last bit alone.
            if (keys[i+n-1]-key==n-1) {
                const int run=std::countr_one(bits>>off);
                if (run<n) return i+run;
                i+=n;
            } else {
                do {
                    if (!(bits & (Word{1}<<(keys[i]&63)))) return i;
                    ++i;
                } while (i<limit && (keys[i]>>6)==group);
            }
        }
        return i;
    }
};
} // namespace sf24
