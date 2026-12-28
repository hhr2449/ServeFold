#pragma once
// Qwen3-32B-FP8, H200 SXM, vLLM 0.34.0, TP2, BF16 KV.
// Original C++ implementation of the AISim 0.15.0 default FPM latency rules.
// See README.md for source identities, restrictions, and exact arithmetic order.
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#ifdef __FAST_MATH__
#error "Native22 requires IEEE binary64 semantics"
#endif

class Native22 {
    static double log_coord(int x) {return std::log2(std::max(1e-12,double(x)));}
    struct Point {
        int x;
        double ms;
    };
    struct Curve {
        int batch, past;
        std::vector<Point> points;
        double lb=log_coord(batch), lk=log_coord(past);
        bool covers(int x) const {
            return points.front().x <= x && x <= points.back().x;
        }
        // Find exact vertices before evaluating the open interval.
        double at(int x) const {
            auto hi = std::lower_bound(points.begin(), points.end(), x,
                [](const Point& p, int q){return p.x < q;});
            if (hi->x == x) return hi->ms;
            const auto& lo = hi[-1];
            const double w = double(x - lo.x) / double(hi->x - lo.x);
            return lo.ms + (hi->ms - lo.ms) * w;
        }
        double floor_ms() const {return points.front().ms;}
    };
    struct Rows {
        int lo=-1, hi=-1;
        double weight=0;
    };
    std::array<Rows,257> bracket{};
    std::vector<Curve> p_sites,d_sites;

    static int route(int np) {return std::min(np,4);}
    // Return only covered rows. At a ragged edge the paired baseline must
    // use exactly the same surviving row as the full decode price.
    Rows rows(int n, int kv) const {
        auto r = bracket[n];
        if (d_sites[r.lo].covers(kv)) {
            if (r.lo != r.hi && !d_sites[r.hi].covers(kv)) r.hi=r.lo;
        } else if (r.lo != r.hi && d_sites[r.hi].covers(kv)) r.lo=r.hi;
        else return {};
        return r;
    }
    bool own_prefill(int b, int tokens, int kv, double& ms) const {
        auto it=std::lower_bound(p_sites.begin(),p_sites.end(),std::pair{b,kv},
            [](const Curve& c, auto site){return std::pair{c.batch,c.past}<site;});
        if (it==p_sites.end() || it->batch!=b || it->past!=kv || !it->covers(tokens)) return false;
        ms=it->at(tokens);
        return true;
    }
    void read(const std::string& path) {
        static_assert(std::endian::native==std::endian::little);
        static_assert(sizeof(double)==8 && std::numeric_limits<double>::is_iec559);
        // export22.py authenticates the parquet, metadata, config and binary
        // by SHA-256. Check for wrong or damaged local files on every load.
        std::array<unsigned char,3227*20> bytes;
        std::ifstream f(path,std::ios::binary);
        if (!f.read(reinterpret_cast<char*>(bytes.data()),bytes.size()) || f.peek()!=std::char_traits<char>::eof())
            throw std::invalid_argument("invalid Native22 table size");
        std::uint64_t check=14695981039346656037ULL;
        for (auto c:bytes) check=(check^c)*1099511628211ULL;
        if (check!=0xf1b9254977d2ec11ULL) throw std::invalid_argument("wrong Native22 table");

        std::map<std::pair<int,int>,std::vector<Point>> pc;
        std::map<int,std::vector<Point>> dc;
        for (std::size_t i=0;i<bytes.size();i+=20) {
            std::int32_t q[3];
            double price;
            std::memcpy(q,bytes.data()+i,12);
            std::memcpy(&price,bytes.data()+i+12,8);
            if (q[1]) pc[{q[0],q[2]}].push_back({q[1],price});
            else dc[q[0]].push_back({q[2],price});
        }
        for (auto& [s,v]:pc) p_sites.push_back({s.first,s.second,std::move(v)});
        for (auto& [b,v]:dc) d_sites.push_back({b,0,std::move(v)});
        // On this pinned lattice each gap has n-1 at its lower endpoint n
        // and m+1 at its upper endpoint m, except for the last row at 256.
        for (int b=1,j=0;b<=256;++b) {
            while (d_sites[j].batch<b) ++j;
            if (b==d_sites[j].batch) bracket[b]={j,j,0};
            else {
                int lo=d_sites[j-1].batch,hi=d_sites[j].batch;
                bracket[b]={j-1,j,double(b-lo)/double(hi-lo)};
            }
        }
    }
    // Fixed published H200 TP2 engine specification, operation order 0..13.
    // All dimensions except fractional sequence and prefix lengths are integers.
    static double roofline(int np, int t, int kv, bool prefilling) {
        const double b=np;
        const double x=prefilling ? t : b;
        const double s=std::max((prefilling ? t : kv)/b,1.);
        constexpr double bf=989e12, fp8=1978e12;
        auto mem=[](double bytes){return bytes / 4800e9 * 1000.;};
        auto gemm=[&](double m,double n,double k,bool logits=false) {
            double compute=2.*m*n*k/(logits ? bf : fp8)*1000.;
            double bytes=(logits ? 2. : 1.)*(m*n+m*k+n*k);
            return std::max(compute,mem(bytes));
        };
        double norm=2.*mem(8192.)+2.*mem(1024.);
        double attention;
        if (prefilling) {
            const double prefix=kv/b;
            const double full=s+prefix;
            double ops=2.*b*(full*full-prefix*prefix)*32.*128.*2./2.;
            double bytes=2.*b*(32.*s*128.+32.*s*128.)+2.*b*(2.*4.*full*128.);
            double extra=norm*2.;
            extra+=2.*mem(8192.+1024.);
            extra+=mem(1024.)+mem(1024.);
            attention=std::max(ops/bf*1000.,mem(bytes))+extra*1.1;
        } else {
            double ops=2.*b*32.*128.*2.*(s-1.);
            double bytes=b*(32.*128.*2.+2.*4.*(s-1.)*128.*2.+32.*128.*2.);
            attention=std::max(ops/bf*1000.,mem(bytes))+norm*2.*1.1;
        }
        double allreduce=2.*(x*5120.)*2./2./450e9*1000.;
        double sum=mem(x*5120.*2.);
        sum+=mem(40960.*x)*64.;
        sum+=gemm(x,5120.,5120.)*64.;
        sum+=attention*64.;
        sum+=gemm(x,5120.,4096.)*64.;
        sum+=mem(40960.*x)*64.;
        sum+=gemm(x,25600.,5120.)*64.;
        sum+=mem(76800.*x)*64.;
        sum+=gemm(x,5120.,12800.)*64.;
        sum+=gemm(b,75968.,5120.,true);
        sum+=allreduce;
        sum+=allreduce*64.;
        sum+=allreduce*64.;
        return sum; // PP=1, final P2P contribution is zero.
    }

    // Up to four sites, nearest first. All sites are visited in ascending
    // (batch, KV) order, so insertion after ties is a stable tie break.
    struct Nearest {
        struct Entry {double distance; const Curve* site;};
        Entry items[4];
        int count=0;
        void add(const Curve& site, double distance) {
            int i=count;
            while (i>0 && distance<items[i-1].distance) {
                if (i<4) items[i]=items[i-1];
                --i;
            }
            if (i<4) items[i]={distance,&site};
            if (count<4) ++count;
        }
    };

    // At least one eligible curve covers every in-domain coordinate in the
    // pinned file. Prefill site (1,0) spans 1..8192. Decode curves overlap at
    // 512..40958 and their union spans 2..872927. No boundary hold is needed.
    static double transfer(const std::vector<Curve>& sites, int b, int q,
                           int past, bool pre) {
        const double lb=log_coord(b), lk=log_coord(past);
        int min_b=257,max_b=0,min_k=163585,max_k=0;
        Nearest best;
        for (const auto& c:sites) {
            if (!c.covers(q)) continue;
            min_b=std::min(min_b,c.batch);
            max_b=std::max(max_b,c.batch);
            min_k=std::min(min_k,c.past);
            max_k=std::max(max_k,c.past);
            double db=c.lb-lb, dk=c.lk-lk;
            double distance=std::sqrt(db*db+dk*dk);
            if (distance<=2. || (pre && std::abs(c.past-past)<=32 && std::abs(db)<=2.))
                best.add(c,distance);
        }
        if (!best.count) {
            // The scale-up exception applies to exactly one overflowing axis.
            bool b_hi=b>max_b, k_hi=past>max_k;
            if (b>=min_b && past>=min_k && b_hi!=k_hi) {
                for (const auto& c:sites) {
                    if (!c.covers(q)) continue;
                    double db=c.lb-lb, dk=c.lk-lk;
                    if (std::abs(b_hi ? dk : db)<=2.)
                        best.add(c,std::sqrt(db*db+dk*dk));
                }
            }
            if (!best.count) throw std::out_of_range("no FPM neighbour within domain");
        }
        auto sol=[&](int n,int k){return roofline(n,pre?q:0,pre?k:q,pre);};
        double weights=0.,util=0.;
        for (int i=0;i<best.count;++i) {
            auto [d,site]=best.items[i];
            double weight=1./(d*d+1e-12);
            util+=weight*(sol(site->batch,site->past)/site->at(q));
            weights+=weight;
        }
        return sol(b,past)/(util/weights);
    }
public:
    explicit Native22(const std::string& path) {read(path);}
    // Fast subset for an SDK-backed hybrid. False means ask the published
    // SDK; it can either transfer through SOL or reject this shape.
    bool try_prefill(int np, int p, int pkv, double& result) const {
        if (np<=0 || p<=0 || p>8192 || pkv<0 || pkv>163584) return false;
        if (np>4 && pkv>=2*p) return false;
        return own_prefill(route(np),p,pkv,result);
    }
    bool try_decode(int nd, int dkv, double& full, double& baseline) const {
        if (nd<=0 || nd>256 || dkv<2 || dkv>872927) return false;
        auto r=rows(nd,dkv);
        if (r.lo<0) return false;
        const auto& lo=d_sites[r.lo];
        full=lo.at(dkv);
        baseline=lo.floor_ms();
        if (r.lo!=r.hi) {
            const auto& hi=d_sites[r.hi];
            full+=(hi.at(dkv)-full)*r.weight;
            baseline+=(hi.floor_ms()-baseline)*r.weight;
        }
        return true;
    }

    // Complete default-SOL path. Public queries take the per-pass totals
    // after clipping D KV, before converting the complete pass to ns.
    double prefill(int np,int p,int pkv) const {
        if (np<=0 || p<=0 || p>8192 || pkv<0 || pkv>163584)
            throw std::out_of_range("prefill outside H200 TP2 FPM domain");
        int b=route(np);
        double scale=1.;
        if (np!=b && pkv>=2*p)
            scale=std::min(roofline(np,p,pkv,true)/roofline(b,p,pkv,true),1.);
        double cost;
        if (!own_prefill(b,p,pkv,cost)) cost=transfer(p_sites,b,p,pkv,true);
        return cost*scale;
    }
    std::pair<double,double> decode_with_baseline(int nd,int dkv) const {
        double full,baseline;
        if (try_decode(nd,dkv,full,baseline)) return {full,baseline};
        if (nd<=0 || nd>256 || dkv<2 || dkv>872927 || bracket[nd].lo!=bracket[nd].hi)
            throw std::out_of_range("decode outside H200 TP2 FPM domain or capture bracket");
        return {transfer(d_sites,nd,dkv,0,false),d_sites[bracket[nd].lo].floor_ms()};
    }
    double decode(int nd,int dkv) const {
        return decode_with_baseline(nd,dkv).first;
    }
    double marginal(int nd,int dkv) const {
        auto [full,baseline]=decode_with_baseline(nd,dkv);
        return std::max(0.,full-baseline);
    }
    double ms(int np,int p,int pkv,int nd,int dkv) const {
        if ((!np && (p || pkv)) || (!nd && dkv))
            throw std::invalid_argument("tokens without requests");
        if (!np) return nd ? decode(nd,dkv) : 0.;
        double total=prefill(np,p,pkv);
        if (nd) total+=marginal(nd,dkv);
        return total;
    }
};
