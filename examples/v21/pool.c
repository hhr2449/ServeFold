#include "router21.h"
#include "plugin_state.hpp"
#include <string.h>
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif

// Exact offered IDs, approximate P queues. Small mixed domain uses least.
// The other six lanes use the configured prompt work per visible token.
static int64_t ready[8];
EXPORT int32_t sf_route21(const SFRoute21 *v) {
    int32_t best=-1;
    int64_t value=0;
    for (int i=0;i<v->count;++i) {
        const SFWorker21 *w=v->workers+i;
        const int p=w->worker;
        if (p<0 || p>=8) return -1;
        int64_t estimate=w->unfinished;
        if (p>=2) estimate=ready[p]>v->send_ns?ready[p]:v->send_ns;
        if (best<0 || estimate<value || (estimate==value && p<best)) {
            value=estimate;
            best=p;
        }
    }
#ifndef SF_ASSIGNMENTS
    if (best>=2) {
        int64_t n=v->prompt;
#ifdef SF_PROMPT_NS
        ready[best]=value+n*SF_PROMPT_NS;
#else
        ready[best]=value+n*(n+1)/2;
#endif
    }
#endif
    return best;
}

#ifdef SF_ASSIGNMENTS
EXPORT void sf_route21_assigned(const SFAssignment21 *a) {
    const int p=a->actual;
    if (p<2) return;
    const int64_t n=a->prompt;
    const int64_t start=ready[p]>a->send_ns ? ready[p] : a->send_ns;
#ifdef SF_PROMPT_NS
    ready[p]=start+n*SF_PROMPT_NS;
#else
    ready[p]=start+n*(n+1)/2;
#endif
}
#endif

EXPORT int32_t sf_route21_state(int32_t op,uint8_t *bytes,int32_t length) {
    if (op==SF21_RESET) memset(ready,0,sizeof ready);
    else if (length!=sizeof ready) return -1;
    else if (op==SF21_SAVE) memcpy(bytes,ready,sizeof ready);
    else if (op==SF21_LOAD) memcpy(ready,bytes,sizeof ready);
    else return -1;
    return sizeof ready;
}
