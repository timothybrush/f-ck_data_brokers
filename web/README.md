# databrokers.dev

The website at [databrokers.dev](https://databrokers.dev/). GitHub Pages serves it, and [the Website workflow](../.github/workflows/website.yml) builds it: after every change in this folder, and every hour so the numbers stay current.

- `public/` holds the pages, styles and scripts.
- `src/` and `scripts/build.mjs` put in what changes: the stars, the newest commits and issues, the contributors, and the share image. Everything a visitor's browser loads comes from the site itself.

To try a change, with Node 24:

```
cd web
npm ci --ignore-scripts
npm test
npm run build
```

The finished site is in `web/dist`. After editing a page, run `npm run markdown` to renew its Markdown copy.
