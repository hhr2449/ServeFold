// Included inside Fleet after kv_batch18.hpp. Members arrive in ID order.
// Each generates the sorted stream (initial load + t, ID), t = 0,1,...
// A min Cartesian tree enumerates one level in ID order, pruning every
// subtree that has not yet joined. The stack also builds the right spine.
struct Levels18 {
 struct Node {int load,id,left,right;};
 vector<Node> nodes;
 vector<int> stack;
 int maximum;
 void clear(){nodes.clear();maximum=0;}
 void add(int id,int load){
  nodes.push_back({load,id,-1,-1});
  maximum=max(maximum,load);
 }
 template<class Emit>void send(int remaining,i64& comparisons,Emit emit){
  stack.clear();
  for(int j=0;j<int(nodes.size());++j){
   auto& x=nodes[j];
   while(!stack.empty()){
    ++comparisons;
    if(nodes[stack.back()].load<=x.load)break;
    x.left=stack.back();stack.pop_back();
   }
   if(!stack.empty())nodes[stack.back()].right=j;
   stack.push_back(j);
  }
  int root=stack.front(),level=nodes[root].load;
  for(;level<maximum;++level){
   stack.clear();
   int j=root;
   for(;;){
    while(j>=0){
     ++comparisons;
     if(nodes[j].load>level)break;
     stack.push_back(j);j=nodes[j].left;
    }
    if(stack.empty())break;
    j=stack.back();stack.pop_back();
    emit(nodes[j].id,level);
    if(!--remaining)return;
    j=nodes[j].right;
   }
  }
  // Once all members have joined, only complete cycles and a tail remain.
  for(;;++level)for(auto& x:nodes){
   emit(x.id,level);
   if(!--remaining)return;
  }
 }
};
void kv_level(){
 Levels18 levels;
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
  int longest=-1;
  for(int j=0;j<count;++j){
   auto& x=*actors[j];
   int hit=x.resident(i);
   if(hit>longest){longest=hit;levels.clear();}
   if(hit==longest)levels.add(j,int(x.unfinished(s)));
  }
  comparisons+=count-1;
  levels.send(hi-i,comparisons,[&](int j,int load){
   if(routes.is_open())log_route(i,s,j,longest,load);
   actors[j]->attach(i,arrival17(a,i));
   ++i;
  });
 }
 kv_batch_bytes=capacity_bytes(levels.nodes)+capacity_bytes(levels.stack);
}
