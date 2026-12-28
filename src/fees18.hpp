#pragma once
#include "replay_clock22.hpp"
#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>
#ifndef _WIN32
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

#ifdef SF_GRID22
#include "direct22_fpm.hpp"
#endif
// One immutable AISim estimator per object. One attention-DP rank, any
// number of identical independent replicas. Grants must be contiguous.
class Fees18 {
 using I=std::int64_t;
 using Key=std::array<I,5>; // n_prefill, tokens, past KV, n_decode, past KV
 struct Hash {
  std::size_t operator()(const Key& k)const{
   std::size_t h=0;
   for(auto n:k)h=h*1000003+n;
   return h;
  }
 };
 struct Worker {
#ifndef _WIN32
  int fd=-1;
  pid_t child=-1;
  ~Worker(){
   if(fd>=0)close(fd);
   if(child>0)while(waitpid(child,nullptr,0)<0&&errno==EINTR){}
  }
  std::string read_line(){
   char line[128];
   int n=0;
   while(n<int(sizeof line)){
    auto got=recv(fd,line+n,sizeof(line)-n,0);
    if(got<0&&errno==EINTR)continue;
    if(got<=0)break;
    n+=got;
    if(line[n-1]=='\n')return std::string(line,n-1);
   }
   throw std::runtime_error("AISim worker closed or sent invalid reply");
  }
  void start(const std::string& file,bool replay){
   int s[2];
   if(socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,s))throw std::runtime_error("socketpair failed");
   fd=s[0];
   const char* script=std::getenv("SERVEFOLD_FEES18");
   child=fork();
   if(child==0){
    close(fd);
    if(dup2(s[1],0)<0||dup2(s[1],1)<0)_exit(126);
    if(s[1]>1)close(s[1]);
    execlp("python3","python3","-B",script?script:"python/fees18.py",
           replay?"replay-worker":"worker",file.c_str(),(char*)nullptr);
    _exit(127);
   }
   close(s[1]);
   if(child<0||read_line()!="READY")throw std::runtime_error("AISim worker failed to start");
  }
  std::string query(const std::string& line){
   std::size_t n=0;
   while(n<line.size()){
    auto sent=send(fd,line.data()+n,line.size()-n,MSG_NOSIGNAL);
    if(sent<0&&errno==EINTR)continue;
    if(sent<=0)throw std::runtime_error("AISim worker write failed");
    n+=sent;
   }
   return read_line();
  }
#else
  void start(const std::string&,bool){throw std::runtime_error("AISim worker requires Linux or WSL");}
  std::string query(const std::string&){throw std::runtime_error("unavailable AISim worker");}
#endif
 } worker;
 using Time=std::chrono::steady_clock;
 static I ns(Time::time_point start){
  return std::chrono::duration_cast<std::chrono::nanoseconds>(Time::now()-start).count();
 }
 std::string mode,model,device,backend,version,revision,digest;
 Key key{};
 std::unordered_map<Key,I,Hash> table;
 std::ofstream out,trace;
 I queries=0,hits=0,native_ns=0,ipc_ns=0,start_ns=0,loaded=0,clamped=0;
 struct Point {
  std::array<I,3> coord;
  __int128 total;
  int remaining;
 };
 std::vector<Point> decode;
 I index_ns=0,span_rounds=0;
 static std::string coordinates(const Key& k){
  std::string s;
  for(auto x:k){if(!s.empty())s+='\t';s+=std::to_string(x);}
  return s;
 }
 static void open_output(std::ofstream& stream,const char* path){
  stream.exceptions(std::ios::badbit|std::ios::failbit);
  stream.open(path);
 }
public:
 int tp=0;
 // Aggregated synchronous AISim Replay, ordinary linear paged KV only.
 bool replay=false;
#ifdef SF_GRID22
 Direct22* direct=nullptr;
 I rounds22()const{return span_rounds;}
 bool can_span22()const{
  return replay&&direct->native&&(direct->mode==5||direct->mode==7)&&!trace.is_open();
 }
 // An entire pass of grant(c,1,true) has exactly these two nonzero fields.
 // finish() owns the clipping, estimator dispatch and per-pass counters.
 I decode_round22(int b,I past,I capacity,bool* clipped){
  key[3]=b;key[4]=past;
  ++span_rounds;
  return finish(capacity,clipped);
 }
#endif
 I clipped_steps=0,recovery_grants=0,empty_forwards=0;
 Fees18(const Fees18&)=delete;
 Fees18& operator=(const Fees18&)=delete;
 explicit Fees18(const std::string& path,std::string method="memo",bool align=false):mode(method),replay(align){
  auto start=Time::now();
  if(mode!="native"&&mode!="memo"&&mode!="offline")throw std::invalid_argument("invalid fees mode");
  std::ifstream in(path);
  std::string header,magic,sdk,extra,line;
  std::getline(in,header);
  std::istringstream spec(header);
  if(!(spec>>magic>>sdk>>model>>device>>backend>>version>>tp>>revision>>digest)||spec>>extra||
     magic!="SF18_FPM1"||sdk!="0.15.0"||tp!=2||model!="Qwen/Qwen3-32B-FP8"||
     device!="h200_sxm"||backend!="vllm"||version!="0.34.0"||
     revision!="d52be03b2c3b986921674122d5402eed6a2b8af2"||
     digest!="9daa1ac9e5ae0d3e485123c85008c3feed28da7a214c98cdfefa696503dce520")
   throw std::invalid_argument("missing or invalid SF18_FPM1 manifest");
  if(mode!="native"){
   while(std::getline(in,line)){
    std::istringstream row(line);
    Key k;
    I cost;
    if(!(row>>k[0]>>k[1]>>k[2]>>k[3]>>k[4]>>cost)||cost<=0||row>>extra)
     throw std::invalid_argument("invalid SF18_FPM1 row");
    if(table.emplace(k,cost).first->second!=cost)throw std::invalid_argument("conflicting SF18_FPM1 fees");
   }
   loaded=table.size();
  }
  if(mode!="offline")worker.start(path,replay);
  if(auto p=std::getenv("SERVEFOLD_FEES18_EXPORT")){
   if(path==p)throw std::invalid_argument("use a separate fee export path");
   open_output(out,p);out<<header<<'\n';
   for(auto& [k,v]:table)out<<coordinates(k)<<'\t'<<v<<'\n';
  }
  if(auto p=std::getenv("SERVEFOLD_FEES18_TRACE")){
   open_output(trace,p);
   trace<<"round\told\tgrant\tdecode\tnp\tp\tpkv\tnd\tdkv\tns\n";
  }
  start_ns=ns(start);
 }
 // Only index a frozen table. A gap ends a run, even if a later
 // coordinate exists. No speculative query may cause a coverage failure.
 void index_decode(){
  if(mode!="offline"||trace.is_open())
   throw std::invalid_argument("fee spans require offline mode without fee trace");
  auto start=Time::now();
  for(auto& [k,v]:table)if(!k[0]&&!k[1]&&!k[2]&&k[3]>0&&k[4]>=0){
   decode.push_back({{k[3],k[4]%k[3],k[4]/k[3]},v,1});
  }
  std::sort(decode.begin(),decode.end(),[](auto& a,auto& b){return a.coord<b.coord;});
  for(std::size_t i=decode.size();i>1;--i){
   auto& a=decode[i-2];auto& b=decode[i-1];
   if(a.coord[0]==b.coord[0]&&a.coord[1]==b.coord[1]&&a.coord[2]==b.coord[2]-1){
    a.total+=b.total;a.remaining+=b.remaining;
   }
  }
  index_ns=ns(start);
 }
 struct Slice {
  const Point* start=nullptr;
  int size()const{return start->remaining;}
  I one(int i)const{
   return I(start[i].total-(i+1<size()?start[i+1].total:0));
  }
  I cost(int n)const{
   auto v=start->total-(n<size()?start[n].total:0);
   if(v>INT64_MAX)throw std::overflow_error("fee interval exceeds int64");
   return I(v);
  }
 };
 Slice slice(I b,I past,bool speculative=false)const{
  std::array<I,3> target{b,past%b,past/b};
  auto it=std::lower_bound(decode.begin(),decode.end(),target,
    [](auto& a,auto& x){return a.coord<x;});
  if(it==decode.end()||it->coord!=target){
   if(speculative)return {};
   throw std::out_of_range("uncovered SF18_FPM1 shape "+coordinates({0,0,0,b,past}));
  }
  return {&*it};
 }
 void commit_span(int n){queries+=n;hits+=n;span_rounds+=n;}
 void grant(int old,int tokens,bool decode){
  if(old+tokens>40960)throw std::out_of_range("Qwen3-32B-FP8 context exceeds 40960");
  if(decode){++key[3];key[4]+=old;}
  else{++key[0];key[1]+=tokens;key[2]+=old;}
  if(trace.is_open())trace<<queries<<'\t'<<old<<'\t'<<tokens<<'\t'<<decode<<"\t\t\t\t\t\t\n";
 }
 void work(int old,int k,int prompt,int generated){
  if(!replay){grant(old,k,k==1&&generated);return;}
  // Physical work and billed work differ on readmission. Only prompt
  // tokens are charged as P. A recovered sample can ALSO require D.
  recovery_grants+=generated>0;
  if(old<prompt)grant(old,std::min(k,prompt-old),false);
  if(generated&&old+k==prompt+generated)grant(old+k-1,1,true);
 }
 I finish(I capacity=INT64_MAX,bool* clipped=nullptr){
  if(!key[0]&&!key[3]){++empty_forwards;return 0;}
  if(replay&&key[4]>capacity){
   ++clipped_steps;key[4]=capacity;
   if(clipped)*clipped=true;
  }
  clamped+=key[0]>4;
#ifdef SF_GRID22
  if(direct){
   I result=direct->price(key);
   key={};++queries;
   return result;
  }
#endif
  I cost;
  auto it=table.find(key);
  if(mode!="native"&&it!=table.end()){
   ++hits;cost=it->second;
  }else{
   if(mode=="offline")throw std::out_of_range("uncovered SF18_FPM1 shape "+coordinates(key));
   auto t=Time::now();
   std::istringstream reply(worker.query(coordinates(key)+"\n"));
   I elapsed;
   if(!(reply>>cost>>elapsed)||cost<=0||elapsed<0)throw std::runtime_error("invalid AISim fee");
   ipc_ns+=ns(t);native_ns+=elapsed;
   if(mode=="memo"||out.is_open()){
    auto [pos,inserted]=table.emplace(key,cost);
    if(pos->second!=cost)throw std::runtime_error("unstable AISim fee");
    if(inserted&&out.is_open())out<<coordinates(key)<<'\t'<<cost<<'\n';
   }
  }
  if(trace.is_open())trace<<queries<<"\t\t\t\t"<<coordinates(key)<<'\t'<<cost<<'\n';
  key={};++queries;
  return cost;
 }
 void report(std::ostream& o){
  if(out.is_open())out.flush();
  if(trace.is_open())trace.flush();
  o<<",\"fees18\":{\"sdk\":\"aisim-0.15.0\",\"model\":\""<<model<<"\",\"system\":\""<<device
   <<"\",\"backend\":\""<<backend<<"\",\"version\":\""<<version<<"\",\"tp\":"<<tp
   <<",\"revision\":\""<<revision<<"\",\"sha256\":\""<<digest<<"\",\"mode\":\""<<mode
   <<"\",\"queries\":"<<queries<<",\"hits\":"<<hits<<",\"native_calls\":"<<queries-hits
   <<",\"startup_ns\":"<<start_ns<<",\"rpc_inclusive_ns\":"<<ipc_ns<<",\"native_ns\":"<<native_ns
   <<",\"loaded\":"<<loaded<<",\"entries\":"<<table.size()<<",\"prefill_above_grid\":"<<clamped
   <<",\"decode_index_ns\":"<<index_ns<<",\"span_rounds\":"<<span_rounds
   <<",\"decode_index_bytes\":"<<decode.capacity()*sizeof(Point);
  if(replay)o<<",\"replay22\":true,\"clipped_steps\":"<<clipped_steps
             <<",\"recovery_grants\":"<<recovery_grants<<",\"empty_forwards\":"<<empty_forwards;
  o<<"}";
 }
};
