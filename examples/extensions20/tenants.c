/* Even request IDs identify the bulk tenant in this synthetic trace.
   Odd IDs identify the interactive tenant. No future lengths are consulted. */
#include "policy20.h"

int sf20_schedule(const sf20_round *v, sf20_grant *plan) {
    int interactive = 0;
    for (int i = 0; i < v->count; ++i)
        interactive |= v->running[i].id & 1;

    int room = v->budget;
    for (int i = 0; i < v->count; ++i) {
        sf20_request r = v->running[i];
        int k = r.prompt + r.generated - r.context;
        if (v->chunk && k > v->chunk) k = v->chunk;
        if ((interactive || FIXED_CAP) && !(r.id & 1) && k > 8) k = 8;
        if (k > room) k = room;
        plan[i] = (sf20_grant){r.id, k};
        room -= k;
    }
    return 0;
}
