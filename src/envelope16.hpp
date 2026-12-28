#pragma once
// Intersection of the equality clauses min(Q-u,K,g)=k over one
// transcript. u is already granted, g is the remaining request.
// At a clipped decision k<g, either Q=u+k or K=k must remain tight.
struct Envelope16 {
 int q=1,k=1,first_q=INT_MAX,first_k=INT_MAX;
 bool closed=false;
 void test(int used,int grant,int gap){
  int total=used+grant;
  q=max(q,total);k=max(k,grant);
  if(grant<gap){
   first_q=min(first_q,total);first_k=min(first_k,grant);
  }
 }
 void round(int total,bool prevent_more){
  q=max(q,total);closed|=prevent_more;
 }
 void report(ostream& o)const{
  o<<",\"budget_floor\":"<<q<<",\"chunk_floor\":"<<k
   <<",\"strict_budget\":"<<first_q<<",\"strict_chunk\":"<<first_k
   <<",\"budget_closed\":"<<closed;
 }
};
