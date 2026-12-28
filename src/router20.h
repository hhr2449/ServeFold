#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* v1.0. Borrowed for one synchronous call. Index is the worker id. */
typedef struct {
    int64_t unfinished;
    int32_t visible_prefix_pages;
} SFWorker20;
typedef struct {
    int64_t send_ns, sample_ns;
    int32_t dispatch_id, id, attempt, prompt, count;
    const SFWorker20 *workers;
} SFRoute20;
int32_t sf_route20(const SFRoute20 *view);
#ifdef __cplusplus
}
#endif
