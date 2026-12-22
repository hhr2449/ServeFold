#pragma once
// Diagnostics have their own binary. Count once per eligible window, then
// sample non-periodically to avoid aliasing the 16-step budget epochs.
#ifdef V9_TIMING
struct Meter9 {
 struct Part { i64 n=0,samples=0,cpu=0,ref=0; };
 Part part[12]{};
 vector<unsigned char> mark;
 unsigned state=503417;
 bool detail=false;
 i64 empty=0;
 bool measuring=false;
 static i64 ns(){
  timespec v;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID,&v);
  return v.tv_sec*1000000000LL+v.tv_nsec;
 }
 Meter9(){
  detail=getenv("KV9_DETAIL")!=nullptr;
  if(auto file=getenv("KV9_FLAGFILE")){
   ifstream in(file,ios::binary);
   mark.assign(istreambuf_iterator<char>(in),istreambuf_iterator<char>());
  }
 }
 i64 begin(){
  measuring=true;
  auto a=ns(),b=ns();empty=b-a;return b;
 }
 void finish(Part&v,i64 origin,i64 end){
  const auto after=ns();
  ++v.samples;v.cpu+=end-origin;v.ref+=empty+after-end;
  measuring=false;
 }
 bool sample(){
  state^=state<<13;state^=state>>17;state^=state<<5;
  return !(state&15);
 }
 i64 enter(int k,bool always=false){
  if(!detail||measuring)return 0;
  ++part[k].n;
  return (always||sample())?begin():0;
 }
 void leave(int k,i64 start){
  if(!start)return;
  finish(part[k],start,ns());
 }
 i64 start(){return !detail&&sample()?begin():0;}
 void close(i64 from,i64 step,bool jump){
  if(detail)return;
  int k=jump?3:mark.at(step-1);
  ++part[k].n;
  if(from)finish(part[k],from,ns());
 }
 void report(ostream&o)const{
  o<<",\"parts9\":{";
  int i=0;
  for(auto name:{"ordinary","mixed_only","mixed_span","jump","order","pause","cut_all","expire","compact","rebase","settle","cut_open"}){
   if(i)o<<',';
   auto&v=part[i++];
   o<<'"'<<name<<"\":["<<v.n<<','<<v.samples<<','<<v.cpu<<','<<v.ref<<']';
  }
  o<<"}";
 }
};
inline Meter9 meter9;
#define CLOCK9(x) x
#else
#define CLOCK9(x)
#endif
