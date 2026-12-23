.PHONY: install install-dev test lint check web demo clean

install:
	pip install -e .

install-dev:
	pip install -e ".[dev]"

test:
	python -m pytest

lint:
	python -m ruff check src tests

check:
	python -m compileall -q src tests
	node --check src/yunzhi_workbench/webui/studio.js

web:
	yunzhi-workbench web

demo:
	yunzhi-workbench run --offline --seed 1 --dump-bundle session_bundle_1.json

clean:
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache src/*.egg-info
