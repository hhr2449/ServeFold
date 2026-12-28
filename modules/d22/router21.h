#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Borrowed for one synchronous call. Only workers accepting this prompt
   in the current tenant/model pool are listed. Return a global worker ID,
   not a position in the list. No KV, completion or future step data. */
typedef struct {
    int64_t unfinished;
    int32_t worker;
} SFWorker21;

/* With --first-dispatch-id, id in both callbacks is the first dispatch_id
   observed for this logical request in this arm, including on retries.
   Decisions, audit records and override targets still use logical IDs. */
typedef struct {
    int64_t send_ns, sample_ns;
    int32_t dispatch_id, id, attempt, prompt, tenant, model, count;
    const SFWorker21 *workers;
} SFRoute21;

int32_t sf_route21(const SFRoute21 *view);

/* Optional synchronous notification after the accepted assignment.
   This carries the current decision only, before the next proposal. */
typedef struct {
    int64_t send_ns;
    int32_t dispatch_id, id, attempt, prompt, proposed, actual;
} SFAssignment21;

void sf_route21_assigned(const SFAssignment21 *assignment);

#ifdef __cplusplus
}
#endif
