PY ?= python
PORT ?= 8000

.PHONY: all ingest clean-data analyze publish test serve

all:            ## download/verify -> clean -> metrics -> site data
	$(PY) -m pipeline run

ingest:
	$(PY) -m pipeline ingest

clean-data:
	$(PY) -m pipeline clean

analyze:
	$(PY) -m pipeline analyze

publish:
	$(PY) -m pipeline publish

test:
	$(PY) -m pytest -q

serve:          ## local preview at http://localhost:$(PORT)
	cd site && $(PY) -m http.server $(PORT)
