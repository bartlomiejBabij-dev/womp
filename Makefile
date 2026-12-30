PYTHON ?= python3
PREFIX ?= $(HOME)/.local

.PHONY: help test check demo picture install uninstall clean

help: ## show this help
	@awk -F ':.*## ' '/^[a-z.]+:.*## / { printf "  make %-10s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

test: ## run all tests
	$(PYTHON) -m unittest discover -s tests -t .

check: ## run womp on its own repository
	$(PYTHON) -m womp --strict

demo: ## see what womp finds in a small broken project
	$(PYTHON) -m womp demo

picture: ## draw assets/demo.svg again, from real output
	$(PYTHON) -m tools.picture

womp.pyz: $(wildcard womp/*.py womp/checks/*.py) ## build the single-file version
	rm -rf build/pyz
	mkdir -p build/pyz/womp/checks
	cp womp/*.py build/pyz/womp/
	cp womp/checks/*.py build/pyz/womp/checks/
	cp womp/__main__.py build/pyz/
	$(PYTHON) -m zipapp build/pyz --python '/usr/bin/env python3' --compress --output $@

install: womp.pyz ## install womp into ~/.local/bin (or PREFIX=/usr/local)
	mkdir -p '$(PREFIX)/bin'
	cp womp.pyz '$(PREFIX)/bin/womp'
	chmod 755 '$(PREFIX)/bin/womp'
	@echo "Installed: $(PREFIX)/bin/womp"

uninstall: ## remove it again
	rm -f '$(PREFIX)/bin/womp'

clean: ## delete everything that was built
	rm -rf build dist womp.pyz *.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
