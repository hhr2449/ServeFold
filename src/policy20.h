#ifndef SERVEFOLD_POLICY20_H
#define SERVEFOLD_POLICY20_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* ABI v1. Synchronous, in-process, Linux. Views are read-only temporary
   snapshots. Callback arrays have exactly count elements. IDs are zero based.
   No output limit, future arrival, next completion or mutable engine handle. */
typedef struct {
    int32_t id, prompt, generated, context, preemptions;
    int64_t sent_ns;
} sf20_request;

typedef struct {
    int64_t round, now_ns;
    int32_t count, budget, chunk, free_pages, waiting;
    const sf20_request *running;
} sf20_round;

typedef struct {
    int32_t id, tokens;
} sf20_grant;

/* Permute the current running set. Grant 1..min(chunk, prompt+generated-
   context, remaining budget) tokens to each request until exhausted. Only
   the residual suffix may have zero. Grants must fit without preemptions.
   chunk == 0 means uncapped. Return zero on success. */
int sf20_schedule(const sf20_round *view, sf20_grant *plan);

typedef struct {
    int64_t round, now_ns;
    sf20_request head;
    int32_t running, waiting, room, free_pages;
    int32_t hit_pages, pinned_pages, grant;
} sf20_candidate;

/* Called only for the FCFS head after mandatory capacity checks. Return
   1 to admit or 0 to defer until the next round. No deferral when idle. */
int sf20_admit(const sf20_candidate *view);

typedef struct {
    int32_t prompt, generated, context, tokens;
} sf20_shape;

typedef struct {
    int32_t count;
    const sf20_shape *rows;
} sf20_batch;

typedef struct {
    int64_t ns;
    int32_t covered;
} sf20_cost;

/* Set positive total ns and a 0/1 calibration coverage indicator.
   Return zero on success. An uncovered estimate is still charged. */
int sf20_predict(const sf20_batch *batch, sf20_cost *cost);

#ifdef __cplusplus
}
#endif
#endif
