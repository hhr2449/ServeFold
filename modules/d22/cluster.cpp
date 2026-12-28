// ServeFold D22. The SDK lowers model stages to a topological stream.
// A task index is a stable physical command serial within one arm.
#include "flow_link.hpp"
#include "online.hpp"
#include "pool.hpp"
#include <iostream>
#include <chrono>
#include <fstream>
#include <iomanip>
#include <set>
#include <string>
#include <tuple>
#include <filesystem>
using namespace std;
using T = int64_t;
using Slot = pair<T,int>;
using sf21::PdFlowNetwork;

void require(bool ok, const string& why) { if (!ok) throw runtime_error(why); }

struct Task {
    char op;                       // C compute, N network, A acquire, R release, M marker
    int job, device, group;
    T units, setup, slope, limit;
    vector<int> after, path;
    int parents=0, batch=-1;
    T ready=-1, start=-1, end=-1;
};
struct Job {
    T arrival, stop;
    int pending=0, active=0;
    bool cancelled=false;
    T finish=-1;
    set<int> leases;
};
struct Pool { T cap; int lender; T maxloan, used=0, debt=0; };
struct Lease { T local=0,loan=0; };
struct Plan {
    int page;
    vector<sf21::PdLink> links;
    vector<Pool> pools;
    vector<Job> jobs;
    vector<Task> tasks;
    explicit Plan(istream& in) {
        in.exceptions(ios::failbit | ios::badbit);
        int l,p,j,n;
        in >> page >> l >> p >> j >> n;
        require(l>0 && p>0 && j>0 && n>0, "empty plan");
        links.resize(l);
        for (auto& x:links) in >> x.setup_ns >> x.ns_per_page;
        pools.resize(p);
        for (auto& x:pools) {
            in >> x.cap >> x.lender >> x.maxloan;
            require(x.cap>=0 && x.lender>=-1 && x.lender<p && x.maxloan>=0 &&
                    (!x.maxloan || (x.lender>=0 && &pools[x.lender]!=&x)), "invalid loan");
        }
        jobs.resize(j);
        for (auto& x:jobs) {
            in >> x.arrival >> x.stop;
            require(x.arrival>=0 && (x.stop==-1 || x.stop>=x.arrival), "invalid job clock");
        }
        tasks.resize(n);
        for (int k=0;k<n;++k) {
            auto& x=tasks[k];
            int count,hops;
            in >> x.op >> x.job >> x.device >> x.group >> x.units >> x.setup >> x.slope >> x.limit >> count >> hops;
            require(count>=0 && hops>=0 && x.job>=0 && x.job<j, "invalid task");
            require(x.units>0 && x.setup>=0 && x.slope>=0 && x.limit>=x.units, "invalid work");
            if (x.op=='C') require(x.setup || x.slope, "zero compute");
            else if (x.op=='A') require(x.device>=0 && x.device<p, "invalid pool");
            else if (x.op=='R') require(x.device>=0 && x.device<k && tasks[x.device].op=='A' &&
                        tasks[x.device].job==x.job, "foreign lease");
            else require(x.op=='M' || (x.op=='N' && hops>0), "invalid task kind");
            x.parents=count;
            while (count--) {
                int prev; in >> prev;
                require(prev>=0 && prev<k && tasks[prev].job==x.job, "nonlocal dependency");
                tasks[prev].after.push_back(k);
            }
            x.path.resize(hops);
            for (int& link:x.path) in >> link;
            ++jobs[x.job].pending;
        }
        for (auto& x:jobs) require(x.pending,"empty job");
    }
};

struct Trace {
    filesystem::path root;
    ofstream tasks, jobs, slices, leases, pages;
    explicit Trace(filesystem::path dir,bool audit=false,Trace* prefix=nullptr) : root(dir) {
        require(filesystem::create_directory(dir),"new arm directory required");
        auto open=[&](ofstream& f,string name,const char* header){
            f.exceptions(ios::badbit|ios::failbit);
            if (prefix) filesystem::copy_file(prefix->root/name,dir/name);
            f.open(dir/name,ios::app);
            if (!prefix) f<<header<<'\n';
            f<<setprecision(18);
        };
        if (prefix) {
            prefix->tasks.flush(); prefix->jobs.flush(); prefix->slices.flush(); prefix->leases.flush();
            if (audit) prefix->pages.flush();
        }
        open(tasks,"tasks.csv","serial,job,ready_ns,start_ns,end_ns,batch");
        open(jobs,"jobs.csv","job,cancelled,end_ns");
        open(slices,"slices.csv","serial,hop,link,start_ns,end_ns,weight,total_weight,served_bytes,remaining_bytes");
        open(leases,"leases.csv","time_ns,event,serial,job,pool,local,loan,used,debt");
        if (audit) open(pages,"pages.csv","time_ns,event,serial,job,pool,bank,slot,generation");
    }
    void close() {
        tasks.close(); jobs.close(); slices.close(); leases.close();
        if (pages.is_open()) pages.close();
    }
};

// Sparse physical addresses. Only touched slots allocate metadata.
struct Bank {
    vector<T> epoch;
    set<T> vacant;
    pair<T,T> take(T cap) {
        T slot=epoch.size();
        if (vacant.empty()) {
            require(slot<cap,"physical allocation exceeds bank");
            epoch.push_back(0);
        } else {
            slot=*vacant.begin();
            vacant.erase(vacant.begin());
        }
        return {slot,++epoch[slot]};
    }
    void give(T slot,T version) {
        require(epoch.at(slot)==version && vacant.insert(slot).second,"stale page release");
    }
};

class Engine {
    Plan s;
    PdFlowNetwork net;
    set<Slot> ready, completions, arrivals, stops;
    map<int,set<Slot>> compute;
    map<int,set<Slot>> single;
    set<int> busy;
    map<int,Lease> held;
    map<int,Bank> banks;
    map<int,vector<tuple<int,T,T>>> pages;
    int left, batch=0;
    T now=0;
    void enqueue(int k) {
        auto& x=s.tasks[k];
        x.ready=now;
        if (x.op=='A' && x.units==1 && single.contains(x.device)) single.at(x.device).emplace(now,k);
        else (x.op=='C' ? compute[x.device] : ready).emplace(now,k);
    }
    void account(int k, Lease a, int sign, Trace& out) {
        auto& x=s.tasks[k];
        auto& pool=s.pools[x.device];
        pool.used+=sign*a.local;
        pool.debt+=sign*a.loan;
        if (a.loan) s.pools.at(pool.lender).used+=sign*a.loan;
        if (out.pages.is_open()) {
            auto& addresses=pages[k];
            auto reserve=[&](int bank,T count) {
                for (T i=0;i<count;++i) {
                    auto [slot,generation]=banks[bank].take(s.pools[bank].cap);
                    addresses.emplace_back(bank,slot,generation);
                }
            };
            if (sign>0) {
                reserve(x.device,a.local);
                reserve(pool.lender,a.loan);
            }
            require(T(addresses.size())==a.local+a.loan,"page count mismatch");
            for (auto [bank,slot,generation]:addresses) {
                if (sign<0) banks.at(bank).give(slot,generation);
                out.pages<<now<<','<<(sign>0?"hold":"release")<<','<<k<<','<<x.job<<','<<x.device
                         <<','<<bank<<','<<slot<<','<<generation<<'\n';
            }
            if (sign<0) pages.erase(k);
        }
        out.leases<<now<<','<<(sign>0?"hold":"release")<<','<<k<<','<<x.job<<','<<x.device<<','
                  <<a.local<<','<<a.loan<<','<<pool.used<<','<<pool.debt<<'\n';
    }
    bool acquire(int k, Trace& out) {
        auto& x=s.tasks[k];
        auto& pool=s.pools[x.device];
        T local=min(x.units,pool.cap-pool.used);
        T loan=x.units-local;
        if (loan>pool.maxloan-pool.debt) return false;
        if (loan) {
            const auto& src=s.pools.at(pool.lender);
            if (loan>src.cap-src.used) return false;
        }
        Lease lease{local,loan};
        held.emplace(k,lease);
        s.jobs[x.job].leases.insert(k);
        account(k,lease,1,out);
        return true;
    }
    void release(int k, Trace& out) {
        auto a=held.at(k);
        account(k,a,-1,out);
        held.erase(k);
        s.jobs[s.tasks[k].job].leases.erase(k);
    }
    void finish(int j,Trace& out) {
        auto& job=s.jobs[j];
        if (job.active || (!job.cancelled && job.pending)) return;
        if (job.cancelled) while (!job.leases.empty()) release(*job.leases.begin(),out);
        require(job.leases.empty() && job.finish<0,"dangling lease or double finish");
        job.finish=now;
        --left;
    }
    void retire(int k,Trace& out) {
        auto& x=s.tasks[k];
        auto& job=s.jobs[x.job];
        if (x.op=='C') busy.erase(x.device);
        if (x.op=='C' || x.op=='N') --job.active;
        --job.pending;
        x.end=now;
        if (!job.cancelled) for (int i:x.after) if (!--s.tasks[i].parents) enqueue(i);
        finish(x.job,out);
    }
    void start_compute(int k) {
        auto& first=s.tasks[k];
        busy.insert(first.device);
        auto& queue=compute.at(first.device);
        queue.erase(queue.begin());
        vector<int> members{k};
        T work=first.units;
        // Batch only consecutive compatible grants on this device.
        if (work<first.limit) for (auto [_,i]:queue) {
            auto& x=s.tasks[i];
            if (x.group!=first.group || x.units>first.limit-work) break;
            members.push_back(i);
            work+=x.units;
            if (work==first.limit) break;
        }
        require(first.setup<=INT64_MAX-now && first.slope<=(INT64_MAX-now-first.setup)/work,
                "compute time overflow");
        T due=now+first.setup+first.slope*work;
        for (int i:members) {
            auto& x=s.tasks[i];
            if (i!=k) queue.erase({x.ready,i});
            x.start=now;
            x.batch=batch;
            ++s.jobs[x.job].active;
            completions.emplace(due,i);
        }
        ++batch;
    }
    void schedule(Trace& out) {
        // Exhaust immediate release / acquire / publication before selecting a batch.
        bool changed=true;
        while (changed) {
            changed=false;
            // Only the oldest one-unit waiter can take a free isolated slot.
            for (auto& [pool,q]:single)
                if (!q.empty() && !s.pools[pool].used) ready.insert(q.extract(q.begin()));
            for (auto it=ready.begin();it!=ready.end();) {
                int k=it->second;
                auto& x=s.tasks[k];
                if (x.op=='A' && !acquire(k,out)) { ++it; continue; }
                it=ready.erase(it);
                x.start=now;
                if (x.op=='N') {
                    net.send(k,x.path,x.units);
                    ++s.jobs[x.job].active;
                } else {
                    if (x.op=='R') release(x.device,out);
                    retire(k,out);
                    changed=true;
                }
            }
        }
        vector<Slot> launch;
        for (auto& [device,queue]:compute)
            if (!queue.empty() && !busy.count(device)) launch.push_back(*queue.begin());
        sort(launch.begin(),launch.end());
        for (auto [_,k]:launch) start_compute(k);
    }
public:
    explicit Engine(Plan plan, bool fifo) : s(move(plan)),
        net(s.links,s.page,fifo?sf21::PdSharing::ReadyFIFO:sf21::PdSharing::Weighted),left(s.jobs.size()) {
        for (int i=0;i<int(s.pools.size());++i)
            if (s.pools[i].cap==1 && !s.pools[i].maxloan) single.try_emplace(i);
        for (auto& p:s.pools) if (p.maxloan) single.erase(p.lender);
        for (int k=0;k<int(s.tasks.size());++k) if (!s.tasks[k].parents)
            arrivals.emplace(s.jobs[s.tasks[k].job].arrival,k);
        for (int j=0;j<left;++j) if (s.jobs[j].stop>=0) stops.emplace(s.jobs[j].stop,j);
    }
    void rebind(const Plan& alt,T cut) {
        require(alt.page==s.page && alt.links.size()==s.links.size() && alt.pools.size()==s.pools.size()
                && alt.jobs.size()==s.jobs.size() && alt.tasks.size()==s.tasks.size(),"fork shape");
        for (size_t i=0;i<s.links.size();++i) {
            auto a=s.links[i],b=alt.links[i];
            require(a.setup_ns==b.setup_ns && a.ns_per_page==b.ns_per_page,"fork link price");
        }
        for (size_t i=0;i<s.pools.size();++i) {
            auto a=s.pools[i],b=alt.pools[i];
            require(a.cap==b.cap && a.lender==b.lender && a.maxloan==b.maxloan,"fork inventory");
        }
        for (size_t i=0;i<s.jobs.size();++i)
            require(s.jobs[i].arrival==alt.jobs[i].arrival && s.jobs[i].stop==alt.jobs[i].stop,"fork clock");
        for (size_t i=0;i<s.tasks.size();++i) {
            auto& a=s.tasks[i];
            auto& b=alt.tasks[i];
            require(a.job==b.job && a.op==b.op && a.units==b.units && a.group==b.group && a.after==b.after
                    && (a.op!='R' || a.device==b.device),"fork dependencies");
            if (s.jobs[a.job].arrival<cut) {
                require(a.device==b.device && a.setup==b.setup && a.slope==b.slope &&
                        a.limit==b.limit && a.path==b.path,"fork rewrites prefix");
            } else a=b;
        }
    }
    void run(Trace& out,int target=-1,vector<pair<string,string>> branches={}) {
        T cut=target<0 ? -1 : s.jobs.at(target).arrival;
        if (target>=0) for (int j=0;j<target;++j)
            require(s.jobs[j].arrival!=cut,"fork requires first dispatch at timestamp");
        while (left) {
            T next=net.next_ns();
            for (auto* q:{&arrivals,&completions,&stops})
                if (!q->empty() && (next<0 || q->begin()->first<next)) next=q->begin()->first;
            if (next<0) {
                auto blocked=ready;
                for (auto& [pool,q]:single) blocked.insert(q.begin(),q.end());
                require(!blocked.empty(),"unreachable pending task");
                ofstream diagnostic;
                diagnostic.exceptions(ios::badbit|ios::failbit);
                diagnostic.open(out.root/"blocked.csv");
                diagnostic<<"time_ns,serial,job,ready_ns,pool,units,available,lender,loan_available\n";
                for (auto [when,k]:blocked) {
                    auto& x=s.tasks[k];
                    auto& p=s.pools.at(x.device);
                    T extra=0;
                    if (p.maxloan) {
                        auto& src=s.pools.at(p.lender);
                        extra=min(p.maxloan-p.debt,src.cap-src.used);
                    }
                    diagnostic<<now<<','<<k<<','<<x.job<<','<<when<<','<<x.device<<','<<x.units<<','
                              <<p.cap-p.used<<','<<p.lender<<','<<extra<<'\n';
                }
                diagnostic.close();
                throw logic_error("capacity deadlock at "+to_string(now)+" ns, blocked serial "+
                                  to_string(blocked.begin()->second));
            }
            now=next;
            auto frame=net.advance(now);
            for (auto& r:frame.slices)
                out.slices<<r.serial<<','<<r.ordinal<<','<<r.link<<','<<r.start_ns<<','<<r.end_ns<<','
                          <<r.weight<<','<<r.total_weight<<','<<r.served_bytes<<','<<r.remaining_bytes<<'\n';
            auto consume=[&](auto& q,auto action) {
                while (!q.empty() && q.begin()->first==now) {
                    int i=q.begin()->second;
                    q.erase(q.begin());
                    action(i);
                }
            };
            consume(completions,[&](int k){ retire(k,out); });
            for (auto k:frame.done) retire(int(k),out);
            if (cut==now) {
                ofstream state;
                state.exceptions(ios::failbit|ios::badbit);
                state.open(out.root/"cut.csv");
                state<<"time_ns,target,inflight,leases,pool,used,debt\n";
                for (size_t i=0;i<s.pools.size();++i)
                    state<<now<<','<<target<<','<<net.size()<<','<<held.size()<<','<<i<<','
                         <<s.pools[i].used<<','<<s.pools[i].debt<<'\n';
                state.close();
                for (auto& [graph,dest]:branches) {
                    ifstream file(graph);
                    Engine sibling=*this;
                    sibling.rebind(Plan(file),cut);
                    Trace log(dest,out.pages.is_open(),&out);
                    sibling.run(log);
                    log.close();
                }
                cut=-1;
            }
            consume(arrivals,[&](int k){ enqueue(k); });
            consume(stops,[&](int j){
                auto& job=s.jobs[j];
                if (job.finish>=0) return;
                job.cancelled=true;
                auto belongs=[&](Slot entry){return s.tasks[entry.second].job==j;};
                erase_if(ready,belongs);
                for (auto& [device,q]:compute) erase_if(q,belongs);
                for (auto& [pool,q]:single) erase_if(q,belongs);
                finish(j,out);
            });
            schedule(out);
        }
        require(held.empty() && net.empty() && ready.empty() && busy.empty() &&
                completions.empty() && arrivals.empty(), "not drained");
        for (auto& p:s.pools) require(!p.used && !p.debt,"pool imbalance");
        require(pages.empty(),"pages retained");
        for (auto& [i,bank]:banks) require(bank.epoch.size()==bank.vacant.size(),"lost page");
        for (auto& [device,q]:compute) require(q.empty(),"pending compute");
        for (auto& [pool,q]:single) require(q.empty(),"pending one-slot lease");
        for (int k=0;k<int(s.tasks.size());++k) {
            auto& x=s.tasks[k];
            out.tasks<<k<<','<<x.job<<','<<x.ready<<','<<x.start<<','<<x.end<<','<<x.batch<<'\n';
        }
        for (int j=0;j<int(s.jobs.size());++j)
            out.jobs<<j<<','<<s.jobs[j].cancelled<<','<<s.jobs[j].finish<<'\n';
    }
};

int main(int argc,char** argv) {
    try {
        if (argc>=5 && string(argv[1])=="--pool-many") {
            require((argc-2)%3==0,"need PLAN DIR MODE triples");
            for (int i=2;i<argc;i+=3) {
                using namespace chrono;
                auto start=steady_clock::now();
                ifstream file(argv[i]);
                live22::Pool pool(file,argv[i+1],argv[i+2]);
                auto prepared=steady_clock::now();
                pool.run();
                auto end=steady_clock::now();
                cout<<argv[i+1]<<','<<duration_cast<nanoseconds>(prepared-start).count()
                    <<','<<duration_cast<nanoseconds>(end-prepared).count()<<'\n';
            }
            return 0;
        }
        if (argc==5 && string(argv[1])=="--pool") {
            ifstream file(argv[2]);
            live22::Pool(file,argv[3],argv[4]).run();
            return 0;
        }
        if (argc>=5 && string(argv[1])=="--live") {
            ifstream file(argv[2]);
            live22::Engine(file,argv[4],live22::resident_option(argc,argv)).run(argv[3]);
            return 0;
        }
        require(argc>=4,"cluster22 PLAN OUT weighted|fifo [--pages] [--fork JOB PLAN OUT ...]");
        string mode=argv[3];
        require(mode=="weighted" || mode=="fifo","unknown service");
        ifstream in(argv[1]);
        Engine engine(Plan(in),mode=="fifo");
        int pos=4,target=-1;
        bool audit=pos<argc && string(argv[pos])=="--pages";
        if (audit) ++pos;
        vector<pair<string,string>> branches;
        if (pos<argc) {
            require(string(argv[pos])=="--fork" && argc-pos>=4 && (argc-pos)%2==0,"invalid fork");
            target=stoi(argv[pos+1]);
            require(target>=0,"invalid dispatch");
            for (pos+=2;pos<argc;pos+=2) branches.emplace_back(argv[pos],argv[pos+1]);
        }
        Trace out(argv[2],audit);
        engine.run(out,target,branches);
        out.close();
        return 0;
    } catch (const exception& e) {
        cerr<<"cluster22: "<<e.what()<<'\n';
        return 1;
    }
}
