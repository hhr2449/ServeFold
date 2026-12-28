#pragma once
#include <algorithm>
#include <cstdint>
#include <ostream>

namespace sf21 {
// Store this in the session, not the stream. The cut inherits the exact
// maximum already observed, even if every later batch is smaller.
struct SelectionOutput {
    int peak = 0;
    std::uint64_t frames = 0;
    void sample(int pinned) { peak = std::max(peak,pinned); }
    void write(std::ostream& file, bool clocked, bool generation) const {
        file << "mode,peak_pinned_one_d,resource_timestamps,omitted\n"
             << "select," << peak << ',' << frames << ",resources.csv";
        if (clocked) file << "|grants.csv";
        if (generation) file << "|step_tokens.csv|staged.csv|committed.csv";
        file << '\n';
    }
};
} // namespace sf21
