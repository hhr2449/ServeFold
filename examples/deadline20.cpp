// Earliest absolute deadline among running requests. This example assigns
// a 15 ms TTFT target to short prompts and 25 ms to the other class.
#include "policy20.h"
#include <algorithm>
#include <numeric>
#include <tuple>
#include <vector>

int sf20_schedule(const sf20_round *v, sf20_grant *out) {
    std::vector<int> order(v->count);
    std::iota(order.begin(), order.end(), 0);
    const auto priority = [v](int i) {
        const auto &r = v->running[i];
        // Compare offsets from this round, so absolute timestamps near
        // the signed time limit need no special deadline representation.
        const auto slack = r.sent_ns - v->now_ns +
                           (r.prompt <= 32 ? 15000000LL : 25000000LL);
        return std::tuple{r.generated > 0, slack, r.id};
    };
    std::sort(order.begin(), order.end(), [&](int a, int b) {
        return priority(a) < priority(b);
    });
    int remaining = v->budget;
    for (int i : order) {
        const auto &r = v->running[i];
        const int tokens = std::min({remaining, v->chunk ? v->chunk : remaining,
                                     r.prompt + r.generated - r.context});
        *out++ = {r.id, tokens};
        remaining -= tokens;
    }
    return 0;
}
