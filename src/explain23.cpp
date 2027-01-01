// A closed four-cell study. No external assignments and no policy registration.
#include "kernel.hpp"
#include "online20.hpp"
#include "d23_link.hpp"
#include <set>
#include "j1_23.hpp"

namespace {
using Routes = vector<int>;
const Routes* recorded = nullptr;
int32_t replay(const SFRoute20* view) {
    return recorded->at(view->id);
}

Routes cell(const Input& input, sfj1::Config config, const filesystem::path& path,
            const Routes* fixed = nullptr) {
    if (!filesystem::create_directory(path)) throw invalid_argument("existing explanation cell");
    sfj1::Engine engine(input,config,path);
    if (fixed) {
        recorded = fixed;
        engine.router.callback = replay;
    }
    engine.run({});
    recorded = nullptr;
    Routes result;
    for (const auto& job : engine.jobs) result.push_back(job.worker);
    if (fixed && result != *fixed) throw logic_error("assignment mismatch");
    return result;
}
}

int main(int argc,char** argv) try {
    if (argc!=3) throw invalid_argument("explain23 input.kvt new-directory < J1 parameters");
    ios::sync_with_stdio(false);
    cin.exceptions(ios::failbit|ios::badbit);
    sfj1::Config c{};
    int cancels;
    cin >> c.n >> c.cap >> c.batch >> c.budget >> c.route >> c.override_id >> c.target
        >> c.page_bytes >> c.ns_per_page >> c.setup >> c.shared >> c.threshold >> c.estimate
        >> c.recycle >> cancels;
    if (c.n<2 || c.n>4 || c.cap<1 || c.batch<1 || c.budget<1 || c.threshold<1 ||
        c.ns_per_page<=0 || c.page_bytes<1 || c.setup<0 || c.estimate<0 || c.estimate>2 ||
        (c.route!=0 && c.route!=2 && c.route!=5) || c.override_id!=-1 || c.target!=-1 || cancels)
        throw invalid_argument("expected one J1 policy with transfer and no external actions");
    Input input(argv[1],true);
    if (!input.count() || !input.size.empty()) throw invalid_argument("external requests required");
    i64 last=0;
    for (const auto& r : input.rows) {
        if (r.ts<last || r.p<1 || r.d<1 || r.p>524288 || r.d>524288-r.p ||
            (c.recycle && int(r.path.size())>r.p/P))
            throw invalid_argument("invalid J1 request order, length or prefix");
        last=r.ts;
    }
    filesystem::path out=argv[2];
    if (!filesystem::create_directory(out)) throw invalid_argument("use a fresh results directory");
    auto disabled=c;
    disabled.ns_per_page=0;
    const auto before=cell(input,disabled,out/"off");
    const auto after=cell(input,c,out/"on");
    cell(input,c,out/"posthoc_off_routes_on_link",&before);
    cell(input,disabled,out/"posthoc_on_routes_off_link",&after);
    return 0;
} catch (const exception& e) {
    cerr << "explain23: " << e.what() << '\n';
    return 1;
}
