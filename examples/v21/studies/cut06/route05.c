/* C28 so21. One active PD session, synchronous proposal -> assignment.
 * Build twice, with G05_LEAST=1 for the count-only reference or 0 for
 * stale-count ties broken by outstanding nominal prompt work.
 */
#include "router21.h"
#include "plugin_state.hpp"
#include <stdint.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif
#ifndef G05_WORKERS
#define G05_WORKERS 2
#endif
#ifndef G05_LEAST
#define G05_LEAST 0
#endif
#if G05_WORKERS < 1 || G05_WORKERS > 64 || (G05_LEAST != 0 && G05_LEAST != 1)
#error "G05_WORKERS is a global ID bound in 1..64, G05_LEAST is a bit"
#endif

enum { IMAGE_SIZE = 32 + 8 * G05_WORKERS };
struct committed {
    uint64_t next;
    int64_t send, sample, tail[G05_WORKERS];
};
struct proposal {
    int open;
    int32_t id, attempt, prompt, proposed;
    int64_t send, sample;
    uint64_t offered, zero;
};
static struct committed state;
static struct proposal pending;
static int bad;

static int32_t reject(void) {
    bad = 1;
    return -1;
}

EXPORT int32_t sf_route21(const SFRoute21 *v) {
    if (bad || pending.open || !v || v->dispatch_id < 0 ||
        (uint64_t)v->dispatch_id != state.next || v->id < 0 || v->attempt < 0 ||
        v->prompt <= 0 || v->send_ns < state.send || v->sample_ns < state.sample ||
        v->sample_ns > v->send_ns || v->count < 1 || v->count > G05_WORKERS || !v->workers)
        return reject();

    uint64_t offered = 0, zero = 0;
    int32_t best = -1;
    int64_t fewest = 0, smallest = 0;
    for (int32_t j = 0; j < v->count; ++j) {
        const SFWorker21 w = v->workers[j];
        const int32_t p = w.worker;
        if (p < 0 || p >= G05_WORKERS || w.unfinished < 0) return reject();
        const uint64_t bit = UINT64_C(1) << p;
        if (offered & bit) return reject();
        offered |= bit;
        if (!w.unfinished) zero |= bit;
        int64_t residual = 0;
        if (!G05_LEAST && v->sample_ns < v->send_ns && w.unfinished &&
            state.tail[p] > v->send_ns)
            residual = state.tail[p] - v->send_ns;
        if (best < 0 || w.unfinished < fewest ||
            (w.unfinished == fewest &&
             (residual < smallest || (residual == smallest && p < best)))) {
            best = p;
            fewest = w.unfinished;
            smallest = residual;
        }
    }
    pending = (struct proposal){1, v->id, v->attempt, v->prompt, best,
                                v->send_ns, v->sample_ns, offered, zero};
    return best;
}

EXPORT void sf_route21_assigned(const SFAssignment21 *a) {
    /* The ABI returns void. Latch a violation until RESET. A later proposal
       or SAVE fails, even if the invalid notification was a duplicate. */
    if (bad || !pending.open || !a || a->dispatch_id < 0 ||
        (uint64_t)a->dispatch_id != state.next || a->send_ns != pending.send ||
        a->id != pending.id || a->attempt != pending.attempt || a->prompt != pending.prompt ||
        a->proposed != pending.proposed || a->actual < 0 || a->actual >= G05_WORKERS ||
        !(pending.offered & (UINT64_C(1) << a->actual))) {
        reject();
        return;
    }
    if (!G05_LEAST) {
        for (int p = 0; p < G05_WORKERS; ++p)
            if (pending.zero & (UINT64_C(1) << p)) state.tail[p] = 0;
        const int p = a->actual;
        const int64_t n = pending.prompt;
        const int64_t cost = n * (n + 1) / 2;
        const int64_t start = state.tail[p] > pending.send ? state.tail[p] : pending.send;
        state.tail[p] = start > INT64_MAX-cost ? INT64_MAX : start+cost;
    }
    state.send = pending.send;
    state.sample = pending.sample;
    ++state.next;
    pending = (struct proposal){0};
}

static void put64(uint8_t *dst, uint64_t value) {
    for (unsigned i = 0; i < 8; ++i) dst[i] = (uint8_t)(value >> (8*i));
}
static uint64_t get64(const uint8_t *src) {
    uint64_t value = 0;
    for (unsigned i = 0; i < 8; ++i) value |= (uint64_t)src[i] << (8*i);
    return value;
}

EXPORT int32_t sf_route21_state(int32_t op, uint8_t *bytes, int32_t length) {
    static const uint8_t header[8] = {'G','0','5',1,G05_WORKERS,G05_LEAST,0,0};
    if (op == SF21_RESET) {
        state = (struct committed){0};
        pending = (struct proposal){0};
        bad = 0;
        return IMAGE_SIZE;
    }
    if (bad || pending.open || length != IMAGE_SIZE || !bytes) return reject();
    if (op == SF21_SAVE) {
        memcpy(bytes,header,8);
        put64(bytes+8,state.next);
        put64(bytes+16,(uint64_t)state.send);
        put64(bytes+24,(uint64_t)state.sample);
        for (int p = 0; p < G05_WORKERS; ++p)
            put64(bytes+32+8*p,(uint64_t)state.tail[p]);
    } else if (op == SF21_LOAD) {
        if (memcmp(bytes,header,8) || get64(bytes+8) > (uint64_t)INT32_MAX+1 ||
            get64(bytes+16) > INT64_MAX || get64(bytes+24) > get64(bytes+16))
            return reject();
        struct committed restored = {0};
        restored.next = get64(bytes+8);
        restored.send = (int64_t)get64(bytes+16);
        restored.sample = (int64_t)get64(bytes+24);
        for (int p = 0; p < G05_WORKERS; ++p) {
            const uint64_t value = get64(bytes+32+8*p);
            if (value > INT64_MAX || (G05_LEAST && value)) return reject();
            restored.tail[p] = (int64_t)value;
        }
        state = restored;
    } else return reject();
    return IMAGE_SIZE;
}
