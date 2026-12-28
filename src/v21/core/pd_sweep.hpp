#pragma once
#include <set>
// Included by pd_driver.hpp after PdSession. One native process and one
// unforced baseline for the entire ordered list of single interventions.
namespace sf21 {
class PdSweep {
    using Clock = std::chrono::steady_clock;
    using Key = std::pair<int,int>;
    using Path = std::filesystem::path;
    struct Snapshot {
        std::unique_ptr<PdSession> state;
        std::vector<std::pair<Path,std::uintmax_t>> lengths;
        std::int64_t flush_ns=0, clone_ns=0;
        int uses=0;
    };
    struct Point {
        Snapshot snap;
        int physical=-1;
        int worker=-1;
        Time at=-1;
        WidthEvidence width;
    };
    struct Action { Key key; int worker; std::string rule; };
    Options cfg;
    Path root;
    std::map<Key,Point> points;
    std::vector<Action> plan;
    Snapshot initial_;
    std::string baseline_;
    // A proved equivalent arm shares whole files, even after the cut. Emit
    // only the intervention metadata and the affected audit-table rows.
    void alias(const Point& point,const std::string& rule,const Path& dest,
               std::ofstream& ranges,int arm) {
        new_directory(dest);
        const auto tag=std::to_string(point.physical)+",";
        const bool placement=rule.empty();
        for (const auto& f:std::filesystem::directory_iterator(root/"base")) {
            const auto name=f.path().filename().string();
            const bool edit=placement ? name=="decisions.csv" || name=="dispatches.csv" : name=="drafts.csv";
            if (!edit) {
                ranges << arm << ',' << name << ',' << f.file_size() << '\n';
                if (!placement && name=="switches.csv") {
                    auto out=output(dest/name);
                    out << tag << point.at << ',' << point.width.original << ',' << rule << '\n';
                    out.close();
                }
                continue;
            }
            std::ifstream in(f.path());
            auto out=output(dest/name);
            std::string line;
            int changed=0;
            const auto from=placement ? std::string(",policy") : ","+point.width.original+",";
            const auto to=placement ? std::string(",override") : ","+rule+",";
            while (std::getline(in,line)) {
                if (line.starts_with(tag)) {
                    auto pos=line.find(from);
                    if (pos==std::string::npos) throw std::logic_error("unrecognized sweep evidence");
                    line.replace(pos,from.size(),to);
                    ++changed;
                }
                out << line << '\n';
            }
            if (!in.eof() || (placement && changed!=1))
                throw std::logic_error("incomplete sweep evidence");
            out.close();
        }
        std::cout << baseline_;
    }
    static auto ns(Clock::time_point start) {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    }
    template<class Flush>
    void capture(Snapshot& snap, const PdSession& live, Flush flush) {
        const auto start=Clock::now();
        flush();
        for (const auto& f:std::filesystem::directory_iterator(root/"base"))
            snap.lengths.emplace_back(f.path().filename(),f.file_size());
        std::sort(snap.lengths.begin(),snap.lengths.end());
        snap.flush_ns=ns(start);
        const auto mark=Clock::now();
        snap.state=std::make_unique<PdSession>(live,cfg);
        snap.clone_ns=ns(mark);
    }
    void prepare(const Snapshot& snap, const Path& dest, std::ofstream& ranges, int arm) {
        new_directory(dest);
        for (const auto& [name,size]:snap.lengths) {
            if (cfg.sweep_mode!="copy") {
                // Billing reopens optional streams only if they exist. Other
                // append streams create their own suffix on demand.
                if (name=="rounds.csv" || name=="verification.csv") output(dest/name).close();
                ranges << arm << ',' << name.string() << ',' << size << '\n';
                continue;
            }
            std::ifstream src(root/"base"/name,std::ios::binary);
            std::ofstream dst(dest/name,std::ios::binary);
            dst.exceptions(std::ios::badbit|std::ios::failbit);
            std::array<char,32768> buffer;
            for (auto left=size; left;) {
                const auto n=std::min<std::uintmax_t>(left,buffer.size());
                if (!src.read(buffer.data(),n)) throw std::runtime_error("short sweep prefix");
                dst.write(buffer.data(),n);
                left-=n;
            }
            dst.close();
        }
    }
public:
    explicit PdSweep(const Options& opt):cfg(opt),root(opt.out) {
        std::ifstream input(opt.sweep_plan);
        std::set<std::tuple<int,int,int,std::string>> seen;
        std::string line;
        while (std::getline(input,line)) {
            std::istringstream row(line);
            int id,attempt,p=-1;
            std::string action,rule;
            if (!(row>>id>>attempt>>action) || std::min(id,attempt)<0)
                throw std::invalid_argument("expected ID ATTEMPT TARGET_P or ID ATTEMPT width RULE");
            if (action=="width") {
                if (!(row>>rule) || !WidthPolicy::valid(rule))
                    throw std::invalid_argument("unknown width rule");
            } else p=number(action);
            if (!(row>>std::ws).eof() || !seen.emplace(id,attempt,p,rule).second)
                throw std::invalid_argument("extra field or duplicate sweep action");
            plan.push_back({{id,attempt},p,rule});
            points[{id,attempt}].snap.uses++;
            if (opt.sweep_mode=="reuse" && !rule.empty())
                points[{id,attempt}].width.mismatch.emplace(rule,-1);
        }
        if (!input.eof() || plan.empty()) throw std::invalid_argument("empty or unreadable sweep plan");
        initial_.uses=static_cast<int>(plan.size());
    }
    template<class Flush>
    void initial(const PdSession& live, Flush flush) {
        if (cfg.sweep_mode=="warm") capture(initial_,live,flush);
    }
    template<class Flush>
    void pending(int id,int attempt,int physical,Time t,PdSession& live,Flush flush) {
        auto it=points.find({id,attempt});
        if (it==points.end()) return;
        auto& point=it->second;
        if (point.physical!=-1) throw std::logic_error("repeated logical dispatch");
        point.physical=physical;
        point.at=t;
        if (!point.width.mismatch.empty()) live.flow->track(physical,point.width);
        if (cfg.sweep_mode!="cold" && cfg.sweep_mode!="warm") capture(point.snap,live,flush);
    }
    void baseline_result(const std::string& row) { baseline_=row; }
    void assigned(int id,int attempt,const Decision& choice) {
        if (cfg.sweep_mode!="reuse" || std::string_view(choice.action)!="policy") return;
        auto it=points.find({id,attempt});
        if (it!=points.end()) it->second.worker=choice.actual;
    }
    template<class Run>
    void run(Run launch) {
        new_directory(root);
        auto next=cfg;
        next.out=root/"base";
        const auto start=Clock::now();
        launch(next,this,nullptr);
        const auto base_ns=ns(start);
        auto stats=output(root/"sweep.csv");
        stats << "arm,id,attempt,target_p,dispatch_id,at_ns,base_ns,flush_ns,clone_ns,restore_ns,run_ns,rule\n";
        auto ranges=output(root/"ranges.csv");
        ranges << "arm,file,bytes\n";
        std::ofstream proof;
        if (cfg.sweep_mode=="reuse") {
            proof=output(root/"proof.csv");
            proof << "arm,dispatch_id,method,probes,first_mismatch_step\n";
        }
        int arm=0;
        for (const auto& [key,worker,rule]:plan) {
            auto& point=points.at(key);
            if (point.physical<0) throw std::invalid_argument("sweep target absent in baseline");
            next.out=root/std::to_string(++arm);
            next.route.target_id=rule.empty() ? key.first : -1;
            next.width_id=rule.empty() ? -1 : key.first;
            next.width_rule=rule;
            next.route.target_attempt=key.second;
            next.route.target_p=worker;
            auto& snap=cfg.sweep_mode=="warm" ? initial_:point.snap;
            auto before=Clock::now();
            std::unique_ptr<PdSession> seed;
            bool same=false;
            if (proof.is_open()) {
                const int mismatch=rule.empty() ? -1 : point.width.mismatch.at(rule);
                same=rule.empty() ? point.worker==worker : mismatch<0 && point.width.probes>0;
                proof << arm << ',' << point.physical << ','
                      << (same ? rule.empty() ? "same_assignment" : "same_proposals" : "simulated")
                      << ',' << (rule.empty() ? 0 : point.width.probes) << ',' << mismatch << '\n';
            }
            if (same) {
                alias(point,rule,next.out,ranges,arm);
                if (!--snap.uses) snap.state.reset();
            } else if (snap.state) {
                prepare(snap,next.out,ranges,arm);
                if (--snap.uses) seed=std::make_unique<PdSession>(*snap.state,next);
                else {
                    seed=std::move(snap.state);
                    seed->router.enable_override(next.route);
                }
            }
            const auto restore_ns=ns(before);
            before=Clock::now();
            if (!same) launch(next,nullptr,std::move(seed));
            stats << arm << ',' << key.first << ',' << key.second << ',' << worker << ','
                  << point.physical << ',' << point.at << ',' << (arm==1 ? base_ns:0) << ','
                  << snap.flush_ns << ',' << snap.clone_ns << ',' << restore_ns << ',' << ns(before) << ',' << rule << '\n';
            snap.flush_ns=snap.clone_ns=0;
        }
        ranges.close();
        stats.close();
        if (proof.is_open()) proof.close();
    }
};
} // namespace sf21
