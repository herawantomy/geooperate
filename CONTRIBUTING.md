# Contributing to GeoOperate

Thank you for helping. GeoOperate is maintained by one person in their own time, so small, focused changes are
easiest to review.

## Before you start

- For a bug, open an issue with the **Bug report** template. Attach a small **synthetic** site that shows it:
  one of the packaged demos (`geooperate demo open-pit --copy DIR`), or a site made with
  `geooperate template` and `geooperate new-site` from made-up numbers.
- For a new feature, open an issue first so we can agree the approach before you write code.
- **Never attach real company data** to an issue or pull request: no site files built from a real mine, surveys,
  fleet lists, dispatch or production records, and no coordinates of a real operation. Issues and pull requests
  are public.

## Development set-up

```bash
git clone https://github.com/herawantomy/geooperate.git
cd geooperate
python -m pip install -e ".[dev,run]"
ruff check src tests --ignore E702,E701
mypy
pytest
node --test tests/js/engine.test.mjs        # engine tests (or open tests/js/run.html through any local web server)
```

The same checks run on every pull request (see `.github/workflows/ci.yml`). A pull request must pass all of them.

## Rules for code

- **One engine.** `src/geooperate/viewer/assets/sim.js` is the simulation for the app, `geooperate run` and the
  tests. Do not copy its logic into Python; call it through `geooperate.runner`.
- Every change to the engine needs a case in `tests/js/engine_cases.mjs` that fails before the change and passes
  after it. Runs must stay repeatable: the same site and seed give the same result.
- After editing `app.js`, `sim.js` or `styles.css`, raise the `?v=` tag in `index.html` and `app.js` so browsers
  load the new files.
- Units: metres, tonnes, seconds in the engine; hours and km/h only at the edges (config and display).
- Problems in a site or a template come back as clear messages (sheet, row, column), not tracebacks.
- Keep the app offline: no CDN links; third-party libraries go in `viewer/assets/vendor` unchanged.
- Lines up to 110 characters; `ruff check` and `mypy` must pass.

## Demo data

The packaged demos are the haulage stage of the **Demo Mine** (`examples/demo_mine`), which is shared with
MineGeo and GeoMinePlan. If you change `examples/demo_mine/build_demo_mine.py`, rebuild it, update all three
repositories and commit `data/`, `results/`, `sites/` and the packaged demos together. Keep demo data synthetic.

## Pull requests

- One topic per pull request, with a short description of what changed and why.
- Add a line under the unreleased version in [CHANGELOG.md](CHANGELOG.md).

By contributing you agree that your contribution is licensed under the MIT licence of this project.
