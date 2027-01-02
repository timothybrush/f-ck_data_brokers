// Turns the <main> part of the site's own pages into Markdown for AI agents.
// It only knows the tags these pages use. Live GitHub parts are left out: they are
// filled in per request and would go stale in a file.

const decode = (text) => text
  .replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&nbsp;/g, ' ')
  .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');

// Each tag becomes what is put between its neighbours.
const withoutTags = (html, between) => html.split(/<[^>]+>/).join(between);

function inline(html, base) {
  return decode(withoutTags(html
    .replace(/<a\b[^>]*?href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/g, (_, href, label) => `[${withoutTags(label, '').trim()}](${new URL(href, base)})`)
    .replace(/<strong[^>]*>([\s\S]*?)<\/strong>/g, (_, text) => `**${text.trim()}** `)
    .replace(/<code>([\s\S]*?)<\/code>/g, '`$1`'), ' ')).replace(/\s+/g, ' ').replace(/ ([.,;:])/g, '$1').trim();
}

export function toMarkdown(html, base) {
  let main = html.match(/<main[^>]*>([\s\S]*?)<\/main>/)[1]
    .replace(/<section[^>]*id="(?:live|contributors)"[\s\S]*?<\/section>/g, '')
    .replace(/<(\w+)[^>]*\bdata-live="[^"]*"[^>]*>[\s\S]*?<\/\1>/g, '')
    .replace(/<img[^>]*>|<svg[\s\S]*?<\/svg>/g, '');
  const blocks = [];
  const keep = (text) => `\n\n@@${blocks.push(text) - 1}@@\n\n`;
  main = main
    .replace(/<pre[^>]*><code>([\s\S]*?)<\/code><\/pre>/g, (_, code) => keep(`\`\`\`\n${decode(code)}\n\`\`\``))
    .replace(/<table[^>]*>([\s\S]*?)<\/table>/g, (_, table) => {
      const rows = [...table.matchAll(/<tr>([\s\S]*?)<\/tr>/g)]
        .map(([, row]) => [...row.matchAll(/<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/g)].map(([, cell]) => inline(cell, base)));
      return keep([rows[0], rows[0].map(() => '---'), ...rows.slice(1)].map((row) => `| ${row.join(' | ')} |`).join('\n'));
    })
    .replace(/<ol class="myth-points">([\s\S]*?)<\/ol>/g, '$1')
    .replace(/<li>\s*(<h3>)/g, '$1')
    .replace(/<h([1-3])[^>]*>([\s\S]*?)<\/h\1>/g, (_, level, text) => keep(`${'#'.repeat(level)} ${inline(text, base)}`))
    .replace(/<(ul|ol)[^>]*>([\s\S]*?)<\/\1>/g, (_, kind, list) => keep([...list.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)]
      .map(([, item], index) => `${kind === 'ol' ? `${index + 1}.` : '-'} ${inline(item, base)}`).join('\n')))
    .replace(/<div class="actions">([\s\S]*?)<\/div>/g, (_, links) => keep([...links.matchAll(/<a\b[\s\S]*?<\/a>/g)].map(([link]) => `- ${inline(link, base)}`).join('\n')))
    .replace(/<(p|summary|figcaption)\b[^>]*>([\s\S]*?)<\/\1>/g, (_, tag, text) => keep(inline(text, base)));
  return `${main.split(/\n\s*\n/).map((part) => {
    const block = part.trim().match(/^@@(\d+)@@$/);
    return block ? blocks[block[1]] : inline(part, base);
  }).filter(Boolean).join('\n\n')}\n`;
}
