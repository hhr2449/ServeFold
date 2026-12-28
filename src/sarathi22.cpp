// Opt-in Sarathi scheduling contract on ServeFold's input, request state,
// arrivals and completion graph. Single pipeline stage, P16, no APC.
#include "kernel.hpp"
#include "sampling.hpp"
#include "sim.hpp"
static_assert(P==16);

struct Sarathi22 : Engine<> {
    enum Restart {Strict, Vidur, Preserve};
    Restart restart;
    // Current prefill boundary minus tokens already generated in this epoch.
    vector<int> prompt;
    int partial_restarts=0;
    i64 reclassified=0;
    vector<int> held, partial, issued, carry, victims;
    int used=0, left=0;
    i64 dt=0;
    // A waiting request reserves the entire current prefill. A decode must
    // see at least one free page, even if this token does not consume it.
    Sarathi22(const Input& input, Conf c,Restart mode):Engine<>(input,c),restart(mode),held(qs.size()) {
        for (const auto& r:input.rows) prompt.push_back(r.p);
    }
    bool decode(int id) const {
        auto& r=qs[id];
        return r.out && r.c==prompt[id]+r.out-1;
    }

    void preempt(int id) {
        auto& r=qs[id];
        if (!decode(id)) {
            if (restart==Strict)
                throw runtime_error("unsupported restart of incomplete prefill id="+to_string(id)+
                                    " step="+to_string(m.steps+1));
            ++partial_restarts;
            if (restart==Vidur) {
                reclassified+=prompt[id]+r.out-r.c;
                prompt[id]=r.c;
                r.out=0;
            }
        }
        used-=held[id];
        held[id]=0;
        m.end_lease(r);
        r.c=0;
        ++r.preempt;
        ++m.evict;
        victims.push_back(id);
        wait.push_front(id);
    }
    void issue(int id) {
        auto& r=qs[id];
        int k=min(left,prompt[id]+r.out-r.c);
        if (k==0) {carry.push_back(id);return;}
        int end=r.c+k;
        used+=max(0,pages(end)-held[id]);
        held[id]=max(held[id],pages(end));
        if (used>cfg.cap) throw logic_error("exceeded page capacity");
        dt+=40000LL*k+i64(k)*(2*end-k+1)/2;
        r.c=end; r.grant=k; r.computed+=k;
        left-=k;
        issued.push_back(id);
    }
    void plan() {
        left=cfg.budget; dt=5000000;
        issued.clear(); partial.clear(); carry.clear(); victims.clear();
        // Only the unvisited suffix is eligible for preemption.
        for (size_t i=0;i<live.size();++i) {
            int id=live[i];
            if (!decode(id)) {
                partial.push_back(id);
                continue;
            }
            if (used==cfg.cap) {
                int victim=live.back();
                live.pop_back();
                preempt(victim);
                if (victim==id) break;
            }
            issue(id);
        }
        for (int id:partial) issue(id);
        stable_sort(carry.begin(),carry.end(),[&](int a,int b){return qs[a].ts<qs[b].ts;});
        while (!wait.empty() && left && issued.size()+carry.size()<size_t(cfg.batch)) {
            int id=wait.front();
            auto& r=qs[id];
            int n=pages(prompt[id]+r.out);
            if (n>cfg.cap-used) break;
            wait.pop_front();
            if (r.admit<0) r.admit=m.now;
            ++m.admit;
            held[id]=n; used+=n;
            issue(id);
        }
        if (issued.empty()) throw runtime_error("no schedulable request");
    }
    void run() {
        while (true) {
            if (live.empty() && wait.empty()) {
                auto [at,id]=next();
                if (id<0) break;
                m.now=max(m.now,at);
            }
            drain();
            plan();
            ++m.steps;
            m.observe(issued.size()+carry.size(),cfg.cap-used);
            if (cfg.dump) {
                cout<<"S "<<m.steps<<' '<<m.now<<' '<<cfg.cap-used;
                for (int id:victims) cout<<" -"<<id;
                for (int id:issued) {
                    auto& r=qs[id];
                    cout<<' '<<id<<','<<r.grant<<','<<r.c<<','<<(r.c==r.grant?0:-1);
                }
            }
            m.now=time_after(m.now,dt);
            m.computed+=cfg.budget-left;
            live.swap(carry);
            for (int id:issued) {
                auto& r=qs[id];
                if (r.c==prompt[id]+r.out) {
                    if (r.first<0) r.first=m.now;
                    ++r.out;
                    ++m.generated;
                    if (prompt[id]+r.out==in.rows[id].p+target(id)) {
                        used-=held[id]; held[id]=0;
                        r.end=m.now; ++m.done;
                        m.end_lease(r);
                        complete(id);
                        continue;
                    }
                }
                live.push_back(id);
            }
            if (cfg.dump) cout<<" F "<<cfg.cap-used<<' '<<m.now<<'\n';
        }
        if (used || m.done!=i64(qs.size())) throw runtime_error("incomplete workload");
    }
};

int main(int argc,char** argv) try {
    if (argc!=8 && argc!=9) throw invalid_argument("sarathi22 INPUT OUTPUT.csv PAGES BATCH BUDGET LANES DUMP [vidur|preserve]");
    ios::sync_with_stdio(false);
    Conf c{1000000,stoi(argv[3]),stoi(argv[4]),stoi(argv[5]),0,1,1,stoi(argv[7])};
    c.lanes=stoi(argv[6]);
    if (c.cap<1 || c.batch<1 || c.batch>MaxBatch || c.budget<c.batch ||
        c.budget>65536 || c.lanes<1 || (c.dump!=0 && c.dump!=1)) throw invalid_argument("invalid limits");
    Input input(argv[1],false);
    auto mode=Sarathi22::Strict;
    if (argc==9) {
        string opt=argv[8];
        if (opt=="vidur") mode=Sarathi22::Vidur;
        else if (opt=="preserve") mode=Sarathi22::Preserve;
        else throw invalid_argument("unknown restart mode");
    }
    Sarathi22 sim(input,c,mode);
    sim.run();
    ofstream out;
    out.exceptions(ios::failbit|ios::badbit);
    out.open(argv[2]);
    out<<"id,send,admit,first,finish,hit,preempt,computed\n";
    for (auto& r:sim.qs)
        out<<r.id<<','<<r.ts<<','<<r.admit<<','<<r.first<<','<<r.end<<",0,"<<r.preempt<<','<<r.computed<<'\n';
    out.close();
    auto& m=sim.m;
    cerr<<"{\"steps\":"<<m.steps<<",\"preempt\":"<<m.evict<<",\"computed\":"<<m.computed
        <<",\"finish_ns\":"<<m.now<<",\"peak_pages\":"<<c.cap-m.min_free
        <<",\"done\":"<<m.done<<",\"partial_restarts\":"<<sim.partial_restarts
        <<",\"reclassified\":"<<sim.reclassified<<",\"sampled\":"<<m.generated<<"}\n";
} catch (const exception& e) {
    cerr<<e.what()<<'\n';
    return 2;
}
