## What and why

## Checks
- [ ] `ruff check src tests --ignore E702,E701`, `mypy`, `pytest` and `node --test tests/js/engine.test.mjs` pass
- [ ] An engine change has a case in `tests/js/engine_cases.mjs`
- [ ] The `?v=` tag is raised if `app.js`, `sim.js` or `styles.css` changed
- [ ] A line in CHANGELOG.md
- [ ] Only synthetic data; no real site files, surveys, fleet or production records, or coordinates
