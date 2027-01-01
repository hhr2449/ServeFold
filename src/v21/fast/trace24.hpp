#pragma once
#include <array>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <memory>
#include <ostream>
#include <vector>

namespace sf24 {
enum class TraceMode { Plain, Chars, Reuse, Auto };

// For decimal integer schemas. Reserve the maximum length of one complete
// record first. All writes, including the last block, go through the caller's
// checked stream. Plain uses the unmodified stream formatting.
class Rows24 {
    static constexpr unsigned capacity=65536;
    std::unique_ptr<char[]> data_;
    unsigned used_=0;
public:
    std::ostream& stream;
    explicit Rows24(std::ostream& s) : stream(s) {}
    void finish(){
        if(used_){stream.write(data_.get(),used_);used_=0;}
    }
    template<unsigned Max> char* reserve(){
        static_assert(Max<=capacity);
        if(!data_)data_.reset(new char[capacity]);
        if(used_+Max>capacity)finish();
        return data_.get()+used_;
    }
    void commit(char* end){used_=unsigned(end-data_.get());}
    template<class... Values> void ints(Values... v){
        // All signed or unsigned integral types up to 64 bits use <=20 bytes.
        static_assert(((sizeof(Values)<=8)&&...));
        constexpr unsigned bound=21*sizeof...(Values);
        auto p=reserve<bound>();
        char* end=p+bound;
        ((p=std::to_chars(p,end,+v).ptr,*p++=','),...);
        p[-1]='\n';
        commit(p);
    }
};

struct TraceWork24 {
    std::uint64_t frames=0,rows=0,checks=0,reused=0;
};

// Sample exactly where the plain driver reads the physical resources. No
// output value is inferred from a previous frame. A match saves formatting.
class Resources24 {
    using Values=std::array<int,5>;
    struct Slot {
        Values fields;
        char text[80];
        unsigned size=0;
    };
    Rows24 out_;
    TraceMode mode_;
    TraceWork24 stats_;
    std::vector<Slot> last_;
    unsigned probes_=0,hits_=0,cooldown_=0;
    static char* format(char* p,char stage,int id,const Values& a){
        // Three punctuation/stage bytes, six int32s and six separators.
        char* end=p+80;
        *p++=',';*p++=stage;*p++=',';
        p=std::to_chars(p,end,id).ptr;
        for(int x:a){*p++=',';p=std::to_chars(p,end,x).ptr;}
        *p++='\n';
        return p;
    }
public:
    explicit Resources24(std::ostream& out,TraceMode mode=TraceMode::Auto):out_(out),mode_(mode){}
    const TraceWork24& work() const{return stats_;}
    void finish(){out_.finish();}
    template<class Engine> void sample(std::int64_t t,const Engine& e){
        const int np=e.prefillers(),nd=e.decoders();
        ++stats_.frames;
        stats_.rows+=np+nd;
        if(mode_==TraceMode::Plain){
            auto& s=out_.stream;
            for(int p=0;p<np;++p)s<<t<<",P,"<<p<<','<<e.used_p(p)<<",0,0,0,0\n";
            for(int d=0;d<nd;++d){
                auto q=e.resources(d);
                s<<t<<",D,"<<d<<','<<q.pinned<<','<<q.idle<<','<<q.write_locked<<','<<q.host_used<<','<<q.host_read_locked<<'\n';
            }
            return;
        }
        const bool cache=mode_==TraceMode::Reuse||(mode_==TraceMode::Auto&&!cooldown_);
        if(cache&&last_.empty())last_.resize(np+nd);
        char time[20];
        auto length=std::to_chars(time,time+sizeof(time),t).ptr-time;
        auto emit=[&](int key,char stage,int id,const Values& fields){
            char* p=out_.reserve<100>();
            std::memcpy(p,time,length);p+=length;
            if(!cache){out_.commit(format(p,stage,id,fields));return;}
            auto& slot=last_[key];
            ++stats_.checks;++probes_;
            if(slot.size&&slot.fields==fields){
                ++stats_.reused;++hits_;
            }else{
                slot.fields=fields;
                slot.size=unsigned(format(slot.text,stage,id,fields)-slot.text);
            }
            std::memcpy(p,slot.text,slot.size);
            out_.commit(p+slot.size);
        };
        for(int p=0;p<np;++p)emit(p,'P',p,{e.used_p(p),0,0,0,0});
        for(int d=0;d<nd;++d){
            auto q=e.resources(d);
            emit(np+d,'D',d,{q.pinned,q.idle,q.write_locked,q.host_used,q.host_read_locked});
        }
        if(mode_==TraceMode::Auto){
            // Decisions affect the next frame only. After a poor window, try
            // 32 direct frames then recheck values against the old snapshot.
            if(cooldown_)--cooldown_;
            else if(probes_>=64){
                if(hits_*2<probes_)cooldown_=32;
                probes_=hits_=0;
            }
        }
    }
};
} // namespace sf24
