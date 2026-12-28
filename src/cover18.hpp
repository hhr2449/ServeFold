// Ordered cells share input, clock, dispatcher, admission and feedback.
// No claimed reuse across a change of these parameters.
struct Box18 {
 int b0,b1,q0,q1,k0,k1,c0,c1;
 bool contains(const Conf& x)const{
  return x.batch>=b0&&x.batch<=b1&&x.budget>=q0&&x.budget<=q1
    &&x.chunk>=k0&&x.chunk<=k1&&x.cap>=c0&&x.cap<=c1;
 }
};
// Two intervals characterize the exact inverse image of a routing tape:
// just the actors it used, or any nonempty suffix of additional cold actors.
struct Range18 {
 i64 low=0,high=INT_MAX;
 void constrain(int picked,int hit,i64 load,int least){
  if(hit<0||picked!=hit){
   if(picked!=least)high=-1;
   else if(hit>=0)high=min(high,load-1);
  }else if(picked!=least)low=max(low,load);
 }
 bool accepts(int x)const{return low<=x&&x<=high;}
};
struct Bands18 {
 Range18 tight,spare;
 int active=0;
 void apply(int picked,int hit,i64 load,int least,int cold){
  spare.constrain(picked,hit,load,cold);
  if(picked==active){
   ++active;tight=spare;
  }else tight.constrain(picked,hit,load,least);
 }
 bool accepts(int n,int limit)const{
  return n>=active&&(n==active?tight:spare).accepts(limit);
 }
};
struct Surface18 {
 int source;
 vector<Box18> boxes;
 Bands18 bands;
 bool contains(const vector<Conf>& cell,int limit)const{
  if(bands.active){
   if(!bands.accepts(cell.size(),limit))return false;
  }else if(cell.size()!=boxes.size())return false;
  for(size_t i=0;i<boxes.size();++i)if(!boxes[i].contains(cell[i]))return false;
  return true;
 }
};
struct Catalog18 {
 vector<Surface18> entries;
 size_t storage=0;
 bool served(int k,const vector<Conf>& cfg,int limit)const{
  for(auto& x:entries)if(x.contains(cfg,limit)){
   cout<<"{\"ordinal\":"<<k<<",\"reuse_of\":"<<x.source<<"}\n";
   return true;
  }
  return false;
 }
 void add(int k,const vector<Box18>& proof,Bands18 bands){
  entries.push_back({k,proof,bands});
  storage+=capacity_bytes(entries.back().boxes);
 }
 size_t bytes()const{return storage+capacity_bytes(entries);}
};
