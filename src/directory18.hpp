#pragma once
// Only used by cluster's FrontPool. Read-only remote misses must not
// populate the local directory. No reference survives an insertion.
inline const bool sparse18=getenv("SERVEFOLD_SPARSE")&&string_view(getenv("SERVEFOLD_SPARSE"))=="1";
template<class T>class Directory18 {
 struct Entry {int key=-1; T value{};};
 vector<T> dense;
 vector<Entry> slots;
 size_t used=0,length=0;
 size_t find(int g)const{
  size_t mask=slots.size()-1;
  size_t i=(uint32_t(g)*2654435761u)&mask;
  while(slots[i].key!=-1&&slots[i].key!=g)i=(i+1)&mask;
  return i;
 }
 void grow(){
  vector<Entry> next(max<size_t>(8,2*slots.size()));
  slots.swap(next);
  for(auto& e:next)if(e.key>=0)slots[find(e.key)]=e;
 }
public:
 explicit Directory18(size_t n=0){resize(n);}
 void resize(size_t n){length=n;if(!sparse18)dense.resize(n);}
 size_t size()const{return length;}
 size_t bytes()const{return dense.capacity()*sizeof(T)+slots.capacity()*sizeof(Entry);}
 T& operator[](int g){
  if(!sparse18)return dense[g];
  if(slots.empty())grow();
  auto i=find(g);
  if(slots[i].key<0){
   if(3*used>=2*slots.size()){grow();i=find(g);}
   slots[i].key=g;++used;
  }
  return slots[i].value;
 }
 const T& operator[](int g)const{
  static const T zero{};
  if(!sparse18)return dense[g];
  if(slots.empty())return zero;
  auto& e=slots[find(g)];
  return e.key<0?zero:e.value;
 }
};
