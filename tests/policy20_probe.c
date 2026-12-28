/* A separately compiled C policy recreates the builtin requests and clock.
   The test process can replace a single field with an invalid value. */
#include "policy20.h"
#include <stdlib.h>
#include <string.h>

static int inject(const char *name) {
    const char *fault = getenv("SF20_TEST_FAULT");
    return fault && !strcmp(fault, name);
}

int sf20_schedule(const sf20_round *v, sf20_grant *out) {
    int room = v->budget;
    for (int i = 0; i < v->count; ++i) {
        sf20_request r = v->running[i];
        int k = r.prompt + r.generated - r.context;
        if (v->chunk && k > v->chunk) k = v->chunk;
        if (k > room) k = room;
        out[i] = (sf20_grant){r.id, k};
        room -= k;
    }
    if (inject("unknown")) out[0].id = -1;
    if (inject("repeat") && v->count > 1) out[1].id = out[0].id;
    if (inject("empty")) out[0].tokens = 0;
    if (inject("over")) out[0].tokens = v->budget + 1;
    return inject("schedule_error");
}

int sf20_admit(const sf20_candidate *v) {
    if (inject("reject_all")) return 0;
    if (inject("bad_enum")) return 2;
    return v->grant > 0;
}

int sf20_predict(const sf20_batch *v, sf20_cost *cost) {
    int64_t ns = 5000000;
    for (int i = 0; i < v->count; ++i) {
        sf20_shape s = v->rows[i];
        for (int k = 1; k <= s.tokens; ++k) ns += 40000 + s.context + k;
    }
    cost->covered = inject("bad_coverage") ? 2 : 1;
    cost->ns = inject("zero") ? 0 : inject("overflow") ? INT64_MAX : ns;
    return inject("price_error");
}
