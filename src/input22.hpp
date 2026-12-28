#pragma once
#ifdef SF_ROUTING18
#include "kernel.hpp"
#include <bit>
#include <cstring>
#include <filesystem>

// The remaining KV methods still index Input::rows directly.
inline bool supports22(string_view method){
 return !method.starts_with("kv-")||method=="kv-index"||method=="kv-cover"||
        method=="kv-width"||method=="kv-guard"||method=="kv-price"||method=="kv-prices";
}

namespace input22 {
static_assert(endian::native==endian::little&&sizeof(int)==4&&sizeof(Arrival16)==16);

// Keep a bounded read buffer even on traces larger than the memory budget.
// One call can borrow at most one path (32767 run IDs for 16-token pages).
struct Reader {
 ifstream file;
 vector<char> block;
 size_t pos=0,end=0;
 i64 unread;
 explicit Reader(const string& name):file(name,ios::binary|ios::ate){
  if(!file)throw runtime_error(name);
  file.exceptions(ios::failbit|ios::badbit);
  unread=file.tellg();
  file.seekg(0);
  block.resize(min<i64>(unread,1<<20));
 }
 i64 left()const{return unread+i64(end-pos);}
 const char* take(size_t n){
  if(n>end-pos){
   if(i64(n)>left())throw invalid_argument("truncated KVT1");
   end-=pos;
   if(end)memmove(block.data(),block.data()+pos,end);
   pos=0;
   size_t read=min<size_t>(unread,block.size()-end);
   file.read(block.data()+end,read);unread-=read;end+=read;
  }
  auto p=block.data()+pos;pos+=n;return p;
 }
 template<class T>T get(){
  T value;
  memcpy(&value,take(sizeof(T)),sizeof(T));
  return value;
 }
};

struct Metadata {
 int apc=0,longest=0,outside=0,first_id=-1;
 i64 first=-1,last=-1,prompts=0,outputs=0;
 vector<unsigned char> mask;
 vector<u32> lengths;
 void emit(ostream& out,const Input& a)const{
  out<<"{\"requests\":"<<a.count()<<",\"shared_ids\":"<<a.ids
     <<",\"widths\":"<<a.widths.size()<<",\"apc\":"<<apc
     <<",\"tree_rows\":0,\"page_size\":"<<P<<",\"longest\":"<<longest
     <<",\"min_pages\":"<<pages(longest)<<",\"prompt_tokens\":"<<prompts
     <<",\"output_tokens\":"<<outputs<<",\"first\":"<<first<<",\"last\":"<<last
     <<",\"outside\":"<<outside<<",\"first_id\":";
  if(first_id<0)out<<"null";else out<<first_id;
  out<<",\"longest_total\":"<<longest+1<<",\"mask_bytes\":"<<(a.count()+7u)/8<<"}\n";
 }
};

// Inspect and replay share one decoder. The inspector retains no arrivals
// or paths. For external rows, all words beyond 28 bytes/row are run IDs.
template<bool Keep>
bool read(Input& a,const string& path,int apc,Metadata& m,bool mask=false,bool lengths=false){
 if(!path.ends_with(".kvt"))return false;
 auto start=Clock::now();
 Reader f(path);
 int magic=f.get<int>();
 if(magic==0x3554564b)return false; // KVT5 has partial runs and merge flags.
 m.apc=f.get<int>();a.ids=f.get<int>();
 int groups=f.get<int>();
 check_pages(magic,a.ids,groups);
 if((m.apc!=0&&m.apc!=1)||(apc>=0&&m.apc!=apc))
  throw invalid_argument("invalid or mismatched APC");
 if(groups<0||a.ids<groups||(!m.apc&&a.ids)||f.left()<4LL*groups+4)
  throw invalid_argument("invalid KVT1 group count");
 a.widths.reserve(groups);
 i64 ids=0;
 for(int i=0;i<groups;++i){
  int w=f.get<int>();
  if(w<=0||w>32768)throw invalid_argument("invalid KVT1 run width");
  ids+=w;a.widths.push_back(w);
 }
 if(ids!=a.ids)throw invalid_argument("KVT1 shared page count mismatch");
 int n=f.get<int>();
 if(n<=0||f.left()<28LL*n||f.left()%4)throw invalid_argument("invalid KVT1 record length");
 i64 words=(f.left()-28LL*n)/4;
 if constexpr(Keep){
  if(words>UINT32_MAX)return false;
  a.resident.reserve(n);
  if(groups){
   a.offsets22.reserve(size_t(n)+1);a.offsets22.push_back(0);
   a.runs22.reserve(words);
  }
 }else{
  if(mask)m.mask.resize((n+7u)/8);
  if(lengths)m.lengths.reserve(n);
 }
 vector<int> parent(groups,-2),target;
 int trees=0;
 struct Record {Arrival16 row;int tree,edges;};
 static_assert(sizeof(Record)==24);
 for(int i=0;i<n;++i){
  auto [row,tree,edges]=f.get<Record>();
  auto [t,p,d]=row;
  if(t<0||p<=0||d<=0||i64(p)+d>524288)
   throw invalid_argument("invalid request at row "+to_string(i));
  if(tree==-1){
   if(edges||t<m.last)throw invalid_argument("edges or unsorted arrival on external row "+to_string(i));
   if(!i)m.first=t;
   m.last=t;
  }else{
   // A valid task graph goes back to the general decoder. Check references
   // before fallback, including a child with parents in distinct trees.
   if(tree<0||tree>trees||edges<0||12LL*edges+4>f.left())
    throw invalid_argument("invalid KVT1 tree or edge count");
   if(tree==trees)++trees;
   if(edges&&target.empty())target.assign(n,-1);
   for(int j=0;j<edges;++j){
    int child=f.get<int>();
    i64 delay=f.get<i64>();
    if(child<=i||child>=n||delay<0||(target[child]>=0&&target[child]!=tree))
     throw invalid_argument("invalid KVT1 successor");
    target[child]=tree;
   }
  }
  if(!target.empty()&&target[i]>=0&&target[i]!=tree)throw invalid_argument("cross-tree KVT1 edge");
  int count=f.get<int>(),limit=(p+d-1)/P;
  if(count<0||count>limit||count>groups||count>words)
   throw invalid_argument("invalid KVT1 path length at row "+to_string(i));
  words-=count;
  if(count){
   const char* keys=f.take(4*count);
   int depth=0,above=-1;
   for(int j=0;j<count;++j){
    int key;memcpy(&key,keys+j*4,4);
    if(unsigned(key)>=unsigned(groups))throw invalid_argument("invalid KVT1 run key at row "+to_string(i));
    depth+=a.widths[key];
    if(depth>limit)throw invalid_argument("KVT1 path exceeds full pages at row "+to_string(i));
    if(parent[key]==-2)parent[key]=above;
    else if(parent[key]!=above)throw invalid_argument("inconsistent KVT1 path ancestry at row "+to_string(i));
    above=key;
    if constexpr(Keep)a.runs22.push_back({key,depth});
   }
  }
  if constexpr(Keep){
   a.resident.push_back(row);
   if(groups)a.offsets22.push_back(u32(a.runs22.size()));
  }else{
   m.longest=max(m.longest,p+d-1);m.prompts+=p;m.outputs+=d;
   if(lengths)m.lengths.push_back(d);
   if(p+d>2048){
    if(!m.outside++)m.first_id=i;
    if(mask)m.mask[i/8]|=1u<<(i%8);
   }
  }
 }
 if(f.left())throw invalid_argument("trailing KVT1 data");
 if(trees)return false;
 a.flat_count=n;
 a.read_s=chrono::duration<double>(Clock::now()-start).count();
 return true;
}

template<class T>void write(const string& path,const vector<T>& v){
 ofstream file(path,ios::binary);
 file.exceptions(ios::failbit|ios::badbit);
 file.write(reinterpret_cast<const char*>(v.data()),v.size()*sizeof(T));
 file.close();
}
}

inline bool compact22(Input& a,const string& path,bool apc){
 Input data;
 input22::Metadata m;
 if(!input22::read<true>(data,path,apc,m))return false;
 a=move(data);return true;
}

inline bool inspect22(const string& path,ostream& out,const string& mask="-",const string& lengths="-"){
 Input a;
 input22::Metadata m;
 if(!input22::read<false>(a,path,-1,m,mask!="-",lengths!="-"))return false;
 auto clashes=[](const string& x,const string& y){
  return x!="-"&&y!="-"&&(x==y||(filesystem::exists(x)&&filesystem::exists(y)&&filesystem::equivalent(x,y)));
 };
 if(clashes(mask,path)||clashes(lengths,path)||clashes(mask,lengths))
  throw invalid_argument("KVT1 input and inspection files must be distinct");
 if(mask!="-")input22::write(mask,m.mask);
 if(lengths!="-")input22::write(lengths,m.lengths);
 m.emit(out,a);
 return true;
}
#endif
