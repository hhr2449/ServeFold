#pragma once
// Same four p90 / deadline checks used by compact_baseline/grid/score.py.
// The caller requests planning only on task graphs with no cancellations.
template<class Q>
size_t plan_grid(ostream& o,const Input& in,const Q& qs,const Conf& c,i64 ttft){
 vector<i64> finish(in.size.size()),jct;
 for(const auto&r:qs){
  int t=in.rows[r.id].tree;
  if(t<0||r.end<0)throw runtime_error("planning requires complete task graphs");
  finish[t]=max(finish[t],r.end);
 }
 auto sorted=finish;
 sort(sorted.begin(),sorted.end());
 for(int i=0;i<int(finish.size());i++)
  jct.push_back(finish[i]-(i<c.lanes?0:sorted[i-c.lanes]));
 int p=(9*finish.size()-1)/10;
 nth_element(jct.begin(),jct.begin()+p,jct.end());
 auto last=sorted.back();
 bool pass=jct[p]<=c.target[0]&&sorted[p]<=c.target[1]&&last<=c.target[2]&&ttft<=c.target[3];
 o<<",\"jct\":"<<jct[p]<<",\"queued_jct\":"<<sorted[p]<<",\"all\":"<<last
  <<",\"delivered_by_deadline\":"<<upper_bound(sorted.begin(),sorted.end(),c.target[1])-sorted.begin()
  <<",\"feasible\":"<<pass;
 return (finish.capacity()+sorted.capacity()+jct.capacity())*sizeof(i64);
}
