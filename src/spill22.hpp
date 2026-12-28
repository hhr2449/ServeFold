#pragma once
#include <algorithm>
#include <array>
#include <bit>
#include <cstdio>
#include <cstdint>
#include <memory>
#include <numeric>
#include <ostream>
#include <stdexcept>
#include <vector>

namespace sf22 {

struct __attribute__((packed)) Ratio {
    std::uint64_t ns;
    std::uint32_t den;
    bool operator<(Ratio b) const {
        return __uint128_t(ns)*b.den < __uint128_t(b.ns)*den;
    }
    friend std::ostream& operator<<(std::ostream& out, Ratio v) {
        auto g = std::gcd(v.ns,v.den);
        return out << '[' << v.ns/g << ',' << v.den/g << ']';
    }
};

struct __attribute__((packed)) Sample {
    std::int64_t ttft,e2e;
    std::int32_t length;
};
static_assert(sizeof(Ratio)==12 && sizeof(Sample)==20);

namespace bounded22 {
using Key = __uint128_t;
using Count = std::uint32_t;
constexpr unsigned FractionBits = 38;
constexpr Count Limit = 131072;

// Find the bin holding an ascending zero-based rank and localize it to that bin.
template<class Counts>
unsigned locate(const Counts& counts,Count& k) {
    for(unsigned i=0;i<counts.size();++i){
        if(k<counts[i])return i;
        k-=counts[i];
    }
    throw std::logic_error("missing order statistic");
}

// Each target is an exact interval [lo, lo + 2^bits) of fixed-point codes.
// Two different ratios differ by at least 1/(den1*den2) > 2^-38.
// Thus equal codes imply equal ratios even in the final one-code interval.
struct Target {
    Key lo=0,first_code=0,difference=0;
    unsigned bits=0,shift=0;
    Count count=0,k=0,seen=0;
    Ratio result{};
    std::array<Count,1024> next{};
    std::vector<Ratio> candidates;

    void begin(Count size){
        count=size;
        seen=0;
        difference=0;
        if(count<=Limit)candidates.reserve(count);
        else {
            shift=bits>10 ? bits-10 : 0;
            next.fill(0);
        }
    }
    void take(Ratio x, Key code){
        // Unsigned subtraction also excludes code < lo.
        if((code-lo)>>bits)return;
        if(count<=Limit)candidates.push_back(x);
        else {
            if(!seen){result=x;first_code=code;}
            difference|=first_code^code;
            ++next[unsigned((code-lo)>>shift)];
        }
        ++seen;
    }
    bool finish(){
        if(seen!=count)throw std::logic_error("rank bin changed while reading");
        if(count<=Limit){
            auto it=candidates.begin()+k;
            std::nth_element(candidates.begin(),it,candidates.end());
            result=*it;
            return true;
        }
        if(!difference)return true;
        unsigned index=locate(next,k);
        if(next[index]==count){
            // All values share this digit. Jump directly to their first differing bit.
            auto high=std::uint64_t(difference>>64);
            bits=high ? 64+std::bit_width(high) : std::bit_width(std::uint64_t(difference));
            lo=(first_code>>bits)<<bits;
        }else{
            lo+=Key(index)<<shift;
            bits=shift;
        }
        begin(next[index]);
        return false;
    }
};

struct Series {
    // Exact integer bins 0..1023, then 512 equal-width bins per power of two.
    static unsigned bucket(std::uint64_t n){
        unsigned shift=std::max(10,int(std::bit_width(n)))-10;
        return (shift<<9)+unsigned(n>>shift);
    }
    std::array<Count,32768> histogram{};
    std::array<unsigned char,32768> wanted{};
    std::array<Target,4> ranks;
    std::array<unsigned,4> bins{};
    Count total=0;
    unsigned active=0;

    void add(Ratio v){++histogram[bucket(v.den==1 ? v.ns : v.ns/v.den)]; ++total;}
    void prepare(){
        if(!total)return;
        unsigned i=0;
        for(std::uint64_t p:{50,90,95,99}){
            auto& t=ranks[i];
            t.k=(p*total-1)/100;
            unsigned b=locate(histogram,t.k);
            unsigned shift=b<1024 ? 0 : (b>>9)-1;
            t.bits=shift+FractionBits;
            t.lo=Key(b-(shift<<9))<<t.bits;
            t.begin(histogram[b]);
            bins[i]=b;
            wanted[b]|=1u<<i;
            ++active;
            ++i;
        }
    }
    void take(Ratio v){
        if(!active)return;
        std::uint64_t q=v.den==1 ? v.ns : v.ns/v.den;
        unsigned mask=wanted[bucket(q)];
        if(!mask)return;
        Key code=Key(q)<<FractionBits;
        if(v.den!=1)code|=((v.ns-q*v.den)<<FractionBits)/v.den;
        for(;mask;mask&=mask-1)
            ranks[std::countr_zero(mask)].take(v,code);
    }
    void advance(){
        for(unsigned i=0;i<4;++i){
            auto& mask=wanted[bins[i]];
            if((mask&(1u<<i)) && ranks[i].finish()){
                mask&=~(1u<<i);
                --active;
            }
        }
    }
    void write(std::ostream& out,bool ratio) const {
        out<<'[';
        for(unsigned i=0;i<4;++i){
            if(i)out<<',';
            if(!total)out<<"null";
            else if(ratio)out<<ranks[i].result;
            else out<<ranks[i].result.ns;
        }
        out<<']';
    }
    std::size_t bytes()const{
        std::size_t n=0;
        for(auto& t:ranks)n+=t.candidates.capacity()*sizeof(Ratio);
        return n;
    }
};

// A private, unlinked file in completion order. ID validation and SLO counting
// still happen before spooling. The simulator is never replayed to select ranks.
struct Spill {
    Series first,end,per_token;
    unsigned passes=0;
    std::unique_ptr<std::FILE,decltype(&std::fclose)> file{std::tmpfile(),&std::fclose};
    std::array<Sample,16384> block;
    std::size_t pos=0;

    Spill(){
        if(!file)throw std::runtime_error("cannot create temporary latency file");
    }
    void flush(){
        if(pos && std::fwrite(block.data(),sizeof(Sample),pos,file.get())!=pos)
            throw std::runtime_error("cannot write temporary latency file");
        pos=0;
    }
    void add(Sample s){
        first.add({std::uint64_t(s.ttft),1});
        end.add({std::uint64_t(s.e2e),1});
        if(s.length>1)per_token.add({std::uint64_t(s.e2e-s.ttft),unsigned(s.length-1)});
        block[pos++]=s;
        if(pos==block.size())flush();
    }
    void select(){
        flush();
        first.prepare(); end.prepare(); per_token.prepare();
        while(first.active || end.active || per_token.active){
            if(std::fseek(file.get(),0,SEEK_SET))
                throw std::runtime_error("cannot seek temporary latency file");
            for(std::size_t left=first.total;left;){
                auto n=std::min(left,block.size());
                if(std::fread(block.data(),sizeof(Sample),n,file.get())!=n)
                    throw std::runtime_error("cannot read temporary latency file");
                for(std::size_t i=0;i<n;++i){
                    auto s=block[i];
                    first.take({std::uint64_t(s.ttft),1});
                    end.take({std::uint64_t(s.e2e),1});
                    if(s.length>1)
                        per_token.take({std::uint64_t(s.e2e-s.ttft),unsigned(s.length-1)});
                }
                left-=n;
            }
            first.advance(); end.advance(); per_token.advance();
            ++passes;
        }
    }
    std::size_t bytes()const{return sizeof(*this)+first.bytes()+end.bytes()+per_token.bytes();}
};

} // namespace bounded22
} // namespace sf22
