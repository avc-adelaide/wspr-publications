SHELL := /bin/bash

AURORA_BIBFILE=aurora-journal-papers.bib
AURORA_CONF_BIBFILE=aurora-conf-papers.bib
RMS_FILENAME=rms
EXT_DIR=external
REPORTS_DIR=reports

LOCAL_BIB=wspr-papers-journal.bib
TEXMF_BIB=/Users/will/texmf/bibtex/bib/wspr.bib

help:
	@echo "site       - build the website into site/"
	@echo "find       - list papers missing from this repo (ORCID, OpenAlex, Crossref)"
	@echo "check      - check the data for inconsistencies (offline)"
	@echo "check-dois - as above, and look up every DOI"
	@echo "scholar    - run Google Scholar report (Scholar often blocks cloud machines)"
	@echo "csv-conf   - regenerate wspr-papers-conf.csv from BibTeX"
	@echo "install    - install req'd packages"

.PHONY: help site find check check-dois scholar csv-conf install doi title local

site:
	python3 scripts/csv_to_html.py \
	  --title "WSPR Publications" \
	  --scholar-user-id kxCnpPEAAAAJ \
	  --tab "Journal Papers" wspr-papers-journal.csv \
	  --tab "Conference Papers" wspr-papers-conf.csv \
	  --theses "Theses" wspr-theses.bib \
	  --out site/index.html

find:
	python3 scripts/update_pubs.py find

check:
	python3 scripts/update_pubs.py check

check-dois:
	python3 scripts/update_pubs.py check --online

scholar:
	uv run scripts/scholar_sync.py --user-id kxCnpPEAAAAJ --update-scholar-id

csv-conf:
	@echo "WARNING — DESTRUCTIVE OPERATION! USE GIT RESET IF NOT HAPPY"
	uv run scripts/bib_to_csv.py ${EXT_DIR}/${AURORA_CONF_BIBFILE} wspr-papers-conf.csv

install:
	@echo "Installing poppler for pdftotext:"
	@if command -v pdftotext >/dev/null; then echo "already installed"; \
	elif command -v brew >/dev/null; then brew install poppler; \
	else apt-get install -y poppler-utils; fi

doi: ${REPORTS_DIR}/${RMS_FILENAME}.txt
	egrep -o '10\.[0-9]{4,9}/[-._;()/:A-Za-z0-9]+' ${REPORTS_DIR}/${RMS_FILENAME}.txt | sort -u > ${REPORTS_DIR}/doi-rms.txt
	egrep -o '10\.[0-9]{4,9}/[-._;()/:A-Za-z0-9]+' ${EXT_DIR}/${AURORA_BIBFILE} | sort -u > ${REPORTS_DIR}/doi-aurora.txt

title: ${REPORTS_DIR}/${RMS_FILENAME}.txt
	tr -d '[:cntrl:]' < ${REPORTS_DIR}/${RMS_FILENAME}.txt \
	| sed -E 's/ ?\[[0-9]+\]/\n&/g' \
	| grep -Eo '‘[^’]+’' \
	| sed 's/[‘’]//g' \
	| sort -u \
	> ${REPORTS_DIR}/title-rms.txt
	sed -nE 's/.*title = \{(.*)\},/\1/p' ${EXT_DIR}/${AURORA_BIBFILE} | sort -u > ${REPORTS_DIR}/title-aurora.txt
	# echo "PAPERS in RMS but not in AURORA:"
	# comm -23 ${REPORTS_DIR}/title-rms.txt ${REPORTS_DIR}/title-aurora.txt
	# echo "PAPERS in AURORA but not in RMS:"
	# comm -13 ${REPORTS_DIR}/title-rms.txt ${REPORTS_DIR}/title-aurora.txt

local:
	@echo "Checking LOCAL REPO vs TEXMF bib files:"
	@echo "  ${LOCAL_BIB}"
	@echo "  ${TEXMF_BIB}"
	@only_local=$$(comm -23 \
	  <(sed -n 's/^@[^{]*{\([^,]*\),*/\1/p' "${LOCAL_BIB}" | sort) \
	  <(sed -n 's/^@[^{]*{\([^,]*\),*/\1/p' "${TEXMF_BIB}" | sort)); \
	if [ -n "$$only_local" ]; then \
	  echo "Cite keys only in LOCAL"; \
	  echo "$$only_local"; \
	fi; \
	only_texmf=$$(comm -13 \
	  <(sed -n 's/^@[^{]*{\([^,]*\),*/\1/p' "${LOCAL_BIB}" | sort) \
	  <(sed -n 's/^@[^{]*{\([^,]*\),*/\1/p' "${TEXMF_BIB}" | sort)); \
	if [ -n "$$only_texmf" ]; then \
	  echo "Cite keys only in TEXMF"; \
	  echo "$$only_texmf"; \
	fi

${REPORTS_DIR}/${RMS_FILENAME}.txt: | ${REPORTS_DIR}
	pdftotext ${EXT_DIR}/${RMS_FILENAME}.pdf ${REPORTS_DIR}/${RMS_FILENAME}.txt

${REPORTS_DIR}:
	mkdir -p ${REPORTS_DIR}
