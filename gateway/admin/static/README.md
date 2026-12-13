Static files for the admin UI.

- `htmx-2.0.11.min.js`: HTMX 2.0.11 (Zero-Clause BSD licence), `dist/htmx.min.js` from the
  npm package `htmx.org@2.0.11`. The tarball was checked against npm's published sha512
  before copying. Served from the gateway itself, so the admin UI loads no third-party
  scripts.
- `admin.css`: the admin UI's own styles.
