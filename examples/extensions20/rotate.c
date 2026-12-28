/* Round-robin over the current running set. Grant at most a quarter page. */
#include "policy20.h"

int sf20_schedule(const sf20_round *round, sf20_grant *out) {
    int remaining = round->budget;
    for (int i = 0; i < round->count; ++i) {
        int at = (round->round + i) % round->count;
        const sf20_request *r = &round->running[at];
        int give = r->prompt + r->generated - r->context;
        if (give > 4) give = 4;
        if (round->chunk && give > round->chunk) give = round->chunk;
        if (give > remaining) give = remaining;
        out[i] = (sf20_grant){r->id, give};
        remaining -= give;
    }
    return 0;
}
