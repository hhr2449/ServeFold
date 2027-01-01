#pragma once
#include <charconv>
#include <cstring>
namespace sfj1 {
// All fields are internal event names or decimal integers. These two schemas
// have at most eight fields per record, each at most 20 bytes.
struct Csv23 {
 std::unique_ptr<char[]> bytes;
 size_t n=0;
 static constexpr size_t limit=65536;
 void flush(std::ostream& out){
  if(n){out.write(bytes.get(),n);n=0;}
 }
 template<class T> void field(T x){
  if constexpr(std::is_integral_v<T>){
   auto p=bytes.get();
   n=std::to_chars(p+n,p+limit,x).ptr-p;
  }else{
   size_t m=std::strlen(x);
   std::memcpy(bytes.get()+n,x,m);n+=m;
  }
  bytes[n++]=',';
 }
 template<class... T> void line(std::ostream& out,T... xs){
  if(!bytes)bytes=std::make_unique<char[]>(limit);
  if(n+256>limit)flush(out);
  (field(xs),...);
  bytes[n-1]='\n';
 }
};
}
