#include "pd_evict20.h"
int32_t sf_pd_evict20(const SfPdEviction20 *view) {
    return view->candidates[view->count - 1].key;
}
