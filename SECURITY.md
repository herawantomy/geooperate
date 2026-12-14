# Security policy

## Supported versions

Security fixes go into the latest 0.x release.

| Version | Supported |
|---|---|
| latest 0.x | yes |
| older | no, please upgrade |

## Reporting a vulnerability

**Please do not open a public issue for a security problem.** Report it privately through GitHub:
**Security → Report a vulnerability** on this repository. That opens a private advisory that only the
maintainer can see.

Please include the version, what an attacker could do, and the steps to reproduce it, using synthetic data
only. You can expect an acknowledgement within 7 days and a fix or a plan within 30 days. You will be credited
in the release notes unless you prefer not to be.

## What GeoOperate does to limit risk

- `geooperate app` and `geooperate demo` listen on `127.0.0.1` only, serve only the app's own files, the
  packaged demos and the site file you name (path traversal is refused), and stop by themselves once the app's
  browser tab is closed.
- The app makes no internet calls: the 3D and icon libraries ship with the package. Sites opened from disk stay
  in the browser's own storage on your computer.
- Input files (surfaces, surveys, templates, schedules) are only read, never modified.
- No credentials are stored or needed.

## Out of scope

- Problems that need an attacker who already controls the user's computer or account.
- Wrong results from wrong inputs or settings. Please report those as ordinary bugs with a synthetic site.
