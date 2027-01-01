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
// Legacy mode floors shares on a Q24 grid. live24 keeps bytes * ns_per_page
// on a rational grid whose denominator follows contention. One ns supplies
// page_bytes units before scaling. Complete on integer ticks.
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
        std::uint64_t scale=1;
        int parts=1, priority=-1; // >=0 selects a nonpreemptive PD page queue
        int link() const { return path[ordinal]; }
    };
    std::vector<PdLink> prices_;
    PdSharing mode_;
    bool fractional_=false;
    Time capacity_, now_=0;
    using Key=std::pair<Time,int>;
    std::map<Key,Flow> live_;
    std::size_t commands_=0, paged_=0;
    Time grid() const { return fractional_ ? 1 : unit; }

    void validate(std::span<const int> path, Time bytes) const {
        if (path.empty() || bytes<=0) throw std::invalid_argument("empty flow or path");
        for (int i:path) {
            const auto price=prices_.at(i);
            if (!fractional_ && Work(bytes)*price.ns_per_page > ~Work(0)/unit)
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
        f.scale=1;
        f.remaining=Work(f.bytes)*price.ns_per_page*grid();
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
    struct Share { Work per_ns; std::uint64_t grow; };
    Share share(const Flow& f,const std::vector<Time>& totals) const {
        const auto total=std::uint64_t(totals[f.link()]);
        const Work num=Work(fractional_ ? capacity_/unit : capacity_)*f.weight;
        const Work whole=num/total;
        if (!fractional_) return {whole,1};
        const Work rem=num%total;
        if (!rem) return {whole*f.scale,1};
        // Express both the balance and the new rate on a common integer
        // scale. Splitting the same service at an unrelated event costs
        // nothing. For live24 a tick is below 2^95 after scaling.
        const auto residue=std::uint64_t(rem*f.scale%total);
        const auto grow=total/std::gcd(residue,total);
        // Keep one spare bit for the final tick. An inexact result must
        // not silently enter a deployment comparison.
        if (grow>1 && (f.scale>UINT64_MAX/grow || f.remaining>(~Work(0)>>1)/grow))
            throw std::overflow_error("exact flow share exceeds 64-bit denominator or 127-bit work");
        const auto scale=f.scale*grow;
        return {whole*scale+rem*scale/total,grow};
    }
    Time boundary(const Rates& r) const {
        if (live_.empty()) return -1;
        Work delay=~Work(0);
        for (const auto& [id,f]:live_) {
            if (f.ready<=now_ && !r.runs(f)) continue;
            Work delta;
            if (f.ready>now_) delta=Work(f.ready-now_);
            else {
                const auto rate=share(f,r.totals);
                delta=1+(f.remaining*rate.grow-1)/rate.per_ns;
            }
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
    void preserve_fractions() {
        if (!live_.empty()) throw std::logic_error("select flow precision before sending");
        fractional_=true;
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
            const auto rate=share(f,r.totals);
            f.remaining*=rate.grow;
            f.scale*=rate.grow;
            const auto service=std::min(f.remaining,rate.per_ns*Work(time-start));
            f.remaining-=service;
            const long double scale=static_cast<long double>(prices_[f.link()].ns_per_page)*grid()*f.scale;
            out.slices.push_back({id,f.ordinal,f.link(),start,time,f.weight,r.totals[f.link()],
                                  service/scale,f.remaining/scale,part});
            if (f.remaining) {
                if (f.scale>1) {
                    const auto common=std::gcd(std::uint64_t(f.remaining%f.scale),f.scale);
                    f.remaining/=common;
                    f.scale/=common;
                }
                ++it;
                continue;
            }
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
