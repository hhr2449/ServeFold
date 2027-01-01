#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>
#include <map>
#include <queue>
#include <functional>
#include <stdexcept>
#include <vector>

namespace sf23 {
// One bidirectional bottleneck. Equal-weight Q24 service as in PdFlowNetwork.
// Setup overlaps other work. Cancellation drops only the unpaid suffix.
class Link {
public:
    using Time=std::int64_t;
    struct Slice {
        Time id;
        int src,dst;
        Time start_ns,end_ns;
        long double served_bytes,remaining_bytes;
        Time contenders;
    };
private:
    using Work=__uint128_t;
    static constexpr Time unit=Time(1)<<24;
    static constexpr Time limit=std::numeric_limits<Time>::max();
    struct Packet {
        int src,dst;
        Time ready,order;
        Work total,left;
    };
    std::map<Time,Packet> active_;
    std::vector<Slice> slices_;
    Time page_,cost_,setup_,now_=0,order_=0;
    bool shared_;
    struct Service {
        Time head=-1,count=0;
        Work speed=0;
    };
    Service service() const {
        Service r;
        Time first=limit;
        for (auto& [id,p]:active_) if (p.ready<=now_) {
            ++r.count;
            if (p.order<first) { first=p.order; r.head=id; }
        }
        if (r.count) {
            r.speed=(Work(page_)*unit)/(shared_?r.count:1);
            if (!r.speed) throw std::overflow_error("link share below Q24 precision");
        }
        return r;
    }
    Time boundary(Service r) const {
        if (empty()) return -1;
        Work delay=~Work(0);
        for (auto& [id,p]:active_) {
            if (p.ready>now_) delay=std::min(delay,Work(p.ready-now_));
            else if (shared_ || id==r.head) delay=std::min(delay,1+(p.left-1)/r.speed);
        }
        if (delay>Work(limit-now_)) throw std::overflow_error("link completion overflows ns");
        return now_+Time(delay);
    }
    long double bytes(Work work) const {
        return static_cast<long double>(work)/(static_cast<long double>(cost_)*unit);
    }
    void at(Time t) const {
        if (t!=now_) throw std::logic_error("advance the link before issuing or cancelling");
    }
public:
    Link(int page_bytes,Time ns_per_page,Time setup_ns=0,bool shared=true)
        :page_(page_bytes),cost_(ns_per_page),setup_(setup_ns),shared_(shared) {
        if (page_<1 || cost_<0 || setup_<0) throw std::invalid_argument("invalid link price");
    }
    bool enabled() const {return cost_!=0;}
    bool empty() const {return active_.empty();}
    std::size_t size() const {return active_.size();}
    bool contains(Time id) const {return active_.contains(id);}
    Time next_ns() const {return boundary(service());}
    const std::vector<Slice>& slices() const {return slices_;}
    void submit(Time t,Time id,int src,int dst,Time n) {
        at(t);
        if (!enabled() || src<0 || dst<0 || src==dst || n<=0 || id<0)
            throw std::invalid_argument("disabled link or invalid transfer");
        if (setup_>limit-t || Work(n)*cost_>~Work(0)/unit)
            throw std::overflow_error("transfer outside representable range");
        Work work=Work(n)*cost_*unit;
        if (!active_.emplace(id,Packet{src,dst,t+setup_,order_,work,work}).second)
            throw std::logic_error("duplicate outstanding transfer");
        ++order_;
    }
    // Same live work and setup deadlines, different assumed ns per page.
    // Round the remaining work upward by less than one Q24 unit.
    Time quote_at(Time t,Time n,Time cost) const {
        at(t);
        if (cost<=0 || !enabled()) throw std::invalid_argument("positive assumed and actual rates required");
        if (cost==cost_) return estimate(t,n);
        Link tmp(page_,cost,setup_,shared_);
        tmp.now_=now_;
        for (auto [id,p]:active_) {
            Work whole=p.left/cost_;
            Work tail=((p.left%cost_)*cost+cost_-1)/cost_;
            if (whole>(~Work(0)-tail)/cost) throw std::overflow_error("repricing overflow");
            p.left=whole*cost+tail;
            p.total=p.left;
            tmp.active_.emplace(id,p);
        }
        return tmp.estimate(t,n);
    }
    // Completion delay of one additional transfer, excluding future arrivals.
    // Earlier senders can finish while its setup is in progress. Outside this
    // query the real scheduler is unchanged, including the last paid slices.
    Time estimate(Time t,Time n) const {
        at(t);
        if (!enabled()) return -1;
        if (n<1 || setup_>limit-t || Work(n)*cost_>~Work(0)/unit)
            throw std::invalid_argument("invalid estimated transfer");
        const Work own=Work(n)*cost_*unit, full=Work(page_)*unit;
        auto add=[&](Time from,Work delay) {
            if (delay>Work(limit-from)) throw std::overflow_error("estimated link time overflow");
            return from+Time(delay);
        };
        Time start=t+setup_;
        if (empty()) return add(start,1+(own-1)/full)-t;
        std::vector<const Packet*> sorted;
        sorted.reserve(active_.size());
        for (auto& [id,x]:active_) sorted.push_back(&x);
        std::sort(sorted.begin(),sorted.end(),[](auto a,auto b){return a->order<b->order;});
        Time cursor=t;
        if (!shared_) {
            for (auto p:sorted) cursor=add(std::max(cursor,p->ready),1+(p->left-1)/full);
            return add(std::max(start,cursor),1+(own-1)/full)-t;
        }
        // Virtual work advances by precisely the per-flow share, even on
        // the final rounded tick. Finishing packets donate no fractional tick.
        Work clock=0;
        std::priority_queue<Work,std::vector<Work>,std::greater<Work>> finish;
        std::size_t i=0;
        Work target=0;
        for (;;) {
            while (!finish.empty() && finish.top()<=clock) finish.pop();
            if (target && target<=clock) return cursor-t;
            while (i<sorted.size() && sorted[i]->ready<=cursor) {
                finish.push(clock+std::min(sorted[i]->left,Work(limit)*full+1));
                ++i;
            }
            if (!target && cursor==start) target=clock+std::min(own,Work(limit)*full+1);
            Time stop=i<sorted.size()?sorted[i]->ready:start;
            if (!target && finish.empty()) {cursor=stop;continue;}
            Work rate=full/(finish.size()+bool(target));
            if (!rate) throw std::overflow_error("link share below Q24 precision");
            Work bound=target?target:finish.top();
            if (!finish.empty()) bound=std::min(bound,finish.top());
            Work dt=1+(bound-clock-1)/rate;
            if (!target) dt=std::min(dt,Work(stop-cursor));
            cursor=add(cursor,dt);
            clock+=dt*rate;
        }
    }
    long double paid(Time id) const {
        auto& p=active_.at(id);
        return bytes(p.total-p.left);
    }
    long double cancel(Time t,Time id) {
        at(t);
        long double delivered=paid(id);
        active_.erase(id);
        return delivered;
    }
    std::vector<Time> advance(Time t) {
        Service r=service();
        Time next=boundary(r);
        if (t<now_ || (next!=-1 && t>next)) throw std::logic_error("invalid link step");
        slices_.clear();
        std::vector<Time> done;
        if (t==now_) return done;
        for (auto it=active_.begin();it!=active_.end();) {
            auto& [id,p]=*it;
            if (p.ready>now_ || (!shared_ && id!=r.head)) { ++it; continue; }
            Work served=std::min(p.left,r.speed*Work(t-now_));
            p.left-=served;
            slices_.push_back({id,p.src,p.dst,now_,t,bytes(served),bytes(p.left),r.count});
            if (p.left) ++it;
            else { done.push_back(id); it=active_.erase(it); }
        }
        now_=t;
        return done;
    }
};
}
