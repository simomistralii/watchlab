## What changes

<!-- One or two sentences: what a user of `watchlab` or a reader of the code will see differently. -->

## How it is checked

<!-- The test, recorded response or published vector that would have caught a mistake here. -->

## Checklist

- [ ] `ruff check .` and `mypy`
- [ ] `pytest` (unit, README, figures and end-to-end tests; no network)
- [ ] `python tools/figures.py --check`, or the figures were regenerated
- [ ] No test or fixture contacts a real endpoint
- [ ] Nothing here accepts, derives from, signs with or stores key material
