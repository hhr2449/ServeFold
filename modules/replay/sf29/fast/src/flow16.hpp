#pragma once
#include "flow17.hpp"
// An acyclic set of possible tasks, with conditional fan-out and barriers.
// Only a released task becomes a request. A skipped predecessor resolves a
// gate but cannot produce any of its signals.
struct Flow16 {
 enum Signal{Done,OK,Fail,OnTime,Late,ToolOK,ToolTimeout};
 struct Arc{int to;Signal signal;i64 delay;};
 struct Task{
  int priority=0,boost=0,failed=0,any=0,needed=0,yes=0;
  i64 age=0,due=0,barrier=0;
  WideTime ready=0;
  vector<Arc> next;
  int call=-1;
 };
 Tools17 tools;
 vector<Task> tasks;
 vector<int> roots;
 int skipped=0,activated=0,failures=0,late=0;
 i64 reordered=0,compared=0;
 size_t resolved_bytes=0;
 bool ranked=false;
 Flow16(const string& path,const Input& in,bool details):tasks(in.rows.size()){
  ifstream f(path);f.exceptions(ios::failbit|ios::badbit);
  int rank;f>>rank;
  bool extended=rank==17;
  if(extended)f>>rank;
  ranked=rank;
  for(int i=0;i<int(tasks.size());++i){
   auto& t=tasks[i];
   f>>t.priority>>t.age>>t.boost>>t.due>>t.failed>>t.any>>t.needed;
   if(extended)t.call=tools.read(f);
   t.ready=in.rows[i].ts;
   if(!t.needed)roots.push_back(i);
   for(int j=0;j<t.needed;j++){
    int p,s;i64 delay;
    f>>p>>s>>delay;
    if(p<0||p>=i||s<0||s>ToolTimeout||delay<0)throw invalid_argument("noncausal dependency");
    if(s>=ToolOK&&tasks[p].call<0)throw invalid_argument("tool signal requires a tool");
    tasks[p].next.push_back({i,Signal(s),delay});
   }
  }
  if(details)tools.results.resize(tools.specs.size());
 }
 template<class E>void begin(E& e){
  for(int i:roots)e.events.emplace(time_after(0,tasks[i].ready),i);
  activated=roots.size();
 }
 template<class E>void order(E& e){
  auto& w=e.wait;
  if(!ranked||w.size()<2)return;
  auto key=[&](int j){
   const auto& t=tasks[j];
   i64 a=e.qs[j].ts;
   return tuple(t.priority-(e.m.now-a>=t.age?t.boost:0),a,j);
  };
  auto less=[&](int a,int b){++compared;return key(a)<key(b);};
  if(!is_sorted(w.begin(),w.end(),less)){sort(w.begin(),w.end(),less);++reordered;}
 }
 template<class E>void finish(E& e,int id){
  auto& t=tasks[id];auto now=e.m.now;
  bool overdue=now-e.qs[id].ts>t.due;
  late+=overdue;failures+=t.failed;
  Tools17::Result tool;
  if(t.call>=0&&!t.failed)tool=tools.submit(t.call,now);
  if(t.next.empty())return;
  // Propagate absent branches in topological order of readiness. A join
  // never fires before all parents have resolved, including skipped ones.
  vector<int> resolved{id};
  for(size_t j=0;j<resolved.size();j++){
   for(auto [v,s,d]:tasks[resolved[j]].next){
    auto& to=tasks[v];
    bool from_tool=s>=ToolOK&&tool.end>=0;
    bool active=j==0&&(s==Done||(s==OK&&!t.failed)||(s==Fail&&t.failed)||
                       (s==OnTime&&!overdue)||(s==Late&&overdue)||
                       (from_tool&&(s==ToolTimeout)==tool.timeout));
    // Even a mismatch is not observable before the tool returns. A skipped
    // parent passes on its barrier, never its release floor or edge delays.
    i64 at=j?tasks[resolved[j]].barrier:(from_tool?tool.end:now);
    to.barrier=max(to.barrier,at);
    if(active){++to.yes;to.ready=max(to.ready,WideTime(at)+d);}
    else if(!to.any)to.yes=INT_MIN;
    if(--to.needed)continue;
    if(to.yes>0){
     e.events.emplace(max(to.barrier,time_after(0,to.ready)),v);++activated;
    }else{
     ++skipped;resolved.push_back(v);
    }
   }
  }
  resolved_bytes=max(resolved_bytes,resolved.capacity()*sizeof(int));
 }
 size_t save_tools(const string& path)const{
  if(tools.results.empty())return 0;
  ofstream out(path.substr(0,path.size()-4)+".tools.csv",ios::binary);
  out.exceptions(ios::failbit|ios::badbit);
  out<<"id,tool_start_ns,tool_end_ns,tool_status\n";
  for(int i=0;i<int(tasks.size());++i)if(tasks[i].call>=0){
   auto& r=tools.results[tasks[i].call];
   if(r.end>=0)out<<i<<','<<r.start<<','<<r.end<<','<<(r.timeout?"timeout":"ok")<<'\n';
  }
  size_t bytes=out.tellp();out.close();
  return bytes;
 }
 void report(ostream& o,i64 now)const{
  tools.report(o,now);
  o<<",\"activated\":"<<activated<<",\"skipped_tasks\":"<<skipped
   <<",\"task_failures\":"<<failures<<",\"task_late\":"<<late
   <<",\"wait_reorders\":"<<reordered<<",\"priority_comparisons\":"<<compared;
 }
};
