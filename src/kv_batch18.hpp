// Included inside Fleet. Only pages visible to Local17::resident matter.
 i64 kv_batches=0,kv_reused=0;
 size_t kv_batch_bytes=0;
 bool same_kv_path(int i,int j)const{
  if constexpr(!Local17<M>::shared)return true;
  const auto& x=a.rows[i];
  const auto& y=a.rows[j];
  int end=min(x.shared,(x.p-1)/P);
  if(end!=min(y.shared,(y.p-1)/P))return false;
  for(int k=0,pos=0;pos<end;++k){
   auto u=x.runs[k],v=y.runs[k];
   pos=min(end,u.end);
   if(u.key!=v.key||pos!=min(end,v.end))return false;
  }
  return true;
 }
 void kv_batch(){
  vector<Event> heap;
  auto later=[&](Event x,Event y){++comparisons;return x>y;};
  i64 last=-1;
  for(int i=0,n=a.count();i<n;){
   auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(s!=last){progress(s);last=s;}
   int hi=i+1;
   while(hi<n&&opt.sample(arrival17(a,hi).ts)==s&&same_kv_path(i,hi))++hi;
   if(hi==i+1){
    int j=select(i,s);
    actors[j]->attach(i,row);
    ++i;continue;
   }
   ++kv_batches;kv_reused+=hi-i-1;decisions+=hi-i;
   // No launch at or after s is visible. Attaching a row changes only
   // its owner's unfinished count among the routing scores.
   heap.clear();
   int longest=-1;
   for(int j=0;j<count;++j){
    auto& x=*actors[j];
    int hit=x.resident(i);
    if(hit>longest){longest=hit;heap.clear();}
    if(hit==longest)heap.emplace_back(x.unfinished(s),j);
   }
   comparisons+=count-1;
   make_heap(heap.begin(),heap.end(),later);
   for(;i<hi;++i){
    int j=heap.front().second;
    if(routes.is_open())log_route(i,s,j,longest,actors[j]->unfinished(s));
    actors[j]->attach(i,arrival17(a,i));
    if(i+1==hi||heap.size()==1)continue;
    pop_heap(heap.begin(),heap.end(),later);
    ++heap.back().first;
    push_heap(heap.begin(),heap.end(),later);
   }
  }
  kv_batch_bytes=capacity_bytes(heap);
 }
