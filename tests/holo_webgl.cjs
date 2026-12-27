// SPDX-License-Identifier: Apache-2.0
// Run with Playwright and Chromium available: node --test tests/holo_webgl.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

test('WebGL draws after linking, distinguishes failures and recovers on reopen', async t => {
  const browser = await chromium.launch({executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined, args: ['--use-gl=angle', '--use-angle=swiftshader',
                                                '--enable-unsafe-swiftshader']});
  t.after(() => browser.close());
  const page = await browser.newPage({reducedMotion: 'reduce', serviceWorkers: 'block'});
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    window.draws = 0;
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (...args) {
      if (window.noGL && args[0].includes('webgl')) return null;
      return getContext.apply(this, args);
    };
    const proto = WebGLRenderingContext.prototype;
    const draw = proto.drawArrays;
    proto.drawArrays = function (...args) {
      const result = draw.apply(this, args);
      if (args[0] === this.POINTS && args[2] === 2 && this.getError() === this.NO_ERROR) {
        window.draws++;
      }
      return result;
    };
    const link = proto.linkProgram;
    proto.linkProgram = function (program) {
      if (!window.breakLink) link.call(this, program);
    };
  });
  const origin = 'https://estate.invalid';
  const root = path.resolve(__dirname, '..');
  let offline = false;
  const now = Math.floor(Date.now() / 1000);
  const metadata = {status: 'REPORTED', pages: 1, observed_at: now, max_age_s: 86400};
  const inventory = {
    public_models: {...metadata, count: 104},
    public_spaces: {...metadata, count: 88, observed_at: now - 86401},
    public_datasets: {...metadata, count: 17, status: 'UNKNOWN'},
  };
  const owner = "org:SZLHOLDINGS";
  const nodes = [{id: owner,kind:"organization",label:"SZLHOLDINGS"},
    {id:"model:SZLHOLDINGS/a",kind:"model",label:"SZLHOLDINGS/a",observed_at:now},
    {id:"space:SZLHOLDINGS/b",kind:"space",label:"SZLHOLDINGS/b",observed_at:now-86401}];
  const graph = {schema:"szl.estate-holo.catalog-graph/v1",scope:"PUBLIC_LISTING_METADATA_ONLY",
    nodes,edges:nodes.slice(1).map(n=>({source:owner,target:n.id,kind:"OBSERVED_NAMESPACE_MEMBER"}))};
  await page.route('**/*' , route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().method() !== 'GET') return route.abort();
    if (url.pathname === '/api/estate') {
      return route.fulfill(offline ? {status: 503, json: {}} :
        {json: {inventory, models: ['SZLHOLDINGS/a'], spaces: ['SZLHOLDINGS/b'], graph}});
    }
    const file = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (!['index.html', 'szl-space-hologram.css', 'szl-space-hologram.js',
          'szl_receipt_feed_client.js', 'receipt-feed.public.json', 'space_node_map.json'].includes(file)) {
      return route.abort();
    }
    return route.fulfill({path: path.join(root, file)});
  });
  for (const mode of ['normal', 'noGL', 'breakLink', 'offline']) {
    offline = mode === 'offline';
    await page.goto(origin + '/');
    await page.evaluate(mode => { window[mode] = true; }, mode);
    const open = page.locator('#holo-fab');
    await open.click();
    const hud = page.locator('#holo-hud');
    await hud.locator('span').first().waitFor();
    const initial = await page.evaluate(() => window.draws);
    if (mode === 'normal') {
      assert.match(await hud.innerText(), /rendered nodes 2/);
      assert.match(await hud.innerText(), /1 reported namespace membership links/);
      assert.equal(await page.locator('#holo-list-items li').count(), 2);
      assert.ok(initial > 0);
      assert.match(await hud.innerText(), /public models 104 · public datasets UNKNOWN · public Spaces UNKNOWN/);
    } else {
      assert.match(await hud.innerText(), offline ? /ESTATE UNREACHABLE/ : /3D VIEW UNAVAILABLE/);
      assert.equal(initial, 0);
      assert.equal(await page.locator('#holo-list-items li').count(), offline ? 0 : 2);
    }
    await page.setViewportSize({width: 320, height: 720});
    if (mode === 'normal') await page.waitForFunction(n => window.draws > n, initial);
    await page.setViewportSize({width: 1280, height: 800});
    await page.keyboard.press('Escape');
    await open.waitFor();
    assert.equal(await page.locator('#holo-panel').getAttribute('aria-hidden'), 'true');
    offline = false;
    await page.evaluate(() => { window.noGL = window.breakLink = false; });
    await open.click();
    await page.waitForFunction(() => window.draws > 0);
    assert.doesNotMatch(await hud.innerText(), /UNREACHABLE|UNAVAILABLE/);
    assert.equal(await page.locator('#holo-offline').isVisible(), false);
    assert.deepEqual(errors, []);
  }
});
