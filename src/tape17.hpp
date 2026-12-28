#pragma once
// First probes are ordered, even when preempted leases jump to the head.
// The front is always explicit. A regular suffix needs just a stride.
// Older gaps are byte-coded on the first exception. Static RR uses no tape.
struct Tape17 {
 bool dense=false;
 int first=-1,last=-1,n=0,stride=0,run=0;
 size_t peak=0;
 deque<int> ids;
 deque<unsigned char> gaps;
 void write(unsigned d){
  while(d>=128){gaps.push_back(128|(d&127));d>>=7;}
  gaps.push_back(d);
 }
 int read(){
  unsigned d=0;
  for(int s=0;;s+=7){
   unsigned x=gaps.front();gaps.pop_front();d|=(x&127)<<s;
   if(x<128)return int(d);
  }
 }
 void push(int id){
  if(!n)first=id;
  else if(dense){
   ids.push_back(id);peak=max(peak,ids.size()*sizeof(int));
  }else{
   int d=id-last;
   if(run&&d!=stride){
    // 0 cannot be a delta. It introduces a counted run.
    if(run>=4){write(0);write(run);write(stride);}
    else for(int j=0;j<run;++j)write(stride);
    peak=max(peak,gaps.size());run=0;
   }
   stride=d;++run;
  }
  last=id;++n;
 }
 int left=0,delta=0;
 void pop(){
  if(!--n){first=-1;return;}
  if(dense){first=ids.front();ids.pop_front();return;}
  if(!left){
   if(gaps.empty()){first+=stride;--run;return;}
   if(int d=read()){first+=d;return;}
   left=read();delta=read();
  }
  first+=delta;--left;
 }
};
#ifdef SF_PICK22
struct Judge22;
void observe22(Judge22&,const BasicReq&);
#endif
struct Output17 {
#ifdef SF_GRID22
 std::int64_t* rows22=nullptr;
#endif
#ifdef SF_ROUTING18
 sf22::Exact* exact=nullptr;
#endif
#ifdef SF_PICK22
 Judge22* judge=nullptr;
#endif
#ifdef SF_ROUTER20
 Online20* observer=nullptr;
#endif
#ifdef SF_ROUTING18
 vector<i64>* finished=nullptr;
 vector<int>* changes=nullptr;
#endif
 Rank16 ttft,e2e;
 i64 finish=0,delivered=0,done=0;
 ofstream file;
 void start([[maybe_unused]] int n,const string& path){
#ifndef SF_PICK22
#ifdef SF_ROUTING18
  if(!exact)
#endif
  {ttft.start(n,false);e2e.start(n,false);}
#endif
  if(path!="-"){
   file.exceptions(ios::badbit|ios::failbit);file.open(path,ios::binary);
   file<<"id,instance,send,admit,first,finish,hit,preempt,computed\n";
  }
 }
 void emit(int owner,const BasicReq& r,int d){
#ifdef SF_GRID22
  if(rows22){
   auto row=rows22+std::size_t(r.id)*7;
   row[0]=r.id;row[1]=r.ts;row[2]=r.admit;row[3]=r.first;
   row[4]=r.end;row[5]=r.hits;row[6]=r.preempt;
   ++done;delivered+=d;finish=max(finish,r.end);
   return;
  }
#endif
#ifdef SF_PICK22
  ++done;observe22(*judge,r);return;
#endif
#ifdef SF_ROUTER20
  if(observer)observer->complete(owner,r);
#endif
#ifdef SF_ROUTING18
  if(finished){
   (*finished)[r.id]=r.end;
   if(changes)changes->push_back(r.id);
  }
#endif
#ifdef SF_ROUTING18
  if(exact)exact->add(r.id,r.ts,r.first,r.end,d);
  else
#endif
  {ttft.add(r.first-r.ts);e2e.add(r.end-r.ts);}
  ++done;delivered+=d;finish=max(finish,r.end);
  // Explicit IDs allow different actor orders without an N-entry reorder buffer.
  if(file.is_open())file<<r.id<<','<<owner<<','<<r.ts<<','<<r.admit<<','<<r.first<<','
    <<r.end<<','<<r.hits<<','<<r.preempt<<','<<r.computed<<'\n';
 }
};
