#pragma once
#include "kernel.hpp"
#include <list>
#include <unordered_map>

namespace pd17 {

struct Job {
 Arrival16 a;
 int id,p,d=-1,pos=0,hit=0;
 i64 admit,first=-1,reserve=-1,start=-1,ready=-1,decode=-1;
 int prompt()const{return pages(a.p);}
 int full()const{return pages(a.p+a.d-1);}
};

// A miss owns private destination pages until the whole DMA commits.
// Another overlapping copy may have published the same key in the meantime.
struct Prefixes {
 struct Block {int refs=0; list<int>::iterator age;};
 struct Match {int pages=0,shared=0;};
 unordered_map<int,Block> active;
 list<int> idle;
 int pinned=0,kept=0,peak=0;
 size_t peak_keys=0;
 i64 evicted=0,duplicate=0;
 Match lookup(const vector<Run>& path) const{
  Match m;
  for(auto [key,end]:path){
   auto it=active.find(key);
   if(it==active.end())break;
   if(it->second.refs)m.shared+=end-m.pages;
   m.pages=end;
  }
  return m;
 }
 void reserve(const vector<Run>& path,const vector<int>& width,Match m,int need,int cap){
  for(auto [key,end]:path){
   if(end>m.pages)break;
   auto& b=active.at(key);
   if(!b.refs++){
    idle.erase(b.age);
    kept-=width[key];
   }
  }
  pinned+=need-m.shared;
  peak=max(peak,pinned);
  while(pinned+kept>cap){
   int key=idle.front();
   idle.pop_front();
   active.erase(key);
   kept-=width[key];
   evicted+=width[key];
  }
 }
 // Return redundant reservations only after the later transfer is complete.
 void commit(const vector<Run>& path,const vector<int>& width,int hit){
  for(auto [key,end]:path)if(end>hit){
   auto [it,fresh]=active.try_emplace(key);
   auto& b=it->second;
   if(!fresh){
    duplicate+=width[key];
    if(!b.refs){
     idle.erase(b.age);
     kept-=width[key];
    }else pinned-=width[key];
   }
   ++b.refs;
  }
  peak_keys=max(peak_keys,active.size());
 }
 void release(const vector<Run>& path,const vector<int>& width,int total){
  int shared=path.empty()?0:path.back().end;
  pinned-=total-shared;
  for(auto i=path.rbegin();i!=path.rend();++i){
   auto& b=active.at(i->key);
   if(!--b.refs){
    idle.push_back(i->key);
    b.age=prev(idle.end());
    kept+=width[i->key];
    pinned-=width[i->key];
   }
  }
 }
};

// Single serial link. Only the head command can release a source page.
// All later commands already have their src/dst, start and finish in Job.
struct Link {
 deque<Job*> queue;
 int left=0;
 i64 tail=0,setup,delta;
 i64 busy=0,count=0,copied=0,peak=0,updates=0,visits=0;
 bool atomic;
 void submit(Job& j,i64 now){
  int n=j.prompt()-j.hit;
  assert(n>0);
  j.start=max(now,tail);
  i64 cost=setup+n*delta;
  j.ready=tail=time_after(j.start,cost);
  busy+=cost;
  copied+=n;
  ++count;
  if(queue.empty())left=n;
  queue.push_back(&j);
  peak=max(peak,i64(queue.size()));
 }
 // gap is the minimum release that could unblock the source's FCFS head.
 // A busy source cannot read capacity until its own scheduled boundary.
 i64 next(bool by_page,int gap) const{
  auto& j=*queue.front();
  if(atomic)return j.ready;
  if(by_page)gap=1;
  if(gap<=0||gap>=left)return j.ready;
  return j.ready-(left-gap)*delta;
 }
 // Advance to any intervening read in O(1), including before startup.
 template<class Sources>
 Job* advance(i64 t,Sources& sources){
  ++visits;
  Job* j=queue.front();
  int pending=0;
  if(t<j->ready){
   if(atomic||t<=j->start+setup)return nullptr;
   pending=int((j->ready-t+delta-1)/delta);
   if(pending==left)return nullptr;
  }
  ++updates;
  auto& source=sources[j->p];
  source.used-=left-pending;
  left=pending;
  if(left)return nullptr;
  queue.pop_front();
  if(!queue.empty())left=queue.front()->prompt()-queue.front()->hit;
  --source.outstanding;
  return j;
 }
};

// Work is measured in service nanoseconds multiplied by lcm(1..channels).
// A job consumes exactly scale/m units per wall-clock ns while m slots run.
// All pages use the same period H in service coordinates, even across changes
// in concurrency. No page key, rate history or predicted wall deadline needed.
struct Sharing {
 enum Method { Detail, Bisect, Bound, Phase } method=Phase;
 static constexpr int limit=16;
 struct Lane {
  Job* job;
  WideTime first,end,bucket;
  i64 residue;
  int pages,released=0;
 };
 int channels=1;
 vector<Lane> lanes;
 i64 scale=1,period=0;
 WideTime progress=0,edge=0;
 i64 changes=0,queries=0,groups=0,divisions=0,trials=0,reads=0,suppressed=0;
 void init(int n,i64 delta,const string& name){
  if(n<1||n>limit)throw invalid_argument("PD channels must be 1..16");
  channels=n;
  if(name=="page")method=Detail;
  else if(name=="bisect")method=Bisect;
  else if(name=="bound")method=Bound;
  else if(name!="phase")throw invalid_argument("expected page, bisect, bound or phase");
  for(int i=1;i<=n;++i)scale=lcm(scale,i64(i));
  period=delta*scale;
 }
 void submit(Link& link,Job& j){
  link.queue.push_back(&j);
  ++link.count;
  link.copied+=j.prompt()-j.hit;
  link.peak=max(link.peak,i64(link.queue.size()+lanes.size()));
 }
 template<class S>void start(S& s){
  auto& link=s.link;
  while(!link.queue.empty()&&int(lanes.size())<channels){
   auto* j=link.queue.front();
   link.queue.pop_front();
   j->start=s.now;
   int n=j->prompt()-j->hit;
   WideTime first=progress+link.setup*scale+period;
   lanes.push_back({j,first,first+WideTime(n-1)*period,first/period,i64(first%period),n});
   ++s.src[j->p].sending;
   s.src[j->p].wake=0;
   s.log('L',j->id);
  }
 }
 // Upper reservations include partially transmitted pages. Only the source
 // needs their count, and only at a real admission or a capacity query.
 int sent(const Lane& a,WideTime point){
  ++reads;
  if(point<a.first)return 0;
  ++divisions;
  return int((point-a.first)/period)+1;
 }
 using Group=array<const Lane*,limit>;
 WideTime bisect(const Group& group,int n,int k,WideTime bound){
  // Nothing after the first departure can matter to this prediction.
  int possible=0,live=0;
  for(int i=0;i<n&&group[i]->first<bound;++i){
   possible+=sent(*group[i],bound);
   ++live;
  }
  if(possible<k)return bound;
  if(group[0]->first==group[live-1]->first)
   return group[0]->first+WideTime((k-1)/live)*period;
  i64 rate=scale/i64(lanes.size());
  i64 lo=1,hi=i64((bound-progress+rate-1)/rate);
  while(lo<hi){
   ++trials;
   i64 m=lo+(hi-lo)/2;
   WideTime at=progress+WideTime(m)*rate;
   int sum=0;
   for(int i=0;i<live&&sum<k;++i)sum+=sent(*group[i],at);
   if(sum>=k)hi=m;
   else lo=m+1;
  }
  // The crossing lies strictly after tick lo-1. If a foreign slot
  // changes its rate before then, this bound still never wakes late.
  return progress+WideTime(lo-1)*rate+1;
 }
 // For m trains started by bucket q, the count *before* q is
 // m*q - sum(start buckets). Later trains enter iff their bucket <= q.
 // One rank of the corresponding residues selects the exact page.
 WideTime phase(const Group& group,int n,int k){
  array<i64,limit> residues;
  WideTime numerator=k-1;
  int m=0;
  for(;m<n;++m){
   auto& x=*group[m];
   if(m&&m*x.bucket>numerator)break;
   numerator+=x.bucket;
   residues[m]=x.residue;
  }
  ++divisions;
  int r=int(numerator%m);
  nth_element(residues.begin(),residues.begin()+r,residues.begin()+m);
  return (numerator/m)*period+residues[r];
 }
 // Cache in service coordinates. An unrelated job can change the rate
 // but cannot alter the page sequence or the number of required releases.
 // A negative answer means the blocked source cannot admit its FCFS head.
 template<class Source>int credit(int id,Source& src,int gap){
  if(method==Detail)return 0;
  if(src.active.empty()&&gap==src.gap&&src.wake>progress){
   ++suppressed;
   return -1;
  }
  Group group;
  int n=0,paid=0,total=0;
  WideTime first=0,bound=0;
  ++divisions;
  WideTime bucket=progress/period;
  i64 residue=i64(progress%period);
  for(auto& a:lanes)if(a.job->p==id){
   ++reads;
   int marked=progress<a.first?0:int(bucket-a.bucket)+(residue>=a.residue);
   WideTime next=a.first+WideTime(marked)*period;
   if(!n||a.end<bound)bound=a.end;
   if(!n||next<first)first=next;
   group[n++]=&a;
   paid+=marked;
   total+=a.pages;
  }
  assert(n==src.sending);
  src.wake=0;
  if(!src.active.empty()||paid>=gap)return paid;
  src.gap=gap;
  src.wake=bound;
  if(gap>=total)return -1;
  ++queries;
  if(n==1)src.wake=group[0]->first+WideTime(gap-1)*period;
  else{
   ++groups;
   WideTime target;
   if(method==Bound)target=first+WideTime((gap-paid-1)/n)*period;
   else if(method==Bisect)target=bisect(group,n,gap,bound);
   else target=phase(group,n,gap);
   src.wake=min(bound,target);
  }
  return -1;
 }
 template<class S>i64 next(S& s,i64 event){
  edge=lanes.front().end;
  WideTime wake=edge;
  for(auto& x:lanes){
   WideTime at=method==Detail&&!s.link.atomic?x.first+WideTime(x.released)*period:x.end;
   edge=min(edge,at);
   auto deadline=s.src[x.job->p].wake;
   if(deadline)wake=min(wake,deadline);
  }
  wake=min(wake,edge);
  assert(wake>progress);
  i64 rate=scale/i64(lanes.size());
  WideTime distance=(wake-progress+rate-1)/rate;
  i64 t=time_after(s.now,distance);
  if((event<0||event>t)&&progress+distance*rate<edge)++s.source_wakes;
  return t;
 }
 template<class S>void advance(S& s,i64 dt){
  auto& link=s.link;
  ++link.visits;
  link.busy+=dt;
  progress+=WideTime(dt)*(scale/i64(lanes.size()));
  if(progress<edge)return;
  size_t keep=0;
  for(auto& a:lanes){
   Job* j=a.job;
   auto& src=s.src[j->p];
   if(progress>=a.end){
    src.used-=a.pages-a.released;
    ++link.updates;
    --src.outstanding;--src.sending;
    src.wake=0;
    j->ready=s.now;
    s.commit(*j);
   }else{
    if(method==Detail&&!link.atomic&&a.first+WideTime(a.released)*period<=progress){
     --src.used;++a.released;++link.updates;
    }
    lanes[keep++]=a;
   }
  }
  lanes.resize(keep);
 }
};
} // namespace pd17
