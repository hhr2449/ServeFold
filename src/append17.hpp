#pragma once
// Tail insertion under a two-stage clock. All future prefill starts are
// final. Only the remaining decoder deadlines can still be displaced.
struct Append17 {
 static constexpr i64 tick=5000000;
 // Each live finish stores its deadline minus this worker's total
 // mixed-stage delay. Admit and first are always absolute times.
 i64 delta=0;
 struct Ticket {i64 admit,first,finish;int id;};
 // Only the minimum may leave. A nonempty heap therefore keeps its
 // maximum key until a larger key is inserted. Tie order matches FCFS.
 struct Later {
  bool operator()(const Ticket& a,const Ticket& b)const{
   return a.finish!=b.finish?a.finish>b.finish:a.id>b.id;
  }
 };
 vector<Ticket> active;
 i64 maximum=0;
 // Two explicit endpoints allow same-time aggregation at the back
 // while the front is observed. Encode only the immutable interior.
 struct Reports {
  pair<i64,i64> head{},tail{};
  i64 prior=0;
  size_t count=0,peak_bytes=0;
  deque<unsigned char> bytes;
  void write(i64 x){
   while(x>=128){bytes.push_back(128|(x&127));x>>=7;}
   bytes.push_back(x);
  }
  i64 read(){
   i64 x=0;
   for(int b=0;;b+=7){
    int v=bytes.front();bytes.pop_front();
    x|=i64(v&127)<<b;
    if(v<128)return x;
   }
  }
  void add(i64 t,i64 w){
   if(count&&tail.first==t){
    tail.second+=w;
    if(count==1)head=tail;
    return;
   }
   if(count>1){
    i64 delta=tail.first-prior;
    if(delta%tick==0&&delta<=15*tick&&tail.second<=16)
     bytes.push_back((delta/tick-1)*16+tail.second-1);
    else {bytes.push_back(255);write(delta);write(tail.second);}
    peak_bytes=max(peak_bytes,bytes.size());
   }
   prior=tail.first;tail={t,w};
   if(!count++)head=tail;
  }
  void pop(){
   if(--count<=1){head=tail;return;}
   int b=bytes.front();bytes.pop_front();
   if(b==255){head.first+=read();head.second=read();}
   else {head.first+=(1+b/16)*tick;head.second=1+b%16;}
  }
 } receipts;
 i64 start=0,end=0,finish=0,busy=0,mixed=0,work=0,debt=0;
 int room=0,seats=0,done=0;
 i64 blocks=0,shifts=0,shared=0;
 size_t peak=0,lag=0;
 i64 earliest()const{return active.front().finish+delta;}
 i64 latest()const{return maximum+delta;}
 i64 due()const{
  if(receipts.count)return receipts.head.first;
  return earliest();
 }
 void seal(int j,i64 cut,i64 sample,Route route,const Input& a,Output17& out){
  while(!active.empty()&&earliest()<=cut){
   pop_heap(active.begin(),active.end(),Later{});
   auto p=active.back();active.pop_back();
   auto r=arrival17(a,p.id);
   BasicReq b;
   b.id=p.id;b.ts=r.ts;b.admit=p.admit;b.first=p.first;
   b.end=p.finish+delta;b.computed=work17(r);
   out.emit(j,b,r.d);
   if(route<Least)continue;
   i64 w=route==Work?b.computed:1;
   if(b.end<=sample)debt-=w;
   else{
    receipts.add(b.end,w);
    lag=max(lag,receipts.count);
   }
  }
 }
 void observe(int j,i64 s,Route route,const Input& a,Output17& out){
  while(receipts.count&&receipts.head.first<=s){
   debt-=receipts.head.second;receipts.pop();
  }
  seal(j,s,s,route,a,out);
 }
 void add(int j,int id,const Arrival16& r,i64 s,Route route,const Input& a,Output17& out,const Conf& c){
  int p=r.p;
  i64 admit=-1;
  if(room&&seats&&r.ts<=start){
   ++shared;admit=start;
   int n=min(room,p);p-=n;room-=n;
  }
  while(p){
   i64 t=max(r.ts,end);
   if(!active.empty()&&latest()>t)
    t=time_after(end,((t-end+tick-1)/tick)*tick);
   seal(j,t,s,route,a,out);
   if(int(active.size())==c.batch){
    t=earliest();
    seal(j,t,s,route,a,out);
   }
   if(admit<0)admit=t;
   int dec=active.size(),q=c.budget-dec;
   // The partial prompt keeps its place. Consecutive mixed rounds
   // have constant residual room up to the next decoder retirement.
   int n=(p-1)/q+1;
   if(dec)n=min<i64>(n,(earliest()-t)/tick);
   i64 step=dec?2*tick:tick;
   start=time_after(t,step*(n-1));end=time_after(start,step);
   // Validate the largest displaced deadline before the common add.
   // The lower keys are nonnegative and cannot overflow first.
   if(dec){
    time_after(latest(),tick*n);
    delta+=tick*n;
   }
   ++blocks;shifts+=dec;
   if(dec)mixed+=n;
   seats=c.batch-dec;
   int grant=min(p,n*q);
   p-=grant;room=n*q-grant;
  }
  --seats;
  Ticket item{admit,end,time_after(end,tick*(r.d-1))-delta,id};
  maximum=active.empty()?item.finish:max(maximum,item.finish);
  active.push_back(item);
  push_heap(active.begin(),active.end(),Later{});
  peak=max(peak,active.size());
  busy+=latest()-max(finish,r.ts);
  finish=latest();
  if(route>=Least)debt+=route==Work?work17(r):1;
  work+=work17(r);++done;
 }
};
