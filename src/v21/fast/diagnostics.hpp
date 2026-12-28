#pragma once

#include <charconv>
#include <concepts>
#include <ostream>
#include <string_view>

namespace sf21 {

// Numeric diagnostics only. Preserves the ostream's text-mode newline handling.
// Flush explicitly before closing the owning stream, so a failed write propagates.
class CsvRows {
    std::ostream& out_;
    char data_[8192];
    char* cursor_ = data_;

    void append(std::string_view text) {
        if (text.size() > static_cast<std::size_t>(data_ + sizeof data_ - cursor_)) flush();
        if (text.size() > sizeof data_) {
            out_.write(text.data(), text.size());
            return;
        }
        cursor_ = std::char_traits<char>::copy(cursor_, text.data(), text.size()) + text.size();
    }
    void append(char c) {
        if (cursor_ == data_ + sizeof data_) flush();
        *cursor_++ = c;
    }
    template<std::integral T>
    void append(T x) {
        static_assert(sizeof(T) <= 8);
        if (data_ + sizeof data_ - cursor_ < 20) flush();
        if constexpr (std::same_as<T,bool>) append(char('0'+x));
        else cursor_ = std::to_chars(cursor_, data_ + sizeof data_, x).ptr;
    }

public:
    explicit CsvRows(std::ostream& out) : out_(out) {}
    CsvRows(const CsvRows&) = delete;
    CsvRows& operator=(const CsvRows&) = delete;
    template<class... Fields>
    void row(Fields... fields) {
        (append(fields), ...);
        append('\n');
    }
    void flush() {
        if (cursor_ != data_) out_.write(data_, cursor_ - data_);
        cursor_ = data_;
    }
};
} // namespace sf21
