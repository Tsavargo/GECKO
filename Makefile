.PHONY: optimize generate package deploy destroy

# Example applications:
# make deploy INPUT=example-application/iot-sensors.zip MEMORY=1769 LATENCY=600 DELAY=20
# make deploy INPUT=example-application/parking-lot.zip MEMORY=2400 LATENCY=3600 DELAY=20

# Application directory or zip archive (with graph.graphml)
INPUT ?= application

# Scheduler of the composite functions (persistent, oneshot or forkjoin)
SCHEDULER ?= persistent

# Memory bound of the SLAMBUC grouping (MB); each composite function is deployed with the total memory of its functions
MEMORY ?= 512

# Smallest deployed memory of a composite function (MB): 1769 MB is one full vCPU in Lambda, 128 keeps the total memory
MIN_MEMORY ?= 1769

# Latency limit of the critical path for the SLAMBUC grouping (ms or inf), needs a critical leaf in graph.graphml
LATENCY ?= inf

# Invocation delay between composite functions for the SLAMBUC grouping (ms), measured as described in README.md
DELAY ?= 1

PYTHON ?= .venv/bin/python

# Optimizer: the call graph and the QoS parameters -> output/partition.json
optimize:
	mkdir -p output
ifeq ($(suffix $(INPUT)),.zip)
	unzip -p $(INPUT) graph.graphml > output/graph.graphml 2>/dev/null || unzip -p $(INPUT) '*/graph.graphml' > output/graph.graphml
	$(PYTHON) source/optimizer/optimizer.py --graph output/graph.graphml --output output/partition.json --memory $(MEMORY) --latency $(LATENCY) --delay $(DELAY)
else
	$(PYTHON) source/optimizer/optimizer.py --graph $(INPUT)/graph.graphml --output output/partition.json --memory $(MEMORY) --latency $(LATENCY) --delay $(DELAY)
endif

# Generator: output/partition.json and the atomic function sources -> output/source
generate: optimize
	$(PYTHON) source/generator/generator.py --partition output/partition.json $(if $(filter %.zip,$(INPUT)),--zip,--input) $(INPUT) --output output

# Packages: output/source/composite-function-N -> output/package/composite-function-N.zip, like OpenTofu would build them
package: generate
	rm -f output/package/*.zip
	for dir in output/source/*/; do (cd $$dir && zip -qr -X ../../package/$$(basename $$dir).zip . -x '*__pycache__*'); done

deploy: generate
	tofu -chdir=opentofu init
	tofu -chdir=opentofu apply -var scheduler=$(SCHEDULER) -var min_memory=$(MIN_MEMORY)

destroy:
	tofu -chdir=opentofu init
	tofu -chdir=opentofu destroy
