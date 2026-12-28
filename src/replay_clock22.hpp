#pragma once
#include <cmath>
#include <cstdint>
#include <stdexcept>

// AISim v0.15.0 engine/scheduler/mod.rs ForwardTime::end_ms. Duration is
// already an integer ns. End times accumulate in binary64 milliseconds.
// Round only the published timestamp, never feed it back as the next start.
struct ReplayClock22 {
 using I=std::int64_t;
 double ms=0;
 bool reached(I t)const{return ms>=double(t)/1000000.;}
 void resume(I t){if(!reached(t))ms=double(t)/1000000.;}
 I add(I charge){
  double seconds=double(charge/1000000000)+double(charge%1000000000)/1000000000.;
  // Keep the multiplication separate even when building with -march=native.
  volatile double increment=seconds*1000.;
  ms+=increment;
  double published=ms*1000000.;
  if(published>=0x1p63)throw std::overflow_error("Replay timestamp overflows ns");
  return I(std::nearbyint(published));
 }
};
