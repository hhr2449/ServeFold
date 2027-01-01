#pragma once
#include <algorithm>
#include <cstdint>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace sf24 {
// Keys denote whole paths, not token blocks. Only dispatched rows are seen.
// Base = reverse scan plus full rewrite. Seek keeps the full rewrite.
// Flat updates only the overlapping part of the unique intervention path.
// Ranges encodes that path by successive prefix assignments.
enum class AffinityMode { Base, Seek, Flat, Ranges, Auto };
struct Match24 { int worker=-1, depth=0, overlap=0; };
struct AffinityWork24 {
    std::uint64_t queries=0,keys=0,reads=0,writes=0,comparisons=0,range_writes=0;
    std::size_t peak_ranges=0;
};

class Affinity24 {
    struct End { int depth, worker; };
    std::unordered_map<int,int> owner_;
    std::vector<int> spine_;
    std::vector<End> ends_;  // strictly decreasing depths, shortest prefix last
    AffinityMode mode_;
    AffinityWork24 work_;

    int lookup(int key){
        ++work_.reads;
        auto it=owner_.find(key);
        return it==owner_.end()?-1:it->second;
    }
    int overlap(const std::vector<int>& keys,int depth){
        int hi=std::min(depth,int(spine_.size()));
        if(!hi)return 0;
        ++work_.comparisons;
        if(keys[hi-1]==spine_[hi-1])return hi;
        int lo=0;
        while(lo+1<hi){
            int mid=lo+(hi-lo)/2;
            ++work_.comparisons;
            if(keys[mid-1]==spine_[mid-1])lo=mid;
            else hi=mid;
        }
        return lo;
    }
    int at(int depth) const {
        auto it=std::partition_point(ends_.begin(),ends_.end(),[depth](End e){return e.depth>=depth;});
        return (it-1)->worker;
    }
    void overwrite(int depth,int worker){
        ++work_.range_writes;
        while(!ends_.empty() && ends_.back().depth<=depth)ends_.pop_back();
        if(ends_.empty()||ends_.back().worker!=worker)ends_.push_back({depth,worker});
        work_.peak_ranges=std::max(work_.peak_ranges,ends_.size());
    }
    Match24 seen(const std::vector<int>& keys){
        const int n=int(keys.size());
        if(!n)return {};
        if(mode_==AffinityMode::Base||(mode_==AffinityMode::Auto && n<=8)){
            for(int i=n;i>0;--i){
                int p=lookup(keys[i-1]);
                if(p>=0)return {p,i};
            }
            return {};
        }
        // For each seen node all its ancestors are seen. Exact repeats and
        // wholly new roots cost one and two probes respectively.
        int p=lookup(keys.back());
        if(p>=0)return {p,n};
        if(n==1 || (p=lookup(keys.front()))<0)return {};
        int lo=1,hi=n;
        while(lo+1<hi){
            int mid=lo+(hi-lo)/2;
            int worker=lookup(keys[mid-1]);
            if(worker>=0){lo=mid;p=worker;}
            else hi=mid;
        }
        return {p,lo};
    }
public:
    explicit Affinity24(AffinityMode mode=AffinityMode::Auto):mode_(mode){}
    const AffinityWork24& work()const{return work_;}
    Match24 probe(const std::vector<int>& keys){
        ++work_.queries;work_.keys+=keys.size();
        auto m=seen(keys);
        if(spine_.empty()||!m.depth)return m;
        m.overlap=overlap(keys,m.depth);
        if(!ends_.empty()&&m.depth==m.overlap)m.worker=at(m.depth);
        return m;
    }
    // probe and commit are adjacent in dispatch order. Overrides are applied
    // at commit, never to the visible proposal. Only one override is legal.
    void commit(const std::vector<int>& keys,Match24 m,int actual){
        auto write=[&](int lo,int hi){
            for(int i=lo;i<hi;++i)owner_[keys[i]]=actual;
            work_.writes+=hi-lo;
        };
        const int n=int(keys.size());
        if(mode_==AffinityMode::Base||mode_==AffinityMode::Seek){
            write(0,n);
            return;
        }
        if(m.depth&&actual!=m.worker){
            if(!spine_.empty())throw std::logic_error("affinity24 requires a single override");
            spine_=keys;
            // Only the prefix that was already visible can have old branches.
            // Retain the full path to simplify later intersection checks.
            if(mode_==AffinityMode::Ranges||(mode_==AffinityMode::Auto && n>=16)){
                overwrite(n,actual);
                write(m.depth,n);
            }else write(0,n);
            return;
        }
        if(m.overlap){
            if(ends_.empty())write(0,m.overlap);
            else overwrite(m.overlap,actual);
        }
        write(m.depth,n);
    }
};
} // namespace sf24
