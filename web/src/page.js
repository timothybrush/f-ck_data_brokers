// Puts the live parts into the pages.

// Fills each element that carries data-live="name" with the fragment of that name. A slot with no
// fragment keeps the text it has. None of these elements holds another of its own kind.
export function fillLive(html, fragments) {
  const filled = new Set();
  const page = html.replace(/<(\w+)([^<>]*?) data-live="([\w-]+)"([^<>]*)>([\s\S]*?)<\/\1>/g, (all, tag, before, name, after, old) => {
    filled.add(name);
    return `<${tag}${before}${after}>${fragments[name] || old}</${tag}>`;
  });
  const missing = Object.keys(fragments).filter((name) => !filled.has(name));
  if (missing.length) throw new Error(`The page has no place for: ${missing.join(', ')}`);
  return page;
}

// The share image's address carries the card's version, so share caches fetch a new card when the
// numbers change.
export function versionShareImage(html, key) {
  return html.replaceAll('content="https://databrokers.dev/og.png"', `content="https://databrokers.dev/og.png?v=${key}"`);
}
