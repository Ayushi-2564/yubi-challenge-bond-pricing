# Convenience wrapper around `python run.py`. The engine has no third-party
# dependencies, so no install step is required.
PYTHON ?= python
IMAGE  ?= yubi-challenge-bond-pricing

.PHONY: help run verify test bench price synth docker clean

help:
	@echo "run      - full end-to-end run (sample data -> prices -> invariants -> report)"
	@echo "verify   - invariant suite only (non-zero exit on violation)"
	@echo "test     - unit / edge-case / invariant test suite"
	@echo "bench    - benchmark suite"
	@echo "price    - price the bundled sample dataset to out/prices.json"
	@echo "synth    - regenerate data/sample_market.json"
	@echo "docker   - build and run the container"

run:
	$(PYTHON) run.py run

verify:
	$(PYTHON) run.py verify

test:
	$(PYTHON) -m unittest discover -s tests -t .

bench:
	$(PYTHON) run.py bench

price:
	$(PYTHON) run.py price --input data/sample_market.json --out out/prices.json

synth:
	$(PYTHON) run.py synth --bonds 24 --out data/sample_market.json

docker:
	docker build -t $(IMAGE) .
	docker run --rm $(IMAGE)

clean:
	rm -rf out out_smoke
