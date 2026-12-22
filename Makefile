CXX ?= g++
CXXFLAGS ?= -O3 -march=native -Wall -Wextra
ENGINE_FLAGS = -std=c++20 -DSTRONG -DCORE7 -DSPAN8 -DTAIL_LRU

bin/servefold: src/main.cpp $(wildcard src/*.hpp baselines/*.hpp)
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) $< -o $@
