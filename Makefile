CXX ?= g++
CXXFLAGS ?= -O3 -march=native -Wall -Wextra
ENGINE_FLAGS = -std=c++20 -DSTRONG -DCORE7 -DSPAN8 -DTAIL_LRU

.PHONY: all
all: bin/servefold
	chmod +x servefold

bin/servefold: src/main.cpp $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) $< -o $@
	@{ $(CXX) --version | head -1; echo '$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS)'; sha256sum src/* baselines/*; } > bin/build.txt
