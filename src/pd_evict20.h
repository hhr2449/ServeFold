#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* V20 ABI 1. One legal move evicts one complete idle prefix run. Slots
 * needed by the incoming reservation or a DMA are never offered. Entries
 * are ordered oldest first. Return a listed key, not its position. */
typedef struct {
 int32_t key;
 int32_t pages;
} SfPdVictim20;
typedef struct {
 int64_t now_ns;
 int32_t request_id;
 int32_t deficit_pages;
 int32_t count;
 const SfPdVictim20 *candidates;
} SfPdEviction20;
int32_t sf_pd_evict20(const SfPdEviction20 *view);
#ifdef __cplusplus
}
#endif
