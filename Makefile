CXX ?= g++
CXXFLAGS ?= -O3 -march=native -Wall -Wextra
ENGINE_FLAGS = -std=c++20 -DSTRONG -DCORE7 -DSPAN8

.PHONY: all head
all: bin/servefold
	chmod +x servefold
head: bin/servefold-H
	chmod +x servefold

bin/servefold: ENGINE_FLAGS += -DTAIL_LRU
bin/servefold bin/servefold-H: src/main.cpp $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) $< -o $@
	@{ $(CXX) --version | head -1; echo '$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS)'; sha256sum src/* baselines/*; } > $@.build.txt
