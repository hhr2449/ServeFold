// Build with g++ -std=c++20 -fPIC -shared -Isrc examples/policy20.cpp -o policy.so
#include "policy20.h"
#include <algorithm>
#include <numeric>
#include <tuple>
#include <vector>

int sf20_schedule(const sf20_round *v, sf20_grant *out) {
    // Prefer requests ready to decode, then short remaining prefill.
    std::vector<int> order(v->count);
    std::iota(order.begin(), order.end(), 0);
    auto score = [v](int i) {
        auto r = v->running[i];
        int pending = r.prompt + r.generated - r.context;
        return std::tuple{!(r.generated && pending == 1), pending, r.id};
    };
    std::sort(order.begin(), order.end(), [&](int i, int j) { return score(i) < score(j); });
    int room = v->budget;
    for (int i : order) {
        auto r = v->running[i];
        int k = std::min({room, v->chunk ? v->chunk : room, 8, r.prompt + r.generated - r.context});
        *out++ = {r.id, k};
        room -= k;
    }
    return 0;
}

int sf20_admit(const sf20_candidate *c) {
    // Keep at most two requests resident, except when an additional
    // request already shares a page with a current resident.
    return c->running < 2 || c->pinned_pages > 0;
}

int sf20_predict(const sf20_batch *b, sf20_cost *out) {
    // Synthetic cost only. "covered" here indicates the example's own
    // declared domain, not device calibration.
    int64_t ns = 3400000;
    int covered = b->count <= 2;
    for (int i = 0; i < b->count; ++i) {
        auto s = b->rows[i];
        ns += (24500LL + s.context) * s.tokens;
        if (s.context + s.tokens > 48) covered = 0;
    }
    *out = {ns, covered};
    return 0;
}
