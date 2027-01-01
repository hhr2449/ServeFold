#pragma once
#include <array>
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>

namespace sf23 {
// Paired 4090 TP1 replicas, vLLM synchronous B12 Q384. All prices in ns.
// The mixed entry includes the concurrent decode work.
class StepClock {
    using i64 = std::int64_t;
    struct Table {
        std::array<i64,13> dec{};
        std::array<i64,385> pure{},mixed{};
    };
    std::array<Table,2> tab{};
    bool active=false;
public:
    void load(const std::string& path) {
        active=false;
        std::ifstream f(path);
        std::string tag;
        if(!(f>>tag) || tag!="SF23_NS_TP1_B12_Q384_V1")
            throw std::invalid_argument("expected F23 step price table");
        auto read=[&](auto& cells) {
            for(std::size_t i=1;i<cells.size();++i)
                if(!(f>>cells[i]) || cells[i]<=0) throw std::invalid_argument("invalid F23 price");
        };
        for(auto& t:tab){read(t.dec);read(t.pure);read(t.mixed);}
        if(f>>tag)throw std::invalid_argument("trailing F23 price");
        active=true;
    }
    bool enabled()const{return active;}
    i64 ns(int k,int tokens,int decode,i64 context,i64 pairs,int batch)const{
        if(!active||k<0||k>1||batch<1||batch>12||tokens<batch||tokens>384||
           decode<0||decode>batch||((decode==batch)!=(decode==tokens))||
           context<0||context>2048LL*decode||pairs<0||pairs>2048LL*(tokens-decode))
            throw std::invalid_argument("outside F23 engine geometry");
        const auto& t=tab[k];
        if(tokens==decode)return t.dec[decode];
        return decode?t.mixed[tokens]:t.pure[tokens];
    }
};
}
