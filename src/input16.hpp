#pragma once
#include "kernel.hpp"
#include <cstring>

// KVT1 without dependencies or keys. Read one fixed-size block at a time.
// memcpy avoids alignment and aliasing assumptions on the 28-byte stride.
struct Flat16 {
 ifstream file;
 vector<char> bytes;
 int pos=0,fill=0,remaining=0;
 size_t blocks=0,path_bytes=0,current=0;
 size_t assigned=0,peak_paths=0;
 const Input& source;
 deque<vector<Run>> paths;
 vector<int> keys;
 void take(Row& dst){
  SAMPLE_SCOPE(reading);
  auto& v=paths.front();
  current-=v.capacity()*sizeof(Run);
  assigned-=dst.runs.capacity()*sizeof(Run);
  assigned+=v.capacity()*sizeof(Run);
  dst.runs=move(v);
  dst.shared=dst.runs.empty()?0:dst.runs.back().end;
  paths.pop_front();
 }
 Arrival16 pull_path(){
  int h[3];
  Arrival16 a;
  file.read(reinterpret_cast<char*>(&a),sizeof a);
  file.read(reinterpret_cast<char*>(h),sizeof h);
  if(h[0]!=-1||h[1]||h[2]<0||h[2]>(a.p+a.d-1)/P)throw invalid_argument("invalid external path");
  auto& v=paths.emplace_back();
  if(h[2]){
   keys.resize(h[2]);
   file.read(reinterpret_cast<char*>(keys.data()),sizeof(int)*h[2]);
   int end=0;v.reserve(h[2]);
   for(int key:keys){end+=source.widths.at(key);v.push_back({key,end});}
  }
  current+=v.capacity()*sizeof(Run);
  // Ownership moves from the lookahead FIFO to a request. Count the
  // allocation once, including the FIFO's vector headers while pending.
  peak_paths=max(peak_paths,current+assigned+paths.size()*sizeof(vector<Run>));
  path_bytes=max(path_bytes,current+keys.capacity()*sizeof(int));
  return a;
 }
 double seconds=0;
 explicit Flat16(const Input& a):source(a){
  if(!a.flat_count||!a.resident.empty())return;
  file.exceptions(ios::badbit|ios::failbit);
  file.open(a.flat_file,ios::binary);
  file.seekg(20+sizeof(int)*a.widths.size());remaining=a.flat_count;
  if(a.direct_paths)return;
  bytes.resize(28*min(remaining,4096));
 }
 Arrival16 pull(){
  SAMPLE_SCOPE(reading);
  if(source.direct_paths)return pull_path();
  if(pos==fill){
   auto start=Clock::now();
   fill=28*min(remaining,4096);
   file.read(bytes.data(),fill);
   remaining-=fill/28;pos=0;++blocks;
   seconds+=chrono::duration<double>(Clock::now()-start).count();
  }
  Arrival16 a;
  memcpy(&a,bytes.data()+pos,16);
  int attrs[3];memcpy(attrs,bytes.data()+pos+16,12);
  if(attrs[0]!=-1||attrs[1]||attrs[2])throw invalid_argument("stream requires external requests");
  pos+=28;
  return a;
 }
};

inline bool flat16(Input& a,const string& path,bool apc,bool keep,bool direct=false){
 if(!path.ends_with(".kvt"))return false;
 auto t=Clock::now();
 ifstream file(path,ios::binary|ios::ate);
 file.exceptions(ios::badbit|ios::failbit);
 auto size=file.tellg();file.seekg(0);
 int h[5];file.read(reinterpret_cast<char*>(h),sizeof(h));
 if(h[2]||h[3]){
  if(!direct)return false;
  if(keep||!apc||h[1]!=1||h[2]<=0||h[3]<=0)throw invalid_argument("direct paths require APC KVT");
  check_pages(h[0],h[2],h[3]);
  a.ids=h[2];a.widths.resize(h[3]);
  file.seekg(16);file.read(reinterpret_cast<char*>(a.widths.data()),h[3]*sizeof(int));
  file.read(reinterpret_cast<char*>(&a.flat_count),sizeof(int));
  a.flat_file=path;a.direct_paths=true;
  a.read_s=chrono::duration<double>(Clock::now()-t).count();
  return true;
 }
 check_pages(h[0],0,0);
 if(h[1]!=int(apc)||h[4]<=0||size!=20+28LL*h[4])
  throw invalid_argument("expected flat external KVT with matching APC");
 a.flat_file=path;a.flat_count=h[4];
 if(keep){
  Flat16 src(a);
  a.resident.reserve(a.flat_count);
  for(int i=0;i<a.flat_count;++i)a.resident.push_back(src.pull());
 }
 a.read_s=chrono::duration<double>(Clock::now()-t).count();
 return true;
}
