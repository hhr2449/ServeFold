#pragma once
#include "topology.hpp"
#include <numeric>

namespace sf21 {

enum class PdSharing { Weighted, ReadyFIFO };
enum class PdPagePolicy { Whole, FIFO, LongFirst };

struct PdFlowSlice {
    std::int64_t serial;
    int ordinal, link;
    std::int64_t start_ns, end_ns, weight, total_weight;
    long double served_bytes, remaining_bytes;
    int part = 0;
};

struct PdFlowFrame {
    std::vector<PdFlowSlice> slices;
    std::vector<PdHop> hops;
    std::vector<std::int64_t> done;
};

// Store and forward, weighted processor sharing on the current hop only.
// Work is bytes * ns_per_page in Q24. One ns supplies page_bytes << 24
// units. Round each share down, and completion up to an integer tick.
// Never donate unused service from a finishing tick to another packet.
class PdFlowNetwork {
    using Time = std::int64_t;
    using Work = __uint128_t;
    static constexpr Time unit = Time(1) << 24;
    struct Flow {
        std::vector<int> path;
        Time bytes, weight, entered=0, ready=0, first=-1;
        int ordinal=0;
        Work remaining=0;
        int parts=1, priority=-1; // >=0 selects a nonpreemptive PD page queue
        int link() const { return path[ordinal]; }
    };
    std::vector<PdLink> prices_;
    PdSharing mode_;
    Time capacity_, now_=0;
    using Key=std::pair<Time,int>;
    std::map<Key,Flow> live_;
    std::size_t commands_=0, paged_=0;

    void validate(std::span<const int> path, Time bytes) const {
        if (path.empty() || bytes<=0) throw std::invalid_argument("empty flow or path");
        for (int i:path) {
            const auto price=prices_.at(i);
            if (Work(bytes)*price.ns_per_page > ~Work(0)/unit)
                throw std::overflow_error("flow work outside Q24 range");
        }
    }
    void enter(Flow& f) const {
        const auto price=prices_[f.link()];
        if (price.setup_ns>std::numeric_limits<Time>::max()-now_)
            throw std::overflow_error("flow setup outside time domain");
        f.entered=now_;
        f.first=-1;
        f.ready=now_+price.setup_ns;
        f.remaining=Work(f.bytes)*price.ns_per_page*unit;
    }
    struct Rates {
        std::vector<Time> totals;
        std::vector<const Flow*> head;
        bool fifo;
        bool queued(const Flow& f) const { return fifo || f.priority>=0; }
        bool runs(const Flow& f) const { return !queued(f) || head[f.link()]==&f; }
    };
    Rates rates() const {
        Rates r;
        r.totals.resize(prices_.size());
        r.fifo=mode_==PdSharing::ReadyFIFO;
        if (r.fifo || paged_) r.head.resize(prices_.size());
        for (const auto& [id,f]:live_) if (f.ready<=now_) {
            auto& total=r.totals[f.link()];
            if (r.queued(f)) {
                // A PD queue contributes one contender to weighted sharing.
                // Finish a started page. Break new ties by arrival, then
                // command serial and part index (map iteration order).
                auto& head=r.head[f.link()];
                if (!head || f.first>=0 || (head->first<0 &&
                    (f.priority>head->priority || (f.priority==head->priority && f.ready<head->ready))))
                    head=&f;
                continue;
            }
            if (capacity_-total<f.weight) throw std::overflow_error("flow weight below service precision");
            total+=f.weight;
        }
        for (auto* head:r.head) if (head) {
            auto& total=r.totals[head->link()];
            if (capacity_-total<head->weight) throw std::overflow_error("page share below precision");
            total+=head->weight;
        }
        return r;
    }
    Work speed(const Flow& f,const std::vector<Time>& totals) const {
        return Work(capacity_)*f.weight/totals[f.link()];
    }
    Time boundary(const Rates& r) const {
        if (live_.empty()) return -1;
        Work delay=~Work(0);
        for (const auto& [id,f]:live_) {
            if (f.ready<=now_ && !r.runs(f)) continue;
            const Work delta=f.ready>now_ ? Work(f.ready-now_) :
                1+(f.remaining-1)/speed(f,r.totals);
            delay=std::min(delay,delta);
        }
        if (delay>Work(std::numeric_limits<Time>::max()-now_))
            throw std::overflow_error("flow boundary outside time domain");
        return now_+Time(delay);
    }
public:
    PdFlowNetwork(std::vector<PdLink> links,int page_bytes,PdSharing mode=PdSharing::Weighted)
        :prices_(std::move(links)),mode_(mode),capacity_(Time(page_bytes)*unit) {
        if (prices_.empty() || page_bytes<=0) throw std::invalid_argument("invalid flow network");
        for (auto p:prices_) if (p.ns_per_page<1 || p.setup_ns<0)
            throw std::invalid_argument("invalid flow link price");
    }
    bool empty() const { return live_.empty(); }
    std::size_t size() const { return commands_; }
    bool contains(Time serial) const {
        auto it=live_.lower_bound({serial,0});
        return it!=live_.end() && it->first.first==serial;
    }
    Time next_ns() const { return boundary(rates()); }
    bool idle(std::span<const int> path) const {
        for (const auto& [id,f]:live_)
            if (std::find(path.begin(),path.end(),f.link())!=path.end()) return false;
        return true;
    }
    void send(Time serial, std::span<const int> path, Time bytes, int weight=1) {
        validate(path,bytes);
        if (weight<1 || serial<0) throw std::invalid_argument("invalid flow identity or weight");
        Flow f{{path.begin(),path.end()},bytes,weight};
        enter(f);
        if (contains(serial)) throw std::logic_error("duplicate active flow");
        live_.emplace(Key{serial,0},std::move(f));
        ++commands_;
    }
    void send_pages(Time serial,std::span<const int> path,int pages,int priority) {
        if (pages<1 || priority<0 || mode_!=PdSharing::Weighted)
            throw std::invalid_argument("PD pages need a weighted network and nonnegative priority");
        send(serial,path,capacity_/unit);
        auto& first=live_.at({serial,0});
        first.parts=pages;
        first.priority=priority;
        ++paged_;
    }
    // Keep work on the current hop. Only the unstarted suffix changes.
    void reroute(Time serial, std::span<const int> suffix) {
        auto it=live_.lower_bound({serial,0});
        if (it==live_.end() || it->first.first!=serial) throw std::out_of_range("inactive flow");
        auto& f=it->second;
        if (f.parts>1 && (it->first.second || f.first>=0 || f.ordinal))
            throw std::logic_error("cannot reroute a started multi-page PD");
        validate(suffix,f.bytes);
        f.path.resize(f.ordinal+1);
        f.path.insert(f.path.end(),suffix.begin(),suffix.end());
    }
    PdFlowFrame advance(Time time) {
        PdFlowFrame out;
        if (time<now_) throw std::logic_error("flow clock reversed");
        if (live_.empty() || time==now_) { now_=time; return out; }
        auto r=rates();
        if (time>boundary(r)) throw std::logic_error("skipped flow boundary");
        const Time start=now_;
        now_=time;
        std::vector<Key> retired;
        for (auto it=live_.begin(); it!=live_.end();) {
            auto& [key,f]=*it;
            auto [id,part]=key;
            if (f.ready>start || !r.runs(f)) { ++it; continue; }
            if (f.first<0) f.first=start;
            const auto service=std::min(f.remaining,speed(f,r.totals)*Work(time-start));
            f.remaining-=service;
            const long double scale=static_cast<long double>(prices_[f.link()].ns_per_page)*unit;
            out.slices.push_back({id,f.ordinal,f.link(),start,time,f.weight,r.totals[f.link()],
                                  service/scale,f.remaining/scale,part});
            if (f.remaining) { ++it; continue; }
            out.hops.push_back({id,f.ordinal,f.link(),f.entered,f.first,time,part});
            // Release the next page to the first hop only now. Each page
            // pays setup on every hop and can overlap the previous page.
            if (!f.ordinal && part+1<f.parts) {
                auto& next=live_.emplace(Key{id,part+1},f).first->second;
                enter(next);
            }
            if (++f.ordinal==int(f.path.size())) {
                retired.push_back(key);
                // Equal priorities and identical routes preserve part order.
                if (part+1==f.parts) {
                    out.done.push_back(id);
                    --commands_;
                    if (f.priority>=0) --paged_;
                }
            } else {
                enter(f);
            }
            ++it;
        }
        for (auto key:retired) live_.erase(key);
        return out;
    }
};
} // namespace sf21
