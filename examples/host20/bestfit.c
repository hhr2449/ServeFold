#include "pd_evict20.h"

/* Prefer the smallest run that clears the deficit. If none does, make
 * as much progress as possible. Keep the older run for equal sizes. */
int32_t sf_pd_evict20(const SfPdEviction20 *view) {
    const SfPdVictim20 *best = view->candidates;
    for (int32_t i = 1; i < view->count; ++i) {
        const SfPdVictim20 *next = &view->candidates[i];
        if (best->pages < view->deficit_pages
                ? next->pages > best->pages
                : next->pages >= view->deficit_pages && next->pages < best->pages)
            best = next;
    }
    return best->key;
}
