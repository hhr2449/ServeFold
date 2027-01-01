#pragma once
#include "d23_link.hpp"
#include <array>
#include <fstream>
#include <iomanip>
#include <tuple>

namespace sf23 {
// Two prepacked inputs (0 short, 1 long) and one local miss (2).
// Source locked until receipt. Destination reserved through publication or retirement.
struct Staging {
    using Ns = Link::Time;
    struct Request {
        Ns at, bytes, transfer, publish, release;
        Ns sent=-1, received=-1, start=-1, unlock=-1, retired=-1;
        bool holds=false;
    };
    std::array<Request,3> q;
    std::vector<Link> links;
    int rule, protect, late, wire;
    Ns capacity, used=0, now=0;
    int busy=-1;
    std::ofstream trace{"staging.csv"}, slices{"wire.csv"};

    Staging() {
        std::ifstream f("stage.cfg");
        f.exceptions(std::ios::failbit|std::ios::badbit);
        int size;
        Ns price, setup;
        f>>rule>>protect>>late>>capacity>>wire>>size>>price>>setup;
        for (auto& r:q) f>>r.at>>r.bytes>>r.transfer>>r.publish>>r.release;
        if (wire) links.emplace_back(size,price,setup,wire==1);
        else for(int i:{0,1}) links.emplace_back(int(q[i].bytes),q[i].transfer);
        trace.exceptions(std::ios::failbit|std::ios::badbit);
        slices.exceptions(std::ios::failbit|std::ios::badbit);
        trace<<"time_ns,event,id,occupied_bytes,source_bytes,decoder\n";
        slices<<std::setprecision(21)<<"link,id,start_ns,end_ns,bytes,left,contenders\n";
    }
    void log(const char* event,int id) {
        Ns source=0, dest=0;
        for (auto& r:q) {
            if (r.sent>=0 && r.received<0) source+=r.bytes;
            if (r.holds) dest+=r.bytes;
        }
        if (dest!=used || used>capacity) throw std::logic_error("staging ownership");
        trace<<now<<','<<event<<','<<id<<','<<used<<','<<source<<','<<busy<<'\n';
    }
    void complete() {
        for (int l=0;l<int(links.size());++l) {
            auto& link=links[l];
            for (auto id:link.advance(now)) {
                q.at(id).received=now;
                log("received",int(id));
            }
            for (const auto& s:link.slices())
                slices<<l<<','<<s.id<<','<<s.start_ns<<','<<s.end_ns<<','<<s.served_bytes
                      <<','<<s.remaining_bytes<<','<<s.contenders<<'\n';
        }
        if (busy<0) return;
        auto& r=q[busy];
        if (r.holds && r.unlock==now) {
            r.holds=false;
            used-=r.bytes;
            log("free",busy);
        }
        if (r.retired==now) {
            int id=busy;
            busy=-1;
            log("released",id);
        }
    }
    void admit() {
        // Reserve long's space even before its arrival when explicitly requested.
        int a=q[0].at<=q[1].at?0:1;
        for (int i:{a,1-a}) {
            auto& r=q[i];
            if (r.at>now || r.sent>=0) continue;
            Ns floor=(protect && i==0 && q[1].sent<0)?q[1].bytes:0;
            if (r.bytes+floor>capacity-used) {
                log(floor?"guard":"waiting",i);
                continue;
            }
            links[wire?0:i].submit(now,i,0,1,r.bytes);
            r.sent=now;
            r.holds=true;
            used+=r.bytes;
            log("reserved",i);
        }
    }
    void dispatch() {
        if (busy>=0) return;
        int pick=-1;
        for (int i:{0,1,2}) {
            auto& r=q[i];
            if (r.start>=0 || r.received<0 || r.received>now) continue;
            if (pick<0 || r.received<q[pick].received) pick=i;
        }
        if (rule && q[1].start<0) {
            if (q[1].received>=0) pick=1;
            else if (rule==2) return;
        }
        if (pick<0) return;
        auto& r=q[pick];
        r.start=now;
        if (r.release>INT64_MAX-now) throw std::overflow_error("decoder clock");
        r.retired=now+r.release;
        if (pick!=2) r.unlock=late?r.retired:now+r.publish;
        busy=pick;
        log("start",pick);
    }
    void run() {
        q[2].received=q[2].at;
        for (;;) {
            complete();
            for (int i:{0,1,2}) if (q[i].at==now) log("arrival",i);
            admit();
            dispatch();
            Ns next=-1;
            auto consider=[&](Ns t){if(t>now && (next<0 || t<next)) next=t;};
            for (auto& r:q) consider(r.at);
            for (auto& link:links) consider(link.next_ns());
            if (busy>=0) { consider(q[busy].unlock); consider(q[busy].retired); }
            if (next<0) break;
            now=next;
        }
        for (auto& l:links) if (!l.empty()) throw std::logic_error("unfinished wire");
        if (rule==2 && q[1].sent<0 && q[0].holds && busy<0) {
            log("cycle",1);
            return;
        }
        for (auto& r:q) if (r.start<0 || r.holds || r.retired>now)
            throw std::logic_error("unfinished staging");
        log("drained",-1);
    }
};
}
