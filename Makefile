CXX ?= g++
CXXFLAGS ?= -O3 -march=native -Wall -Wextra
ENGINE_FLAGS = -std=c++20 -DSTRONG -DCORE7 -DSPAN8

.DEFAULT_GOAL := all
PYTHON ?= python3

.PHONY: research24 research23
research24: research23 bin/live24 bin/live24-fast
research23: research22 bin/j1_23 bin/j2_23 bin/explain23 bin/transfer_grid23 bin/align23 bin/select23

J23_HEADERS = $(wildcard src/*.hpp src/*.h baselines/*.hpp)
PD24_DEPS = src/v21/fabric/pd_engine.cpp src/pd17.cpp $(J23_HEADERS) $(wildcard src/v21/*/*.hpp src/v21/*/*.h)

bin/j1_23 bin/explain23 bin/transfer_grid23 bin/align23: bin/%: src/%.cpp $(J23_HEADERS) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) -std=c++20 -DSF_PAGE=16 $< -ldl -o $@

bin/select23: src/select23.cpp $(J23_HEADERS) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) -std=c++20 -DSF_PAGE=16 $< -pthread -ldl -o $@

bin/j2_23 bin/live24: bin/%: src/%.cpp $(PD24_DEPS) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 $< src/v21/fabric/pd_engine.cpp -ldl -o $@

bin/live24-fast: src/live24.cpp $(PD24_DEPS) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 -DSF_TRACE24=3 -DSF_ROWS24=1 -DSF_AFFINITY24=4 -DSF_CLAIMS24=2 -DSF_RESIDENT_ROWS24=1 -DSF_RESIDENT24=2 -DSF_CLOCK24=1 -DSF_QUIET24=1 $< src/v21/fabric/pd_engine.cpp -ldl -o $@

.PHONY: research22
research22: pages intervene22 bin/libsfgrid22.so bin/sarathi22 bin/servefold-pick bin/cluster22

bin/cluster22: modules/d22/cluster.cpp $(wildcard modules/d22/*.hpp modules/d22/*.h) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) -std=c++20 $< -ldl -o $@
.PHONY: all head pages
pages: all head $(foreach p,8 32 64,bin/servefold-p$(p) bin/servefold-H-p$(p))

all: bin/servefold bin/servefold-cluster bin/servefold-tier bin/servefold-pd bin/servefold-policy
	chmod +x servefold
head: bin/servefold-H
	chmod +x servefold

TAIL = bin/servefold $(addprefix bin/servefold-p,8 32 64)
HEAD = bin/servefold-H $(addprefix bin/servefold-H-p,8 32 64)
$(TAIL): ENGINE_FLAGS += -DTAIL_LRU
$(TAIL) $(HEAD): ENGINE_FLAGS += -DSF_PAGE=$(if $(findstring -p,$@),$(lastword $(subst -p, ,$@)),16)
$(TAIL) $(HEAD): src/main.cpp $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) $< -o $@
	@{ $(CXX) --version | head -1; echo '$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS)'; sha256sum src/*.hpp src/*.cpp src/*.h baselines/*; } > $@.build.txt

bin/servefold-cluster: src/cluster17.cpp src/router20.h $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 $< -ldl -o $@

bin/servefold-tier: src/tier17.cpp $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 -DTAIL_LRU $< -o $@

bin/servefold-pd: src/pd17.cpp src/pd_transfer17.hpp src/pd_evict20.h $(wildcard src/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 $< -ldl -o $@

bin/servefold-policy: src/policy20.cpp src/policy20.h $(wildcard src/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) -std=c++20 -DSF_PAGE=16 $< -ldl -o $@

bin/servefold-pick: src/cluster17.cpp src/router20.h $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 -DSF_PICK22 $< -ldl -o $@

include src/v21/intervene.mk

bin/libsfgrid22.so: src/cluster17.cpp src/router20.h $(wildcard src/*.hpp baselines/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) $(ENGINE_FLAGS) -DSF_PAGE=16 -DSF_GRID22 -ffp-contract=off -fPIC -shared $< -ldl -o $@

bin/sarathi22: src/sarathi22.cpp $(wildcard src/*.hpp) Makefile
	mkdir -p bin
	$(CXX) $(CXXFLAGS) -std=c++20 -DSF_PAGE=16 $< -o $@
