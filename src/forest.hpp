#pragma once
#include <unordered_map>
#include <set>
#include "kernel.hpp"

// Frozen, single rank, 5 aggregate input counters. Round each forward
// pass to nearest ns BEFORE summing. A cache hit skips no rounding.
struct Forest {
 struct Node { int f,l,r; double v; };
 struct Store {
  double base;
  vector<Node> nodes;
  vector<int> roots;
  void read(ifstream& in){
   auto get=[&](auto& a){in.read((char*)&a,sizeof a);};
   int n;get(base);get(n);
   for(int i=0;i<n;i++){
    int start=nodes.size(),length;get(length);roots.push_back(start);
    for(int k=0;k<length;k++){
     Node x;get(x.f);get(x.l);get(x.r);get(x.v);
     x.l+=start;x.r+=start;nodes.push_back(x);
    }
   }
  }
  i64 eval(const double* x) const{
   double y=base;
   for(int j:roots){
    while(nodes[j].f>=0){
     const auto &n=nodes[j];j=x[n.f]<=n.v?n.l:n.r;
    }
    y+=nodes[j].v;
   }
   return llround(exp(y)*1000000.);
  }
 };
 Store model[3];
 struct Bins { vector<int> first;vector<i64> ns; };
 Bins tab[65];
 int method;
 i64 calls=0,misses=0,segments=0,other=0;
 vector<pair<int,double>> splits;
 int percent=100;
 i64 scaled(i64 n)const{return (n*percent+50)/100;}
 using Key=array<int,5>;
 using Cell=array<int,17>;
 struct Hash{
  template<size_t N> size_t operator()(const array<int,N>& x)const{
   size_t h=0;for(auto v:x)h=(h*1000003)^size_t(v);
   return h;
  }
 };
 unordered_map<Key,i64,Hash> exact;
 unordered_map<Cell,i64,Hash> cells;
 vector<double> cuts[3][17];
 i64 novel=0;
 explicit Forest(const string& file,int algo=2):method(algo){
  ifstream in(file,ios::binary);in.exceptions(ios::failbit|ios::badbit);
  for(auto& s:model)s.read(in);
  if(method){
   set<pair<int,double>> thresholds;
   for(auto n:model[0].nodes)
    if(n.f==5||n.f==7||n.f==12||n.f==15)thresholds.emplace(n.f,n.v);
   splits.assign(thresholds.begin(),thresholds.end());
   if(method==4)for(int s=1;s<=2;s++){
    for(auto n:model[s].nodes)if(n.f>=0)cuts[s][n.f].push_back(n.v);
    for(auto &v:cuts[s]){
     sort(v.begin(),v.end());v.erase(unique(v.begin(),v.end()),v.end());
    }
   }
  }
 }
 using Features=array<double,17>;
 static Features features(int p,int tokens,i64 pkv,int b,i64 kv){
  double a=p?double(pkv)*tokens/p+double(tokens)*tokens/(2*p)+tokens/2.:0.;
  return {1.,double(p),double(tokens),double(pkv),double(b),double(kv),
     double(tokens),double(kv),double(b),p?double(tokens)/p:0.,p?double(pkv)/p:0.,
     a,b?double(kv)/b:0.,log1p(double(tokens)),log1p(double(pkv)),log1p(double(kv)),log1p(a)};
 }
 i64 evaluate(int p,int tokens,i64 pkv,int b,i64 kv)const{
  return model[p?(b?2:1):0].eval(features(p,tokens,pkv,b,kv).data());
 }
 void prepare(int b){
  auto &t=tab[b];t.first.push_back(0);
  for(auto [f,v]:splits){
   int low=0,high=b*262144+1;
   while(low<high){
    int mid=(high+low)/2;
    double z=f==12?double(mid)/b:f==15?log1p(double(mid)):double(mid);
    if(z<=v)low=mid+1;else high=mid;
   }
   t.first.push_back(low);
  }
  t.first.push_back(b*262144+1);
  sort(t.first.begin(),t.first.end());
  t.first.erase(unique(t.first.begin(),t.first.end()),t.first.end());
  t.ns.resize(t.first.size()-1);
 }
 // Inside a pure decode interval b stays fixed and kv advances by b.
 // Evaluate only bins actually touched by this arithmetic progression.
 i64 decode(int b,i64 kv,int length){
  if(!length)return 0;
  calls++;i64 sum=0;
  if(!method){
   for(int t=0;t<length;t++)sum+=scaled(evaluate(0,0,0,b,kv+i64(b)*t));
   misses+=length;return sum;
  }
  auto &t=tab[b];if(t.first.empty())prepare(b);
  int i=upper_bound(t.first.begin(),t.first.end(),kv)-t.first.begin()-1;
  while(length>0){
   while(t.first[i+1]<=kv)i++;
   if(!t.ns[i]){t.ns[i]=evaluate(0,0,0,b,kv);misses++;}
   int n=min<i64>(length,(t.first[i+1]-kv+b-1)/b);
   sum+=n*scaled(t.ns[i]);length-=n;kv+=b*n;segments++;
  }
  return sum;
 }
 // Take the last full round before a hard cutoff, or the first
 // round reaching an arrival. No binary search or speculative bins.
 pair<int,i64> integrate(int b,i64 kv,int k,i64 arrival,i64 stop){
  auto &t=tab[b];if(t.first.empty())prepare(b);
  int i=upper_bound(t.first.begin(),t.first.end(),kv)-t.first.begin()-1;
  int count=0;i64 sum=0;calls++;
  while(count<k&&sum<arrival){
   while(t.first[i+1]<=kv)i++;
   if(!t.ns[i]){t.ns[i]=evaluate(0,0,0,b,kv);misses++;}
   i64 v=scaled(t.ns[i]);segments++;
   int n=min<i64>(k-count,(t.first[i+1]-kv+b-1)/b);
   if(n*v>=arrival-sum)n=(arrival-sum-1)/v+1;
   n=min<i64>(n,(stop-sum)/v);
   if(!n)break;
   count+=n;kv+=b*n;sum+=v*n;
  }
  return {count,sum};
 }
 i64 mixed(int p,int tokens,i64 pkv,int b,i64 kv){
  if(!p)return decode(b,kv,1);
  other++;
  int s=b?2:1;
  if(method==3){
   auto &v=exact[{p,tokens,int(pkv),b,int(kv)}];
   if(!v){v=evaluate(p,tokens,pkv,b,kv);novel++;}
   return scaled(v);
  }
  if(method==4){
   Cell key{};auto x=features(p,tokens,pkv,b,kv);
   for(int j=0;j<17;j++){
    auto &v=cuts[s][j];
    key[j]=lower_bound(v.begin(),v.end(),x[j])-v.begin();
   }
   key[0]=s; // rank count is always one
   auto &v=cells[key];
   if(!v){v=model[s].eval(x.data());novel++;}
   return scaled(v);
  }
  novel++;return scaled(evaluate(p,tokens,pkv,b,kv));
 }
};
