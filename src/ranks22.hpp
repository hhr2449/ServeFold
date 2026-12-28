#pragma once

#include "spill22.hpp"

namespace sf22 {

class Ranks {
    int count;
    std::unique_ptr<bounded22::Spill> spill;
    std::vector<std::uint8_t> seen;
    std::vector<std::int64_t> ttft, e2e;
    std::vector<Ratio> tpot;
    std::int64_t first_send = INT64_MAX, last_finish = 0;

    template<class T>
    static void write_series(std::ostream& out, std::vector<T>& values) {
        if (values.empty()) {
            out << "[null,null,null,null]";
            return;
        }
        char sep = '[';
        std::size_t start = 0;
        for (std::uint64_t p : {50, 90, 95, 99}) {
            std::size_t k = (p * values.size() - 1) / 100;
            // Each previous rank is fixed. Select in its strict suffix, reusing ties in k.
            if (k >= start) {
                std::nth_element(values.begin() + start, values.begin() + k, values.end());
                start = k + 1;
            }
            out << sep << values[k];
            sep = ',';
        }
        out << ']';
    }

public:
    explicit Ranks(int n, bool bounded=false) : count(n) {
        if (n <= 0) throw std::invalid_argument("incomplete service result");
        seen.resize((std::size_t(n) + 7) / 8);
        if (bounded) {
            spill=std::make_unique<bounded22::Spill>();
            return;
        }
        ttft.reserve(n);
        e2e.reserve(n);
        tpot.reserve(n);
    }

    void add(int id, std::int64_t send, std::int64_t first, std::int64_t finish, int d) {
        if (id < 0 || id >= count || (seen[id / 8] & (1u << (id % 8))))
            throw std::invalid_argument("invalid or repeated completion ID");
        if (send < 0 || send > first || first > finish)
            throw std::invalid_argument("invalid completion times");
        if (d < 1 || d > 524288)
            throw std::invalid_argument("invalid output length");
        seen[id / 8] |= 1u << (id % 8);
        first_send = std::min(first_send, send);
        last_finish = std::max(last_finish, finish);
        if (spill) {
            spill->add({first-send,finish-send,d});
            return;
        }
        ttft.push_back(first - send);
        e2e.push_back(finish - send);
        if (d > 1) tpot.push_back({std::uint64_t(finish - first), std::uint32_t(d - 1)});
    }

    void write(std::ostream& out) {
        if ((spill ? spill->first.total : ttft.size()) != std::size_t(count))
            throw std::invalid_argument("incomplete service result");
        if (spill) spill->select();
        out << "{\"ttft\":";
        if (spill) spill->first.write(out,false);
        else write_series(out, ttft);
        out << ",\"e2e\":";
        if (spill) spill->end.write(out,false);
        else write_series(out, e2e);
        out << ",\"tpot\":";
        if (spill) spill->per_token.write(out,true);
        else write_series(out, tpot);
        out << ",\"tpot_samples\":" << (spill ? spill->per_token.total : tpot.size())
            << ",\"first_send_ns\":" << first_send
            << ",\"last_finish_ns\":" << last_finish << '}';
    }

    std::size_t bytes() const {
        if (spill) return seen.capacity()+spill->bytes();
        return seen.capacity() + (ttft.capacity() + e2e.capacity()) * sizeof(std::int64_t)
             + tpot.capacity() * sizeof(Ratio);
    }
    unsigned passes() const {return spill ? spill->passes : 0;}
    std::size_t spill_bytes() const {return spill ? count*sizeof(Sample) : 0;}

    // write_series fixes every selected position and only partitions the suffix.
    std::pair<std::int64_t,std::int64_t> p90_after_write() const {
        if (spill) return {std::int64_t(spill->first.ranks[1].result.ns),
                           std::int64_t(spill->end.ranks[1].result.ns)};
        const auto k = (9LL*count-1)/10;
        return {ttft[k],e2e[k]};
    }
    void set_span(std::int64_t start, std::int64_t end) {
        first_send=start;
        last_finish=end;
    }
};

} // namespace sf22
