// Paints the share card (og-card.js) to PNG.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import satori, { init as initLayout } from 'satori/standalone';
import { Resvg, initWasm } from '@resvg/resvg-wasm';
import { ogCard, OG_WIDTH, OG_HEIGHT } from './og-card.js';

const font = (file) => readFileSync(new URL(`./og-fonts/${file}`, import.meta.url));
const wasm = (name) => readFileSync(fileURLToPath(import.meta.resolve(name)));

/** The card as PNG bytes. mark: the PNG bytes of the logo. */
export async function renderOg(snapshot, mark) {
  await Promise.all([initLayout(wasm('satori/layout.wasm')), initWasm(wasm('@resvg/resvg-wasm/index_bg.wasm'))]);
  const svg = await satori(ogCard(snapshot, `data:image/png;base64,${mark.toString('base64')}`), {
    width: OG_WIDTH,
    height: OG_HEIGHT,
    fonts: [
      { name: 'Geist', data: font('Geist-Black.ttf'), weight: 900, style: 'normal' },
      { name: 'Geist', data: font('Geist-Bold.ttf'), weight: 700, style: 'normal' },
      { name: 'JetBrains Mono', data: font('JetBrainsMono-500.ttf'), weight: 500, style: 'normal' },
      { name: 'JetBrains Mono', data: font('JetBrainsMono-700.ttf'), weight: 700, style: 'normal' },
    ],
  });
  return Buffer.from(new Resvg(svg, { fitTo: { mode: 'width', value: OG_WIDTH } }).render().asPng());
}
