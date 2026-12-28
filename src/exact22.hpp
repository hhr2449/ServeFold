#pragma once
#include "ranks22.hpp"
#include <charconv>
#include <fstream>
#include <string>
#include <string_view>
#include <type_traits>

namespace sf22 {
struct Limits {
    using Ns = std::int64_t;
    Ns ttft, e2e, numerator, denominator;

    static Ns natural(std::string_view s) {
        Ns n;
        auto [p,ec] = std::from_chars(s.data(), s.data()+s.size(), n);
        if(ec!=std::errc{} || p!=s.data()+s.size() || n<0)
            throw std::invalid_argument("expected an unsigned integer in the int64 range");
        return n;
    }

    explicit Limits(char** args): ttft(natural(args[0])), e2e(natural(args[1])),
                                numerator(natural(args[2])), denominator(natural(args[3])) {
        if(!denominator) throw std::invalid_argument("TPOT denominator must be positive");
    }

    bool accepts(Ns first,Ns end,int d) const {
        return first<=ttft && end<=e2e &&
                (d==1 || __int128(end-first)*denominator <= __int128(d-1)*numerator);
    }
};

struct Exact : Limits {
    std::unique_ptr<Ranks> ranks;
    std::pair<Ns,Ns> p90;
    std::vector<Sample> table;
    std::string export_name;
    Ns start=INT64_MAX,stop=0;
    int good = 0, received = 0;

    Exact(int n,char** args,bool buffer,const char* filename,bool bounded,bool inplace):Limits(args),
        table(buffer?n:0),export_name(filename){
        if(!inplace)ranks=std::make_unique<Ranks>(n,bounded);
    }

    void add(int id, Ns sent, Ns first, Ns end, int d) {
        if(table.empty()){
            ranks->add(id,sent,first,end,d);
            good+=accepts(first-sent,end-sent,d);
            return;
        }
        if(unsigned(id)>=table.size()||table[id].length||d<1||d>524288||sent<0||first<sent||end<first)
            throw std::invalid_argument("invalid buffered completion");
        table[id]={first-sent,end-sent,d};
        if(!ranks){
            good+=accepts(first-sent,end-sent,d);
            ++received;
        }
        start=std::min(start,sent);
        stop=std::max(stop,end);
    }

    std::size_t bytes()const {return (ranks?ranks->bytes():0)+table.capacity()*sizeof(Sample);}

    // With summary output, the original completion order is no longer required.
    // Keep only the dense 20-byte records and reuse them for each projection.
    template<class Value>
    Ns project(std::ostream& out,std::size_t n,Value value){
        if(!n){
            out<<"[null,null,null,null]";
            return 0;
        }
        auto base=table.begin(),lo=base;
        auto less=[&](const Sample& a,const Sample& b){return value(a)<value(b);};
        Ns result=0;
        for(unsigned percentile:{50,90,95,99}){
            auto ith=base+(percentile*n-1)/100;
            if(ith>=lo){
                std::nth_element(lo,ith,base+n,less);
                lo=ith+1;
            }
            auto selected=value(*ith);
            if constexpr (std::is_integral_v<decltype(selected)>)
                if(percentile==90)result=selected;
            out<<(percentile==50?'[':',')<<selected;
        }
        out<<']';
        return result;
    }

    void in_place(std::ostream& out){
        if(std::size_t(received)!=table.size())throw std::invalid_argument("incomplete service result");
        out<<"{\"slo_good\":"<<good<<",\"ranks\":{\"ttft\":";
        p90.first=project(out,table.size(),[](Sample x){return x.ttft;});
        out<<",\"e2e\":";
        p90.second=project(out,table.size(),[](Sample x){return x.e2e;});
        out<<",\"tpot\":";
        auto stop_at=std::partition(table.begin(),table.end(),[](Sample x){return x.length>1;});
        auto samples=stop_at-table.begin();
        project(out,samples,[](Sample x){return Ratio{std::uint64_t(x.e2e-x.ttft),unsigned(x.length-1)};});
        out<<",\"tpot_samples\":"<<samples<<",\"first_send_ns\":"<<start
           <<",\"last_finish_ns\":"<<stop<<"},\"bytes\":0,\"table_bytes\":"<<bytes()
           <<",\"spill_bytes\":0,\"passes\":0}";
    }

    void write(std::ostream& out) {
        if(!ranks)return in_place(out);
        if(!table.empty()){
            int id=0;
            for(auto s:table){
                ranks->add(id++,0,s.ttft,s.e2e,s.length);
                good+=accepts(s.ttft,s.e2e,s.length);
            }
            ranks->set_span(start,stop);
            if(!export_name.empty()){
                std::ofstream data;
                data.exceptions(std::ios::badbit|std::ios::failbit);
                data.open(export_name,std::ios::binary);
                data.write(reinterpret_cast<const char*>(table.data()),table.size()*sizeof(Sample));
                data.close();
            }
        }
        out << "{\"slo_good\":" << good << ",\"ranks\":";
        ranks->write(out);
        p90=ranks->p90_after_write();
        out << ",\"bytes\":" << ranks->bytes() << ",\"table_bytes\":" << table.size()*sizeof(Sample)
            << ",\"spill_bytes\":" << ranks->spill_bytes() << ",\"passes\":" << ranks->passes() << '}';
    }
};

inline void recount(const char* path,int count,char** args,std::ostream& out){
    std::vector<Limits> limits;
    for(int i=0;i<count;++i)limits.emplace_back(args+4*i);
    std::vector<std::uint64_t> good(limits.size());
    std::uint64_t rows=0;
    std::ifstream file(path,std::ios::binary);
    if(!file)throw std::runtime_error("cannot open latency table");
    std::vector<Sample> chunk(32768);
    do {
        file.read(reinterpret_cast<char*>(chunk.data()),chunk.size()*sizeof(Sample));
        auto n=file.gcount();
        if(file.bad()||n%sizeof(Sample))throw std::runtime_error("damaged latency table");
        for(std::size_t i=0;i<n/sizeof(Sample);++i){
            auto s=chunk[i];
            if(s.ttft<0||s.e2e<s.ttft||s.length<1||s.length>524288)
                throw std::invalid_argument("invalid latency record");
            for(int k=0;k<count;++k)good[k]+=limits[k].accepts(s.ttft,s.e2e,s.length);
            ++rows;
        }
    }while(file);
    out<<"{\"rows\":"<<rows<<",\"good\":[";
    for(int k=0;k<count;++k)out<<(k?",":"")<<good[k];
    out<<"]}\n";
}
}
