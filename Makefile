PYTHON ?= python3

.PHONY: test demo package

test:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

demo:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src $(PYTHON) examples/temporal_demo.py

package:
	$(PYTHON) scripts/package.py

