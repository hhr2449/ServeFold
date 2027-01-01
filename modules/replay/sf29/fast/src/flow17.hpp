#pragma once
// A call is submitted synchronously at LLM completion. Later submissions
// cannot displace an earlier FCFS reservation. A queued timeout uses no
// service, a running timeout releases the server immediately.
struct Tools17 {
 struct Call{int server; i64 duration,timeout;};
 struct Result{i64 start=-1,end=-1; bool timeout=false;};
 vector<Call> specs;
 vector<i64> tails;
 vector<Result> results;
 int calls=0,timeouts=0,expired=0;
 i64 max_wait=0,last=0;
 int read(istream& f){
  int server;f>>server;
  if(server==-1)return -1;
  i64 d,h;f>>d>>h;
  if(server<0||server>int(tails.size())||d<=0||h< -1)
   throw invalid_argument("invalid tool server, duration or timeout");
  if(server==int(tails.size()))tails.push_back(0);
  specs.push_back({server,d,h});
  return int(specs.size())-1;
 }
 Result submit(int id,i64 now){
  const auto& c=specs[id];
  auto& tail=tails[c.server];
  i64 start=max(now,tail);
  WideTime finish=WideTime(start)+c.duration;
  bool timeout=c.timeout>=0&&finish>WideTime(now)+c.timeout;
  i64 end=time_after(0,timeout?WideTime(now)+c.timeout:finish);
  max_wait=max(max_wait,min(start,end)-now);
  last=max(last,end);
  ++calls;timeouts+=timeout;
  if(end<=start){++expired;start=-1;}
  else tail=end;
  Result result{start,end,timeout};
  if(!results.empty())results[id]=result;
  return result;
 }
 void report(ostream& o,i64 now)const{
  if(specs.empty())return;
  o<<",\"tool_servers\":"<<tails.size()<<",\"tool_calls\":"<<calls
   <<",\"tool_timeouts\":"<<timeouts<<",\"tool_queue_timeouts\":"<<expired
   <<",\"tool_max_wait_ns\":"<<max_wait<<",\"workflow_end_ns\":"<<max(last,now);
 }
};
