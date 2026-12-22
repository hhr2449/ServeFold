#pragma once
// Ordered capacity checks, with no intervening release or hidden reader.
// minimum includes the entry test even when no page is actually debited.
namespace kv9 {
struct Debit { int pages, minimum; };
constexpr Debit concat(Debit a, Debit b){
 int second=a.pages+b.minimum;
 return {a.pages+b.pages, a.minimum>second?a.minimum:second};
}
constexpr Debit guarded(int pages, bool last_needs_page){
 return {pages,pages+int(!last_needs_page)}; // nonempty decoder segment
}
constexpr Debit demand(int pages){return {pages,pages};}
constexpr bool fits(int free, Debit work){return free>=work.minimum;}
}
