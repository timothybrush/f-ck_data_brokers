// Writes the Markdown copies of the pages. Run after editing a page: npm run markdown
import { readFileSync, writeFileSync } from 'node:fs';
import { toMarkdown } from '../src/markdown.js';

for (const [page, path] of [['index', ''], ['data-brokers-debunked', 'data-brokers-debunked']]) {
  const html = readFileSync(new URL(`../public/${page}.html`, import.meta.url), 'utf8');
  writeFileSync(new URL(`../public/${page}.md`, import.meta.url), toMarkdown(html, `https://databrokers.dev/${path}`));
}
