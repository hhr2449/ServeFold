#pragma once

#include "batch.hpp"
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace sf21 {

// Import complete target steps, never per-position prices. The key includes
// every (grant width, prior KV) pair; logical ids and grant order do not affect
// the key. P, ordinary D and speculative D are priced from the supplied rows.
class StepTable {
    using Shape = std::vector<std::pair<int,int>>;
    std::map<std::pair<char,Shape>, std::int64_t> prices_;
    std::string header_, device_, model_, dtype_, source_, kind_;
    int ranks_;

    static std::string describe(char side, const Shape& shape) {
        std::string key(1, side);
        for (auto [width,past] : shape)
            key += " " + std::to_string(width) + "@" + std::to_string(past);
        return key;
    }

public:
    explicit StepTable(const std::string& path) {
        std::ifstream file(path);
        if (!std::getline(file, header_)) throw std::invalid_argument("missing step table: " + path);
        if (header_.ends_with('\r')) header_.pop_back();
        std::istringstream head(header_);
        std::string tag, unit;
        if (!(head >> tag >> device_ >> model_ >> dtype_ >> ranks_ >> unit >> kind_ >> source_) ||
            !(head >> std::ws).eof() || tag != "SF21_STEP1" || ranks_ <= 0 ||
            (unit != "ns" && unit != "us") ||
            (kind_ != "observed" && kind_ != "estimated" && kind_ != "synthetic"))
            throw std::invalid_argument("invalid SF21_STEP1 schema, unit or provenance: " + path);
        std::string line;
        while (std::getline(file, line)) {
            std::istringstream row(line);
            char side;
            int count;
            std::int64_t price;
            if (!(row >> side >> price >> count) || (side != 'P' && side != 'D')
                || price <= 0 || count < 1)
                throw std::invalid_argument("invalid step table row: " + path);
            Shape shape;
            for (int i = 0; i < count; ++i) {
                int width,past;
                if (!(row >> width >> past) || width < 1 || past < (side == 'D' ? 1 : 0)
                    || past > 524288 - width)
                    throw std::invalid_argument("invalid width or prior KV in step table: " + path);
                shape.emplace_back(width,past);
            }
            std::sort(shape.begin(),shape.end());
            const auto ns = cost_detail::multiply(price,unit=="ns" ? 1 : 1000);
            if (!(row >> std::ws).eof() || !prices_.emplace(std::pair{side,shape},ns).second)
                throw std::invalid_argument("extra data or duplicate step table shape: " + describe(side,shape));
        }
        if (prices_.empty()) throw std::invalid_argument("empty step table: " + path);
    }

    int ranks() const { return ranks_; }
    const std::string& device() const { return device_; }
    std::string identity() const { return model_ + "/" + dtype_; }
    const std::string& manifest() const { return header_; }
    const char* support() const {
        if (kind_ == "observed") return "observed";
        return kind_ == "estimated" ? "estimated" : "synthetic";
    }

    std::int64_t lookup(char side, std::span<const Grant> grants) const {
        Shape shape;
        for (auto g : grants) shape.emplace_back(g.tokens,g.past);
        std::sort(shape.begin(),shape.end());
        auto it = prices_.find({side,shape});
        if (it == prices_.end())
            throw std::out_of_range("missing target step " + device_ + "/" + identity() +
                                    " ranks=" + std::to_string(ranks_) + " " + describe(side,shape));
        return it->second;
    }
};

} // namespace sf21
