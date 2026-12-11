.PHONY: test setup
setup:
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
test:
	python3 試験.py
