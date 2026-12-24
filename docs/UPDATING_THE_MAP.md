# Updating the map

Update the map and its pictures only when the structure changes (a part, a file or one of the three flows), because the map file is about 2 MB and every update adds that much to the repository history.

The map shows the six parts that make up the product. Tests, guides, the licence and package settings are left out with `ignore` in `floorplan/architecture.json`.

The `floorplan/` folder holds the map's source (`architecture.json` and the descriptions). Floorplan keeps it out of git, so it stays on the computer that made the map. Without it, follow Floorplan's `skills/floorplan/SKILL.md` to write it again.

## 1. Get Floorplan

Skip this if `private/tools/floorplan` is already there.

```sh
git clone https://github.com/haydenschmitty/floorplan private/tools/floorplan
git -C private/tools/floorplan checkout 94f81b463b7617e06d873ac71323ce71644c8399
```

## 2. Refresh

`FLOORPLAN_AGENT=none` stops Floorplan writing notes into the project. Skip its "recent work" step: the export leaves recent work out.

```sh
FP=private/tools/floorplan/skills/floorplan
FLOORPLAN_AGENT=none node $FP/scripts/refresh.mjs .
```

If it lists unassigned files, add them to a part in `floorplan/architecture.json`, or to `ignore` if they are tests or guides. If it lists files to describe, fill in the worksheets from `node $FP/scripts/describe.mjs .` (under `floorplan/descriptions/`), then build again:

```sh
node $FP/scripts/build.mjs . --no-claude-md
```

Repeat until there are no errors, no unassigned files and every description is done.

## 3. Export

```sh
node floorplan/serve.mjs --export docs/perfshyft-map.html --include flows,notes
```

Do not add `health` or `recent`.

## 4. Pictures

GitHub shows README pictures about 830 px wide, so every picture is checked at that width.

* `map-light.png` and `map-dark.png` show only the map's boxes and lines. The script takes them from a temporary copy of the export with bigger box text. The exported map is not changed.
* `flow-decision-light.svg` and `flow-blocked-light.svg` are written by hand. Edit them when a flow changes, then make the dark ones with the map's dark colours:

```sh
for f in docs/images/flow-decision docs/images/flow-blocked; do
  sed -e 's/#f3f3f1/#0f0f0f/g' -e 's/#d2d2ce/#1f1f1f/g' -e 's/fill="#ffffff"/fill="#191919"/g' \
      -e 's/stroke="#000000" stroke-opacity="0.1"/stroke="#ffffff" stroke-opacity="0.09"/g' -e 's/flood-opacity="0.08"/flood-opacity="0.5"/' \
      -e 's/#161616/#ececec/g' -e 's/#8a8e93/#6e6e6e/g' -e 's/#3b6fd1/#8fb4ff/g' -e 's/#1a8a5b/#6fd7a8/g' \
      -e 's/#c94a4a/#f28b8b/g' -e 's/#b42323/#f6a5a5/g' "$f-light.svg" > "$f-dark.svg"
done
```

The script needs Node 22 or newer and Google Chrome (set `CHROME` if it is somewhere else). Save it as `private/map-images.mjs`, then run it from the repository root:

```sh
node private/map-images.mjs
```

It writes the two map pictures, checks all six pictures and leaves 830 px copies in `private/preview/`. It fails if a map box title is under 12 px or flow text is under 13 px at 830 px, if text is cut off or spills out of its box, if a flow picture loads anything from outside, or if a map picture reaches 500 KB. If more parts ever make the titles too small, show only the main path in the picture: Connections to coding tools, Language guard, Decision maker and Language rules.

```js
// Takes the two map pictures from docs/perfshyft-map.html and checks every README picture at 830 px,
// about the width GitHub shows it. The flow pictures are hand written SVG files that this only checks.
// Run from the repository root. Temporary files live in private/map-images and are removed;
// 830 px copies to look at are left in private/preview.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const WIDTH = 830;
const MIN_TITLE = 12; // box titles on the map, px at WIDTH
const MIN_FLOW_TEXT = 13; // all text in the flow pictures, px at WIDTH
const MARGIN = 20; // around the boxes and lines, px at WIDTH

const chromeApp = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const work = path.resolve('private/map-images');
const preview = path.resolve('private/preview');
fs.rmSync(work, { recursive: true, force: true });
fs.mkdirSync(path.join(work, 'home'), { recursive: true });
fs.mkdirSync(preview, { recursive: true });

// The map pictures show only the boxes and their lines. A temporary copy of the export gets bigger box
// text, taller boxes, closer columns and stronger lines so it can be read at WIDTH. The exported map is
// not changed.
let html = fs.readFileSync('docs/perfshyft-map.html', 'utf8');
const patch = (from, to) => {
  if (!(typeof from === 'string' ? html.includes(from) : from.test(html))) throw new Error(`the exported map no longer contains: ${from}`);
  html = html.replace(from, () => to);
};
// The export only runs scripts whose checksum it lists, so the changed temporary copy has to drop that list.
patch(/<meta http-equiv="Content-Security-Policy"[^>]*>/, '');
patch('node: [300, 128]', 'node: [320, 180]');
patch("'elk.layered.spacing.nodeNodeBetweenLayers': '130'", "'elk.layered.spacing.nodeNodeBetweenLayers': '72'");
patch('</head>', `<style>
header, #context, #zoom, #panel, #panel-resize, #ask, #flowbar, #madewith, #tooltip, #toast { display: none !important; }
.title { font-size: 30px !important; line-height: 36px !important; }
.desc { font-size: 22px !important; line-height: 28px !important; max-height: 56px !important; }
.foot { display: none !important; }
.edge .trace { stroke-opacity: .85 !important; }
</style></head>`);
const mapCopy = path.join(work, 'map.html');
fs.writeFileSync(mapCopy, html);

const chrome = spawn(chromeApp, [
  '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${work}/profile`, '--no-first-run',
  '--no-default-browser-check', '--use-mock-keychain', '--password-store=basic', '--disable-background-networking',
  '--disable-component-update', '--disable-sync', '--disable-breakpad', '--disable-gpu', '--hide-scrollbars', 'about:blank',
], { stdio: 'ignore', env: { ...process.env, HOME: `${work}/home`, CFFIXED_USER_HOME: `${work}/home`, TMPDIR: `${work}/` } });
const closed = new Promise((done) => chrome.on('exit', done));
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const problems = [];
const check = (ok, message) => { if (!ok) problems.push(message); };

try {
  const portFile = `${work}/profile/DevToolsActivePort`;
  for (let i = 0; i < 100 && !fs.existsSync(portFile); i++) await sleep(100);
  const port = fs.readFileSync(portFile, 'utf8').split('\n')[0];
  const target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page');
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((done) => ws.addEventListener('open', done, { once: true }));
  let id = 0;
  const waiting = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); waiting.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((done, fail) => {
    waiting.set(++id, (m) => (m.error ? fail(new Error(`${method}: ${m.error.message}`)) : done(m.result)));
    ws.send(JSON.stringify({ id, method, params }));
  });
  const run = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true });
    if (r.exceptionDetails) throw new Error(`failed on the page: ${expression}`);
    return r.result.value;
  };
  const view = (width, height, dpr) => send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile: false });
  const load = async (url, theme) => {
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
    await send('Page.navigate', { url: 'about:blank' });
    await send('Page.navigate', { url });
    await sleep(2500);
  };
  const save = async (file, clip) => {
    const { data } = await send('Page.captureScreenshot', { format: 'png', ...(clip && { clip: { ...clip, scale: 1 } }) });
    fs.writeFileSync(file, Buffer.from(data, 'base64'));
  };
  // A copy of a picture as GitHub shows it, WIDTH px wide.
  const shrunk = async (file, name, height) => {
    const page = path.join(work, 'shrunk.html');
    fs.writeFileSync(page, `<body style="margin:0"><img src="${pathToFileURL(file).href}" style="display:block;width:${WIDTH}px">`);
    await view(WIDTH, Math.round(height), 1);
    await load(pathToFileURL(page).href, 'light');
    await save(path.join(preview, `${name}.png`));
  };

  for (const theme of ['light', 'dark']) {
    await view(2400, 1400, 1);
    await load(`${pathToFileURL(mapCopy).href}#tour=0`, theme);
    const measure = async () => {
      await run(`document.querySelector('#z-fit').click()`);
      await sleep(900);
      return run(`(() => {
        const view = document.querySelector('#viewport');
        const k = view.getScreenCTM().a;
        const { x, y, width, height } = view.getBoundingClientRect();
        const titles = [...view.querySelectorAll('.title')].map((e) => parseFloat(getComputedStyle(e).fontSize) * k);
        const cut = [...view.querySelectorAll('.title, .desc')].filter((e) => e.scrollHeight > e.clientHeight + 1).map((e) => e.textContent);
        return { x, y, width, height, boxes: titles.length, title: Math.min(...titles), cut };
      })()`);
    };
    const first = await measure();
    const clipWidth = first.width * (WIDTH / (WIDTH - 2 * MARGIN));
    await view(2400, 1400, (2 * WIDTH) / clipWidth); // the PNG comes out twice WIDTH wide
    const m = await measure();
    const margin = (clipWidth - m.width) / 2;
    const clip = { x: m.x - margin, y: m.y - margin, width: clipWidth, height: m.height + 2 * margin };
    const title = (m.title * WIDTH) / clipWidth;
    const file = `docs/images/map-${theme}.png`;
    await save(file, clip);
    const kb = fs.statSync(file).size / 1024;
    console.log(`${file}  ${kb.toFixed(0)} KB  ${m.boxes} boxes  box titles ${title.toFixed(1)} px at ${WIDTH}`);
    check(title >= MIN_TITLE, `${file}: box titles are under ${MIN_TITLE} px at ${WIDTH}`);
    check(!m.cut.length, `${file}: cut off text: ${m.cut.join(', ')}`);
    check(clip.x >= 0 && clip.y >= 0, `${file}: the map is larger than the browser window`);
    check(kb < 500, `${file}: 500 KB or more`);
    await shrunk(path.resolve(file), `map-${theme}`, (clip.height * WIDTH) / clipWidth);
  }

  for (const name of ['flow-decision-light', 'flow-decision-dark', 'flow-blocked-light', 'flow-blocked-dark']) {
    const file = path.resolve(`docs/images/${name}.svg`);
    check(!/<image|<foreignObject|@import|href=|src=|url\((?!#)/.test(fs.readFileSync(file, 'utf8')), `${name}: loads something from outside the file`);
    await view(WIDTH, 600, 1);
    await load(pathToFileURL(file).href, 'light');
    const m = await run(`(() => {
      const svg = document.documentElement;
      const scale = ${WIDTH} / svg.viewBox.baseVal.width;
      const texts = [...svg.querySelectorAll('text')];
      const spill = texts.filter((t) => {
        const a = t.getBBox(), b = t.closest('g.step').querySelector('rect').getBBox();
        return a.x < b.x + 8 || a.x + a.width > b.x + b.width - 8 || a.y < b.y || a.y + a.height > b.y + b.height;
      }).map((t) => t.textContent);
      return { height: svg.viewBox.baseVal.height * scale, text: Math.min(...texts.map((t) => parseFloat(getComputedStyle(t).fontSize) * scale)), spill };
    })()`);
    console.log(`docs/images/${name}.svg  smallest text ${m.text.toFixed(1)} px at ${WIDTH}`);
    check(m.text >= MIN_FLOW_TEXT, `${name}: text is under ${MIN_FLOW_TEXT} px at ${WIDTH}`);
    check(!m.spill.length, `${name}: text outside its box: ${m.spill.join(', ')}`);
    await shrunk(file, name, m.height);
  }
} finally {
  chrome.kill();
  await closed;
  await sleep(2000); // Chrome's helper processes exit a little later and would recreate the folder
  fs.rmSync(work, { recursive: true, force: true });
}
if (problems.length) {
  console.error(problems.join('\n'));
  process.exitCode = 1;
}
```

## 5. Check

Open the 830 px copies in `private/preview/`: the text must be easy to read and nothing cut off. Open `docs/perfshyft-map.html` with the network off, press Start here and play each flow. Before committing, search it for names, home folder paths and secrets. After pushing, look at the README on GitHub in light and dark.
