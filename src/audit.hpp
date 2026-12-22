#pragma once
#include <map>
// Audit only. Canonical identifiers are (radix page, visible copy rank).
// Expand intervals in path order, evicted intervals in reverse path order.
template<class E> void audit_state(E&e){
 auto&p=e.pool;
 using M=remove_reference_t<decltype(p)>;
 using Id=uintptr_t;
 using Key=pair<int,int>;
 map<pair<int,Id>,int> rank;
 map<Key,int> refs,pins;
 map<int,int> counts;
 auto copy=[&](int k,Id b,int n){
   if(!e.in.original.empty())k=e.in.original[k];
   int j=counts[k]++;
   assert(rank.emplace(pair{k,b},j).second);
   refs[{k,j}]=n;
 };
 int owner=-1;
 auto pin=[&](int k,Id b){
  if(!e.in.original.empty())k=e.in.original[k];
  int j=rank.at({k,b});++pins[{k,j}];
  cout<<" P"<<owner<<","<<k<<","<<j;
 };
 int spare=p.unhashed;
 auto entry=[&](int k,Id b,int q,int offset){
  if(k>=0&&!e.in.original.empty())k=e.in.original[k];
  ++spare;
  if(k<0&&q==INT_MAX)cout<<" U";
  else if(k<0)cout<<" T"<<q<<","<<offset;
  else {
   int j=rank.at({k,b});
   assert(refs.at({k,j})==0);
   cout<<" L"<<k<<","<<j;
  }
 };
 cout<<"K "<<e.m.steps<<" "<<p.freeN<<" "<<p.unhashed<<" "<<p.allocs<<" "<<p.dropped<<" "<<p.pubs<<" "<<p.dups<<" "<<p.released;
 if constexpr(requires{p.for_each_copy(copy);}){
  p.for_each_copy(copy);
  for(int j:e.live){owner=j;p.for_each_hold(e.qs[j],pin);}
  p.for_each_free(entry);
 }else{
  vector<int> pos(p.keys.size());
  if constexpr(requires{p.leases;}){
   int x=0;
   for(int root=0;root<p.roots;root++){
    int start=x;
    for(int k=root;k>=0;k=p.parts[k].next){
     pos[k]=x;x+=p.parts[k].width;
     if(k>=p.roots)assert(p.parts[p.parts[k].prev].next==k);
     if(p.parts[k].next<0)assert(p.parts[root].prev==k);
    }
    assert(x-start==e.in.widths[root]);
   }
  }else iota(pos.begin(),pos.end(),0);
  for(auto chain:p.keys)for(auto b=chain.first;b;b=b->dup)
   for(int i=0;i<b->span;i++)copy(pos[b->key]+i,Id(b),b->refs);
  for(int j:e.live){
   owner=j;auto&r=e.qs[j];
   if constexpr(requires{p.leases;}){
    auto&s=p.leases[r.slot];
    if constexpr(M::recover){
     int n=0,z=0;
     for(auto edge:e.in.rows[j].runs){
      for(int k=edge.key;k>=0&&n<r.pinned_pages;k=p.parts[k].next){
       auto b=p.keys[k].first;
       if(z<int(s.pins.size())&&s.pins[z].b->key==k)b=s.pins[z++].b;
       for(int i=0;i<b->span;i++)pin(pos[k]+i,Id(b));
       n+=b->span;
      }
     }
     assert(n==r.pinned_pages&&z==int(s.pins.size()));
    }else for(auto token:s.pins){
     auto hold=p.decode(token);
     auto b=hold.b;
     while(hold.width>0){
      for(int i=0;i<b->span;i++)pin(pos[b->key]+i,Id(b));
      hold.width-=b->span;b=b->frag;
     }
     assert(!hold.width);
    }
   }else for(auto b:r.held)pin(b->key,Id(b));
  }
  map<Node*,int> tails;
  for(auto&r:e.qs)tails[&r.tail]=r.id;
  for(auto b=p.head.next;b!=&p.head;b=b->next){
   for(int i=b->span-1;i>=0;i--){
    if(b->key==-2)entry(-1,0,INT_MAX,i);
    else if(b->key<0)entry(-1,0,tails.at(b),i);
    else entry(pos[b->key]+i,Id(b),-1,-1);
   }
  }
 }
 assert(spare==p.freeN);
 for(auto [key,v]:refs){
  assert(v==pins[key]);cout<<" C"<<key.first<<","<<key.second<<","<<v;
 }
 for(auto&r:e.qs)cout<<" Q"<<r.id<<","<<r.ts<<","<<r.pending<<","<<r.ready<<","<<r.out<<","<<r.c<<","<<r.preempt;
 for(int j:e.wait)cout<<" W"<<j;
 cout<<'\n';
}
