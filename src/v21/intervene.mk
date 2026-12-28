# Include from the host Makefile or build with make -f src/v21/intervene.mk.
CXX ?= g++
PYTHON ?= python
C22_FLAGS ?= -O3 -std=c++20 -DSTRONG -DCORE7 -DSPAN8 -DSF_PAGE=16
C22_SRCS := src/v21/main.cpp src/v21/core/plugin.cpp src/v21/fabric/pd_engine.cpp
C22_HEADERS := $(wildcard src/*.hpp src/v21/*/*.hpp src/v21/core/*.h) src/pd17.cpp src/router20.h src/pd_evict20.h
C22_EXE := bin/servefold-v21$(if $(filter Windows_NT,$(OS)),.exe,)
C22_LINK := $(if $(filter Windows_NT,$(OS)),-Xlinker --no-insert-timestamp,-ldl)
C22_PLUGIN := -std=c11 -shared -O2 -Isrc/v21/core $(if $(filter Windows_NT,$(OS)),,-fPIC)
.PHONY: intervene22 native22
intervene22: native22
	"$(PYTHON)" -I -B examples/v21/seal22.py
native22: $(C22_EXE) bin/assigned.dll bin/residual.dll
$(C22_EXE): $(C22_SRCS) $(C22_HEADERS) src/v21/intervene.mk
	mkdir -p bin
	$(CXX) $(C22_FLAGS) $(C22_SRCS) $(C22_LINK) -o $@
bin/assigned.dll: examples/v21/pool.c src/v21/core/router21.h src/v21/core/plugin_state.hpp src/v21/intervene.mk
	mkdir -p bin
	gcc $(C22_PLUGIN) -DSF_PROMPT_NS=10 -DSF_ASSIGNMENTS $< -o $@
bin/residual.dll: examples/v21/studies/cut06/route05.c src/v21/core/router21.h src/v21/core/plugin_state.hpp src/v21/intervene.mk
	mkdir -p bin
	gcc $(C22_PLUGIN) -DG05_WORKERS=2 -DG05_LEAST=0 $< -o $@
