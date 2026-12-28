#pragma once
#include "input16.hpp"

// Keep the original KVT1 layout. The public driver uses this for flat KVT
// inspection and Azure 2024 UTC CSV, not for general quoted CSV.
struct Metadata16 {
 int n=0,longest=0;
 i64 prompts=0,outputs=0,first=-1,last=-1;
 void accept(Arrival16 r,int limit){
  auto [t,p,d]=r;
  if(t<0||t<last||p<1||d<1||p>limit||d>limit-p||n==INT_MAX)
   throw invalid_argument("invalid length or arrival at row "+to_string(i64(n)+1));
  if(!n)first=t;
  longest=max(longest,p+d-1);++n;last=t;prompts+=p;outputs+=d;
 }
 void emit(bool apc,i64 origin=-1){
  if(!n)throw invalid_argument("empty workload");
  cout<<"{\"requests\":"<<n<<",\"shared_ids\":0,\"widths\":0,\"apc\":"<<apc
      <<",\"tree_rows\":0,\"page_size\":"<<P<<",\"longest\":"<<longest
      <<",\"min_pages\":"<<pages(longest)<<",\"prompt_tokens\":"<<prompts
      <<",\"output_tokens\":"<<outputs<<",\"first\":"<<first<<",\"last\":"<<last;
  if(origin>=0)cout<<",\"origin_ns\":"<<origin<<",\"skipped\":0";
  cout<<"}\n";
 }
};

inline void inspect16(const string& name,int apc){
 Input a;
 if(!flat16(a,name,apc,false))throw invalid_argument("not flat KVT");
 Metadata16 meta;Flat16 src(a);
 for(int i=0;i<a.flat_count;i++)meta.accept(src.pull(),524288);
 meta.emit(apc);
}

// Private prompts: the single-request TTFT floor is monotone in p.
// A single histogram and a maximum per prompt size suffice for every
// chunk/budget pair. The global work, visits and token bounds are additive
// lower bounds on a complete replay with no cross-request reuse.
inline void bounds16(const string& path,const vector<int>& grants){
 Input a;
 if(!flat16(a,path,true,false))throw invalid_argument("private APC workload required");
 vector<int> counts(524289);
 // A lower bound may itself prove that no int64 completion is possible.
 // Preserve the exact value in the JSON consumed by the Python selector.
 vector<WideTime> floor(counts.size());
 auto decimal=[](WideTime x){
  string s;
  do{s+=char('0'+x%10);x/=10;}while(x);
  reverse(s.begin(),s.end());
  return s;
 };
 Flat16 src(a);
 auto work=[](i64 n){return 40000*n+n*(n+1)/2;};
 WideTime total=0,cut=0;
 i64 tokens=0,outputs=0,first=0,last=0;
 int longest=0;
 for(int i=0;i<a.count();i++){
  auto [t,p,d]=src.pull();
  if(!i)first=t;
  last=t;
  cut=max(cut,t-total);
  int n=p+d-1;tokens+=n;outputs+=d;
  total+=work(n);
  ++counts.at(p);longest=max(longest,p);
  floor[p]=max(floor[p],WideTime(t)+work(n)+i64(5000000)*d);
 }
 int r=a.count()/10+1,p90=longest;
 while(r>counts[p90])r-=counts[p90--];
 // extra(p,g) counts the positive multiples of g strictly below p.
 // Suffix counts and maxima allow a harmonic sweep over every grant.
 for(int p=longest-1;p>=1;--p){
  counts[p]+=counts[p+1];floor[p]=max(floor[p],floor[p+1]);
 }
 // Any N-floor(N/10) on-time first tokens include at least this much
 // work: the shortest such prompts minimize all depth counts together.
 auto shortest=[&](int depth){return max(0,counts[depth]-a.count()/10);};
 i64 pre_tokens=0;
 WideTime pre_work=0;
 for(int p=1;p<=p90;++p){
  pre_tokens+=shortest(p);pre_work+=i64(40000+p)*shortest(p);
 }
 cout<<"{\"span\":"<<last-first<<",\"pre_tokens\":"<<pre_tokens<<",\"pre_work\":"<<decimal(pre_work)
     <<",\"total\":"<<decimal(total)<<",\"tokens\":"<<tokens<<",\"first\":"<<first
     <<",\"cut\":"<<decimal(cut+total)<<",\"grants\":[";
 bool comma=false;
 for(int g:grants){
  WideTime end=floor[1];
  i64 visits=outputs,front=shortest(1);
  for(int p=1+g,extra=1;p<=longest;p+=g,++extra){
   front+=shortest(p);visits+=counts[p];end=max(end,floor[p]+i64(5000000)*extra);
  }
  if(comma)cout<<',';
  comma=true;
  cout<<'['<<g<<','<<work(p90)+i64(5000000)*(1+(p90-1)/g)<<','<<decimal(end)<<','<<visits<<','<<front<<']';
 }
 cout<<"]}\n";
}

inline int unsigned16(string_view s){
 int n;
 auto end=s.data()+s.size();
 auto [p,ec]=from_chars(s.data(),end,n);
 if(ec!=errc{}||p!=end||n<0)throw invalid_argument("invalid unsigned integer");
 return n;
}
inline i64 azure_ns(string_view stamp){
 using namespace chrono;
 if(stamp.size()<25||stamp[4]!='-'||stamp[7]!='-'||stamp[10]!=' '||
    stamp[13]!=':'||stamp[16]!=':'||!stamp.ends_with("+00:00"))
  throw invalid_argument("expected Azure UTC timestamp");
 auto v=[&](int at,int length=2){return unsigned16(stamp.substr(at,length));};
 year_month_day day{year(v(0,4)),month(v(5)),chrono::day(v(8))};
 int h=v(11),m=v(14),s=v(17);
 if(!day.ok()||v(0,4)!=2024||h>=24||m>=60||s>=60)
  throw invalid_argument("invalid Azure 2024 date or time");
 int sub=0,digits=int(stamp.size())-26;
 if(digits!=-1){
  if(stamp[19]!='.'||digits<1||digits>9)throw invalid_argument("invalid fractional seconds");
  sub=v(20,digits);
  for(int i=digits;i<9;i++)sub*=10;
 }
 return (sys_days(day).time_since_epoch().count()*86400LL+h*3600+m*60+s)*1000000000+sub;
}
inline void azure16(const string& source,const string& dest,bool apc){
 ifstream f(source,ios::binary);
 ofstream out(dest,ios::binary);out.exceptions(ios::failbit|ios::badbit);
 string line;
 getline(f,line);
 if(line!="TIMESTAMP,ContextTokens,GeneratedTokens"&&line!="TIMESTAMP,ContextTokens,GeneratedTokens\r")
  throw invalid_argument("expected Azure 2024 header");
 int hdr[5]={0x3154564b,int(apc),0,0,0};
 out.write(reinterpret_cast<char*>(hdr),sizeof(hdr));
 Metadata16 meta;
 i64 origin=-1;
 char row[28]={};
 int tree=-1;memcpy(row+16,&tree,4);
 while(getline(f,line)){
  string_view v(line);
  if(v.ends_with('\r'))v.remove_suffix(1);
  auto a=v.find(','),b=v.rfind(',');
  if(a==b)throw invalid_argument("expected three Azure columns");
  auto t=azure_ns(v.substr(0,a));
  if(!meta.n)origin=t;
  Arrival16 r{t-origin,unsigned16(v.substr(a+1,b-a-1)),unsigned16(v.substr(b+1))};
  meta.accept(r,262144);
  memcpy(row,&r,16);out.write(row,28);
 }
 if(f.bad())throw runtime_error("could not read Azure CSV");
 out.seekp(16);out.write(reinterpret_cast<char*>(&meta.n),4);out.close();
 meta.emit(apc,origin);
}
