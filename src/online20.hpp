#pragma once
#define SF_ROUTER20
#include <charconv>
#include <filesystem>
#include <dlfcn.h>
#include "router20.h"

// Opt-in bridge for external arrivals. Built-ins use the very same snapshot
// as a plugin. The old optimized selectors never handle an external action.
struct Online20 {
 using Fn=decltype(&sf_route20);
 void* library=nullptr;
 Fn callback=nullptr;
 bool pipe=false,published22=false;
 bool dirty23=false,sparse23=false,span23=false,wheel23=false;
 int replace=-1,target=-1,ordinal=0;
 string decision_path,event_path;
 ofstream decisions;
 vector<SFWorker20> workers;
 enum Kind {First,Finish,Dispatch,Admit};
 struct Entry {i64 time; Kind kind; int id,worker,dispatch=-1;};
 vector<Entry> events;
 ~Online20(){if(library)dlclose(library);}
 static int number(string_view token){
  int x;
  auto [p,ec]=from_chars(token.data(),token.data()+token.size(),x);
  if(ec!=errc{}||p!=token.end()||x<0||token.front()=='-')
   throw invalid_argument("expected nonnegative decimal id/instance");
  return x;
 }
 void configure(int argc,char** argv,int route){
  string policy=argv[12],rule=argv[14];
  decision_path=argv[13];event_path=argc==16?argv[15]:"-";
  vector<filesystem::path> paths;
  string clock=argv[4];
  if(clock=="position"||clock=="stages")clock="-";
  string scenario=argv[9];
  for(const string& item:{string(argv[1]),clock,scenario,scenario=="-"?scenario:scenario+".events.csv",string(argv[10]),decision_path,event_path}){
   if(item=="-")continue;
   auto p=filesystem::weakly_canonical(filesystem::absolute(item));
   for(auto& prev:paths)if(prev==p||(filesystem::exists(prev)&&filesystem::exists(p)&&filesystem::equivalent(prev,p)))
    throw invalid_argument("online20 requires distinct input and output files");
   paths.push_back(p);
  }
  if(policy=="published23-step"||policy=="published23-delta"||
     policy=="published23-jump"||policy=="published23-wheel"||
     policy=="published23"||policy=="published23-ring"){
   if(string_view(argv[6])!="reference"||route!=5)
    throw invalid_argument("published23 requires reference and KV");
   published22=dirty23=true;
   sparse23=policy=="published23-delta"||policy=="published23"||policy=="published23-ring";
   wheel23=policy=="published23-wheel"||policy=="published23-ring";
   span23=wheel23||policy=="published23-jump"||policy=="published23";
  }else if(policy=="published22"){
   if(string_view(argv[6])!="reference")throw invalid_argument("published22 requires reference");
   published22=true;
  }else if(policy=="pipe")pipe=true;
  else if(policy.starts_with("so:")&&policy.size()>3){
   library=dlopen(policy.c_str()+3,RTLD_NOW|RTLD_LOCAL);
   if(!library)throw invalid_argument(dlerror());
   callback=reinterpret_cast<Fn>(dlsym(library,"sf_route20"));
   if(!callback)throw invalid_argument("missing sf_route20");
  }else if(policy!="builtin")throw invalid_argument("expected builtin, pipe or so:PATH");
  if((pipe||callback)&&route!=2)throw invalid_argument("external routers require route code 2");
  if(rule!="-"){
   size_t sep=rule.find(':');
   if(sep==string::npos)throw invalid_argument("expected one override id:instance");
   replace=number(string_view(rule).substr(0,sep));target=number(string_view(rule).substr(sep+1));
  }
 }
 void start(int n,int count){
  if(replace>=n)throw invalid_argument("override never triggered: id outside trace");
  if(target>=count)throw invalid_argument("override instance outside configured pool");
  if(decision_path!="-"){
   decisions.exceptions(ios::badbit|ios::failbit);
   decisions.open(decision_path,ios::binary);
   decisions<<"dispatch_id,id,attempt,send_ns,sample_ns,proposed_instance,actual_instance,action,visible_prefix_pages,unfinished_before\n";
  }
  workers.resize(count);
  if(pipe){
   string tail;
   getline(cin,tail);
   if(tail.find_first_not_of(" \r\t")!=string::npos)throw invalid_argument("unexpected grid suffix");
  }
 }
 int choose(int i,i64 send,i64 sample,int prompt,int route){
  int n=workers.size(),j=0,dispatch=ordinal++;
  if(pipe){
   cout<<"? "<<dispatch<<' '<<i<<" 0 "<<send<<' '<<sample<<' '<<prompt<<' '<<n;
   for(auto w:workers)cout<<' '<<w.unfinished<<' '<<w.visible_prefix_pages;
   cout<<'\n'<<flush;
   string reply;
   if(!getline(cin,reply))throw invalid_argument("missing online action at id "+to_string(i));
   if(reply.ends_with('\r'))reply.pop_back();
   j=number(reply);
  }else if(callback){
   SFRoute20 view{send,sample,dispatch,i,0,prompt,n,workers.data()};
   j=callback(&view);
  }else if(route==0)j=dispatch%n;
  else{
   auto score=[&](int k){
    auto w=workers[k];return pair{route==5?-w.visible_prefix_pages:0,w.unfinished};
   };
   for(int k=1;k<n;++k)if(score(k)<score(j))j=k;
  }
  return apply(i,send,sample,j,dispatch);
 }
 int apply(int i,i64 send,i64 sample,int j,int dispatch){
  if(j<0||j>=int(workers.size()))throw invalid_argument("router instance outside configured pool at id "+to_string(i));
  int actual=i==replace?target:j;
  if(decisions.is_open()){
   auto w=workers[actual];
   decisions<<dispatch<<','<<i<<",0,"<<send<<','<<sample<<','<<j<<','<<actual
            <<(i==replace?",override,":",policy,")<<w.visible_prefix_pages<<','<<w.unfinished<<'\n';
  }
  if(event_path!="-")events.push_back({send,Dispatch,i,actual,dispatch});
  return actual;
 }
 void complete(int worker,const BasicReq& r){
  events.push_back({r.admit,Admit,r.id,worker});
  events.push_back({r.first,First,r.id,worker});
  events.push_back({r.end,Finish,r.id,worker});
 }
 size_t close(){
  size_t bytes=0;
  if(decisions.is_open()){bytes=decisions.tellp();decisions.close();}
  if(event_path=="-")return bytes;
  // Events reconstructed at retirement cannot inherit future completion order.
  sort(events.begin(),events.end(),[](auto a,auto b){
   return tie(a.time,a.kind,a.dispatch,a.id)<tie(b.time,b.kind,b.dispatch,b.id);
  });
  ofstream file;file.exceptions(ios::badbit|ios::failbit);file.open(event_path,ios::binary);
  file<<"event_id,time_ns,seq,kind,id,resource_id,amount,unit,cause\n";
  const char* name[]={"first","finish","dispatch","admit"};
  i64 id=0,last=-1,seq=0;
  for(auto e:events){
   if(last!=e.time){seq=0;last=e.time;}
   file<<id++<<','<<e.time<<','<<seq++<<','<<name[e.kind]<<','<<e.id<<','<<e.worker<<",1,request,\n";
  }
  bytes+=file.tellp();file.close();return bytes;
 }
};
