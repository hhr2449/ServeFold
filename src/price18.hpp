#pragma once
// A cut is the point p/q, or the position immediately to its right.
// Intervals are left closed and right open in this order. Thus [x,x+)
// owns precisely the tie point. 1/0 is an exclusive sentinel.
struct Cut18 {
 int p=0,q=1;
 bool after=false;
 bool operator<(Cut18 b)const{
  i64 d=i64(p)*b.q-i64(q)*b.p;
  return d?d<0:after<b.after;
 }
 friend ostream& operator<<(ostream& os,Cut18 c){
  return os<<'['<<c.p<<','<<c.q<<','<<int(c.after)<<']';
 }
};
struct Interval18 {
 Cut18 lo{},hi{1,0,false};
 bool empty()const{return !(lo<hi);}
 // Winner w beats x exactly when lambda * dh >= du (strict for w>x).
 void compare(int dh,int du,bool strict){
  if(dh>0)lo=max(lo,Cut18{du,dh,strict});
  else if(dh<0)hi=min(hi,Cut18{-du,-dh,!strict});
  else if(du>0||(du==0&&strict))hi={};
 }
 friend ostream& operator<<(ostream& os,const Interval18& r){
  return os<<'['<<r.lo<<','<<r.hi<<']';
 }
};
struct Bid18 {
 int hit,load;
 bool beats(Bid18 incumbent,Cut18 price)const{
  i64 diff=i64(price.p)*(hit-incumbent.hit)-i64(price.q)*(load-incumbent.load);
  return diff?diff>0:price.after&&hit>incumbent.hit;
 }
};
