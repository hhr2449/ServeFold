#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Optional extension to sf_route20 or sf_route21, required for PD branching.
   RESET starts a new run and returns the exact length of the image in bytes.
   SAVE and LOAD also return that length. Any negative return signals failure.
   Use a stable pointer-free representation, zero bytes for a pure function. */
enum { SF21_RESET = 0, SF21_SAVE = 1, SF21_LOAD = 2 };
int32_t sf_route21_state(int32_t op, uint8_t *bytes, int32_t length);

#ifdef __cplusplus
}
#endif
