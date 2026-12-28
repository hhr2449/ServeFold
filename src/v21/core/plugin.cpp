#include "routing.hpp"
#ifdef _WIN32
#include <bit>
#define WIN32_LEAN_AND_MEAN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace sf21 {
Plugin::Plugin(const std::string& policy) {
    if (policy == "builtin") return;
    const bool masked = policy.starts_with("so21:");
    const auto offset = masked ? 5u : 3u;
    if ((!masked && !policy.starts_with("so:")) || policy.size() <= offset)
        throw std::invalid_argument("expected builtin, so:PATH or so21:PATH");
    const char* path = policy.c_str() + offset;
#ifdef _WIN32
    HMODULE module = LoadLibraryA(path);
    if (!module) throw std::runtime_error("cannot load router: " + policy);
    if (masked) pool = std::bit_cast<PoolCallback>(GetProcAddress(module, "sf_route21"));
    else call = std::bit_cast<Callback>(GetProcAddress(module, "sf_route20"));
    state_ = std::bit_cast<decltype(state_)>(GetProcAddress(module, "sf_route21_state"));
    if (masked) assigned = std::bit_cast<decltype(assigned)>(GetProcAddress(module, "sf_route21_assigned"));
    if (!*this) FreeLibrary(module);
#else
    void* module = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!module) throw std::runtime_error(dlerror());
    if (masked) pool = reinterpret_cast<PoolCallback>(dlsym(module, "sf_route21"));
    else call = reinterpret_cast<Callback>(dlsym(module, "sf_route20"));
    state_ = reinterpret_cast<decltype(state_)>(dlsym(module, "sf_route21_state"));
    if (masked) assigned = reinterpret_cast<decltype(assigned)>(dlsym(module, "sf_route21_assigned"));
    if (!*this) dlclose(module);
#endif
    if (!*this) throw std::invalid_argument(masked ? "missing sf_route21" : "missing sf_route20");
    module_ = module;
}

void Plugin::reset() {
    if (!state_) throw std::invalid_argument("PD branch plugin must export sf_route21_state");
    bytes_ = state_(SF21_RESET, nullptr, 0);
    if (bytes_ < 0) throw std::runtime_error("route plugin reset failed");
}

void Plugin::transfer(int32_t op, std::vector<std::uint8_t>& image) {
    if (op == SF21_SAVE) image.resize(bytes_);
    if (image.size() != std::size_t(bytes_) || state_(op, image.data(), bytes_) != bytes_)
        throw std::runtime_error("route plugin checkpoint failed");
}

Plugin::~Plugin() {
    if (!module_) return;
#ifdef _WIN32
    FreeLibrary(static_cast<HMODULE>(module_));
#else
    dlclose(module_);
#endif
}
} // namespace sf21
