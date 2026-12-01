# Works with GNU make on macOS, Linux and Windows (Git Bash, WSL or plain cmd).
# Every target installs the virtual environment first if it's missing.

ifeq ($(OS),Windows_NT)
  PYTHON ?= python
  VENV_BIN := .venv\Scripts\python.exe
  VENV_STAMP := .venv/Scripts/.installed
else
  PYTHON ?= python3
  VENV_BIN := .venv/bin/python
  VENV_STAMP := .venv/bin/.installed
endif

.PHONY: help install run mock test eval eval-mock submission

help:
	@echo "make install    create .venv and install dependencies"
	@echo "make run        start the game on http://localhost:8000 (needs the model)"
	@echo "make mock       start the game with MOCK_LLM=1 (no model needed)"
	@echo "make test       run the unit and API tests (no model needed)"
	@echo "make eval       replay the eval sessions against the model, write eval_results.json"
	@echo "make eval-mock  same as eval, with MOCK_LLM=1"
	@echo "make submission NAME=firstname-lastname   build the zip next to this folder and check it"

install: $(VENV_STAMP)

$(VENV_STAMP): requirements.txt
	$(PYTHON) -m venv .venv
	$(VENV_BIN) -m pip install --quiet --upgrade pip
	$(VENV_BIN) -m pip install --quiet -r requirements.txt
	$(VENV_BIN) -c "open('$(VENV_STAMP)', 'w').close()"

run: install
	$(VENV_BIN) -m app.main

mock: export MOCK_LLM := 1
mock: install
	$(VENV_BIN) -m app.main

test: install
	$(VENV_BIN) -m pytest -q

eval: install
	$(VENV_BIN) eval/run_eval.py

eval-mock: export MOCK_LLM := 1
eval-mock: install
	$(VENV_BIN) eval/run_eval.py --out eval_results_mock.json

submission: install
	$(VENV_BIN) scripts/make_submission.py $(NAME)
