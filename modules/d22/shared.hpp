#pragma once
#include "online.hpp"
#include "flow_link.hpp"
#include <set>

namespace live22 {
// Both calendars use exactly the same store-and-forward Q24 hop service.
// split advances only a touched link or the next link boundary.
struct Hop {
    Time serial;
    int ordinal,link;
    Time entered,start,end;
    bool shared;
};
struct Network {
    using Pipe=sf21::PdFlowNetwork;
    struct Flight { const vector<int>* path; int hop=0; bool shared=false; };
    bool split,defer,compact=false,detail=false;
    Time shared_count=0;
    vector<Pipe> pipes;
    map<Time,Flight> active;
    set<pair<Time,int>> due;
    vector<Time> wake;
    vector<int> changed;
    vector<bool> dirty;
    vector<Hop> hops;
    vector<Time> done;
    Time serial=0,peak=0;
    Network(vector<sf21::PdLink> links,int page,bool fifo,bool grouped,bool batch):split(grouped),defer(batch) {
        auto discipline=fifo?sf21::PdSharing::ReadyFIFO:sf21::PdSharing::Weighted;
        if (split) {
            for (auto link:links) pipes.emplace_back(vector<sf21::PdLink>{link},page,discipline);
        } else pipes.emplace_back(links,page,discipline);
        wake.resize(pipes.size(),-1);
        dirty.resize(pipes.size());
    }
    Time next() {
        // No rate can be observed between admissions at the same tick.
        for (int i:changed) {
            refresh(i);
            dirty[i]=false;
        }
        changed.clear();
        return due.empty()?INT64_MAX:due.begin()->first;
    }
    void refresh(int i) {
        if (wake[i]>=0) due.erase({wake[i],i});
        wake[i]=pipes[i].next_ns();
        if (wake[i]>=0) due.emplace(wake[i],i);
    }
    void account(const sf21::PdFlowFrame& frame) {
        for (auto& s:frame.slices) if (s.weight<s.total_weight) active.at(s.serial).shared=true;
        for (auto& h:frame.hops) {
            auto& f=active.at(h.serial);
            if (compact) shared_count+=f.shared;
            if (!compact || detail) hops.push_back({h.serial,f.hop,f.path->at(f.hop),h.ready_ns,h.start_ns,h.end_ns,f.shared});
            ++f.hop;
            f.shared=false;
        }
    }
    void enter(Time t,Time id,Time bytes,int weight) {
        auto& f=active.at(id);
        int i=split?f.path->at(f.hop):0;
        auto& pipe=pipes[i];
        // New submissions happen only after all ties at t have retired.
        if (!compact || !dirty[i]) {
            auto frame=pipe.advance(t);
            check(frame.hops.empty(),"unprocessed network boundary");
            account(frame);
        }
        if (split) pipe.send(id,array<int,1>{0},bytes,weight);
        else pipe.send(id,*f.path,bytes,weight);
        if (!defer) refresh(i);
        else if (!dirty[i]) {
            dirty[i]=true;
            changed.push_back(i);
        }
    }
    Time send(Time t,const vector<int>& path,Time bytes,int weight) {
        Time id=serial++;
        active.emplace(id,Flight{&path});
        peak=max(peak,Time(active.size()));
        enter(t,id,bytes,weight);
        return id;
    }
    template<class Work> void advance(Time t,const Work& work) {
        hops.clear();
        done.clear();
        vector<Time> transfer;
        while (next()==t) {
            int i=due.begin()->second;
            auto frame=pipes[i].advance(t);
            account(frame);
            refresh(i);
            for (Time id:frame.done) {
                auto& f=active.at(id);
                if (f.hop==int(f.path->size())) {
                    done.push_back(id);
                    active.erase(id);
                } else transfer.push_back(id);
            }
        }
        sort(done.begin(),done.end());
        sort(hops.begin(),hops.end(),[](auto a,auto b){return a.serial<b.serial;});
        sort(transfer.begin(),transfer.end());
        for (Time id:transfer) {
            const auto& x=work.at(id);
            enter(t,id,x.bytes,x.weight);
        }
    }
};
}
