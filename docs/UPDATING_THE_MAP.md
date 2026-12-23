# Updating the map

Update the map and its images only when the structure changes (a part, a file or one of the three flows), because the map file is about 2 MB and every update adds that much to the repository history.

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

If it lists unassigned files, add them to a part in `floorplan/architecture.json`. If it lists files to describe, fill in the worksheets from `node $FP/scripts/describe.mjs .` (under `floorplan/descriptions/`), then build again:

```sh
node $FP/scripts/build.mjs . --no-claude-md
```

Repeat until there are no errors, no unassigned files and every description is done.

## 3. Export

```sh
node floorplan/serve.mjs --export docs/perfshyft-map.html --include flows,notes
```

Do not add `health` or `recent`.

## 4. Retake the images

Needs Node 22 or newer and Google Chrome (set `CHROME` if it is somewhere else). Save the script below as `private/map-images.mjs`, then run it from the repository root:

```sh
node private/map-images.mjs
```

It writes `docs/images/map-light.png`, `map-dark.png`, `flow-decision.png` and `flow-blocked.png`, and fails if an image reaches 500 KB.

```js
// Retakes the four README images from docs/perfshyft-map.html with headless Chrome.
// Run from the repository root. The browser profile lives in private/map-images and is removed afterwards.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const chromeApp = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const map = pathToFileURL(path.resolve('docs/perfshyft-map.html')).href + '#tour=0';
const work = path.resolve('private/map-images');
fs.rmSync(work, { recursive: true, force: true });
fs.mkdirSync(path.join(work, 'home'), { recursive: true });
fs.mkdirSync('docs/images', { recursive: true });
const chrome = spawn(chromeApp, [
  '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${work}/profile`, '--no-first-run',
  '--no-default-browser-check', '--use-mock-keychain', '--password-store=basic', '--disable-background-networking',
  '--disable-component-update', '--disable-sync', '--disable-breakpad', '--hide-scrollbars', 'about:blank',
], { stdio: 'ignore', env: { ...process.env, HOME: `${work}/home`, CFFIXED_USER_HOME: `${work}/home`, TMPDIR: `${work}/` } });
const closed = new Promise((done) => chrome.on('exit', done));
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

try {
  const portFile = `${work}/profile/DevToolsActivePort`;
  for (let i = 0; i < 100 && !fs.existsSync(portFile); i++) await sleep(100);
  const port = fs.readFileSync(portFile, 'utf8').split('\n')[0];
  const page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((done) => ws.addEventListener('open', done, { once: true }));
  let id = 0;
  const waiting = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); waiting.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((done, fail) => {
    waiting.set(++id, (m) => (m.error ? fail(new Error(m.error.message)) : done(m.result)));
    ws.send(JSON.stringify({ id, method, params }));
  });
  const run = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true });
    if (r.exceptionDetails) throw new Error(`failed on the map: ${expression}`);
    return r.result.value;
  };
  const click = async (selector) => { await run(`document.querySelector(${JSON.stringify(selector)}).click()`); await sleep(900); };

  await send('Emulation.setDeviceMetricsOverride', { width: 1100, height: 700, deviceScaleFactor: 2, mobile: false });
  const open = async (theme) => {
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
    await send('Page.navigate', { url: 'about:blank' });
    await send('Page.navigate', { url: map });
    await sleep(2500);
    if (!(await run(`document.body.classList.contains('no-panel')`))) await click('#btn-panel');
    await click('#z-fit');
  };
  const shot = async (name) => {
    await sleep(600);
    const { data } = await send('Page.captureScreenshot', { format: 'png' });
    const file = `docs/images/${name}.png`;
    fs.writeFileSync(file, Buffer.from(data, 'base64'));
    const kb = fs.statSync(file).size / 1024;
    console.log(`${file}  ${kb.toFixed(0)} KB`);
    if (kb >= 500) process.exitCode = 1;
  };
  // A flow image shows one step, chosen so both ends of it sit on the top level board.
  const flow = async (flowId, step, name) => {
    await open('light');
    await click('#flows-btn');
    await click(`[data-flow="${flowId}"]`);
    for (let i = 1; i < step; i++) await click('#fl-next');
    await shot(name);
  };

  await open('light');
  await shot('map-light');
  await open('dark');
  await shot('map-dark');
  await flow('build-an-app', 3, 'flow-decision');
  await flow('wrong-language', 3, 'flow-blocked');
} finally {
  chrome.kill();
  await closed;
  await sleep(2000); // Chrome's helper processes exit a little later and would recreate the folder
  fs.rmSync(work, { recursive: true, force: true });
}
```

## 5. Check

Open all four images: the text must be readable and nothing cut off. Open `docs/perfshyft-map.html` with the network off, press Start here and play each flow. Before committing, search it for names, home folder paths and secrets.
