PY ?= python3

.PHONY: setup data golden selftest test status demo-translate-dry demo-translate demo-qa-dry demo-qa demo-qa-cold demo-qa-independent answer-key compare-sas report clean

setup:                 ## install Python packages (needs Java 17+ for Spark)
	$(PY) -m pip install -r requirements.txt

data:                  ## regenerate synthetic Medicare data (deterministic) + pandas golden files
	$(PY) tools/make_data.py
	$(PY) tools/make_golden.py

selftest:              ## references PASS, analyst QA code FAILS, gates and guard work
	$(PY) -m pytest tests/test_solutions.py tests/test_gates_and_guard.py -q

test:                  ## parity tests for every program translated into src/
	$(PY) -m pytest tests/test_parity.py -q

status:
	$(PY) tools/orchestrate.py status

compare-sas:           ## after running SAS: compare golden_sas/ with the pandas reference
	$(PY) tools/compare_golden.py

demo-translate-dry:    ## show the prompt for Demo 1 (HVLDL translation)
	$(PY) tools/orchestrate.py convert HVLDL --dry-run

demo-translate:        ## Demo 1: agent translates the HVLDL SAS program, orchestrator verifies
	$(PY) tools/orchestrate.py convert HVLDL

demo-qa-dry:           ## show the prompt for Demo 2 (DTC-PAC QA review)
	$(PY) tools/orchestrate.py qa DTCPAC --dry-run

demo-qa:               ## Demo 2: agent QA-reviews the analyst's DTC-PAC code
	$(PY) tools/orchestrate.py qa DTCPAC

demo-qa-cold:          ## Demo 2 without the team pattern library (honesty check)
	$(PY) tools/orchestrate.py qa DTCPAC --no-skill

demo-qa-independent:   ## Demo 2 as true double programming (agent codes from spec first)
	$(PY) tools/orchestrate.py qa DTCPAC --mode independent

answer-key:            ## presenter only: re-verify the 4 planted bugs and their impact
	$(PY) examples/solutions/DTCPAC/verify_answer_key.py

report:
	$(PY) tools/orchestrate.py report

clean:                 ## remove generated outputs and reports (keeps data and golden)
	rm -rf outputs/* reports/* runs/logs .pytest_cache qa_fixed
