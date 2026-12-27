# WSPR Publications

This repository is the source of truth for my publication record.
I find it's so hard to keep these up-to-date and in sync across different platforms!
A work-in-progress to figure out how to maintain everything smoothly.

This repository creates a [browseable record](https://avc-adelaide.github.io/wspr-publications/) of the publications here for your viewing pleasure.

## Links to official publication aggregators

* Google Scholar: https://scholar.google.com/citations?user=kxCnpPEAAAAJ
* Scopus: http://www.scopus.com/authid/detail.url?authorId=9734866100
* Adelaide University ressearch profile: https://researchers.adelaide.edu.au/profile/will.robertson
* ORCID: https://orcid.org/0000-0001-7351-8378
* Web of Science: https://www.webofscience.com/wos/author/record/Y-7798-2019

Note that not all of these are as up-to-date as I would like.

## Updating the data

Everything runs with plain Python 3, on a laptop or in a cloud session
(only `make scholar` needs `uv`).

1. `make find` reads the [university profile](https://researchers.adelaide.edu.au/profile/will.robertson) (fed by Aurora) and asks ORCID, OpenAlex and Crossref for papers that are not here yet. It writes them to `reports/candidates.csv`.
   It also lists papers here that the profile is missing. It does not edit the data. Expect some noise (preprints, datasets, corrections); put works to skip for good in `ignored-works.txt`, one DOI or title per line.
2. Add each real one by DOI. Journal papers go into both the CSV and `wspr-papers-journal.bib`:

       python3 scripts/update_pubs.py add 10.1234/abcd --to journal --key smith2026-jsv
       python3 scripts/update_pubs.py add 10.1234/efgh --to conf --key smith2026-icsv

   Papers without a DOI, and theses, are still added by hand.
3. `make check` looks for duplicates and CSV/BibTeX mismatches. `make check-dois` also looks up every DOI.
4. `make site` builds `site/index.html` to preview. Pushing to `main` publishes it.

The PDF and Scholar ID columns are left blank by `add`. `make scholar` fills in Scholar IDs and lists what is on Scholar but not here in `reports/scholar-missing.csv`. It scrapes Google, which may block it at times.

Steps 1, 2 and `make check-dois` need network access to `researchers.adelaide.edu.au`, `pub.orcid.org`, `api.openalex.org`, `api.crossref.org` and `doi.org`; `make scholar` needs `scholar.google.com`.

### Monthly check

`.github/workflows/find-papers.yml` runs `find` on the 3rd of each month and opens an issue (label `new-papers`) if it finds something it has not reported before.
If a source could not be read, the run fails and GitHub emails you.
You can also start it from the repository's Actions tab.
GitHub pauses scheduled workflows after 60 days without repository activity; re-enable it from the Actions tab if that happens.
