#pragma once
// After a launch the native pool describes its future completion. At the
// *next* launch it is safe to install the touched groups in the visible view.
// At an earlier read leave the view alone. At equality read the pool itself.
struct Commit23 {
 PageWatch18 journal;
 vector<int> changed;
 i64 updates=0,inspected=0;
 template<class X> void init(X& x,Published22& view,int groups) {
  if constexpr(X::shared){
   view.prior.resize(groups);
   journal.touched23=&changed;
   x.pool.watch=&journal;
  }
 }
 template<class X> void next(X& x,Published22& view,bool sparse,bool drain) {
  if constexpr(X::shared){
   if(drain){x.pool.watch=nullptr;return;}
   if(changed.empty())return;
   ++updates;
   if(!sparse||changed.size()>=view.prior.size()){
    view.before_step(x,view.prior.size());
    inspected+=view.prior.size();
   }else{
    const auto& pool=x.pool;
    for(int g:changed){
     int first=pool.first[g];
     if(first>=0)view.prior[g]=pool.groups[g].R;
     else{
      const auto& pages=pool.details[~first].pages;
      int n=0;
      while(n<int(pages.size())&&pages[n].first)++n;
      view.prior[g]=n;
     }
    }
    inspected+=changed.size();
   }
   changed.clear();
  }
 }
};
