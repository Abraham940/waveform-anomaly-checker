PY      ?= python3
DEMO    := examples/pipeline
BUILD   := $(DEMO)/build
CYCLES  ?= 3000
BUG     ?=

SRCS := $(DEMO)/rtl/mini_pipe.v $(DEMO)/tb/imem_model.v $(DEMO)/tb/tb.v
CASE := $(if $(BUG),$(BUG),clean)

.PHONY: help install test sim check regress clean

help:
	@echo "make install          install wavecheck in editable mode"
	@echo "make test             run the pytest suite"
	@echo "make sim [BUG=...]    simulate the demo pipeline (optionally with a bug)"
	@echo "make check [BUG=...]  simulate, then run wavecheck on the dump"
	@echo "make regress          clean build + every injected bug"
	@echo "bugs: BUG_DROP_VALID BUG_ADDR_CHANGE BUG_SLOW_MEM BUG_DEADLOCK"
	@echo "      BUG_DOUBLE_WB BUG_X_DATA BUG_GLITCH"

install:
	$(PY) -m pip install -e ".[test]"

test:
	$(PY) -m pytest -q

sim:
	@mkdir -p $(BUILD)
	iverilog -g2012 $(if $(BUG),-D$(BUG)) -o $(BUILD)/$(CASE).vvp $(SRCS)
	vvp -n $(BUILD)/$(CASE).vvp +vcd=$(BUILD)/$(CASE).vcd +cycles=$(CYCLES)

check: sim
	$(PY) -m wavecheck check $(BUILD)/$(CASE).vcd -c $(DEMO)/rules.toml

regress:
	$(PY) $(DEMO)/regress.py --cycles $(CYCLES)

clean:
	rm -rf $(BUILD) reports .pytest_cache
