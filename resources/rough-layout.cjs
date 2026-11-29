// Measure the declared short titles/terms after their reveal on a fixed 1080p composition.
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const puppeteer = require('puppeteer-core');

async function main() {
  const input = path.resolve(process.argv[2]);
  const plan = JSON.parse(fs.readFileSync(input, 'utf8'));
  const pageUrl = pathToFileURL(path.resolve(path.dirname(input), plan.composition)).href;
  const browser = await puppeteer.launch({headless: true, executablePath: process.env.HYPERFRAMES_BROWSER_PATH
    || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  const results = [];
  try {
    for (const width of [1280, 1920]) {
      const page = await browser.newPage();
      await page.setViewport({width, height: width * 9 / 16});
      await page.goto(pageUrl);
      await page.evaluate(async zoom => { document.documentElement.style.zoom = zoom; await document.fonts.ready; }, width / 1920);
      for (const shot of plan.shots) {
        if (!Array.isArray(shot.single_lines)) throw Error(shot.id + ': 缺 single_lines，纯图镜头填 []');
        if (!shot.single_lines.length) continue;
        if (typeof shot.at !== 'number' || !Number.isFinite(shot.at) || shot.at < 0) throw Error(shot.id + ': 缺画面采样秒点');
        const rows = await page.evaluate(({at, selectors, timeline}) => {
          const clock = window.__timelines?.[timeline];
          if (!clock) throw Error('找不到编排时间轴 ' + timeline);
          clock.seek(at, false);
          return selectors.map(selector => {
            const matches = document.querySelectorAll(selector);
            if (matches.length !== 1) return {selector, issue: '选择器须唯一定位文字', matches: matches.length};
            const el = matches[0];
            let box = {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
            for (let parent = el; parent; parent = parent.parentElement) {
              const style = getComputedStyle(parent);
              if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0)
                return {selector, issue: '文字在采样时不可见'};
              const bounds = parent.getBoundingClientRect();
              if (['hidden','clip','auto','scroll'].includes(style.overflowX)) {
                box.left = Math.max(box.left, bounds.left);
                box.right = Math.min(box.right, bounds.right);
              }
              if (['hidden','clip','auto','scroll'].includes(style.overflowY)) {
                box.top = Math.max(box.top, bounds.top);
                box.bottom = Math.min(box.bottom, bounds.bottom);
              }
            }
            const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
            const rects = [];
            while (walker.nextNode()) {
              if (!walker.currentNode.textContent.trim()) continue;
              const range = document.createRange();
              range.selectNodeContents(walker.currentNode);
              rects.push(...Array.from(range.getClientRects()).filter(r => r.width && r.height));
            }
            const lines = [];
            for (const rect of rects.sort((a,b) => a.top - b.top)) {
              const center = (rect.top + rect.bottom) / 2;
              if (!lines.some(line => line.top <= center && line.bottom >= center)) lines.push(rect);
            }
            const clipped = rects.some(r => r.left < box.left - 1 || r.right > box.right + 1 ||
              r.top < box.top - 1 || r.bottom > box.bottom + 1);
            return {selector, text: el.textContent.trim(), lines: lines.length, clipped,
              needs_review: lines.length !== 1 || clipped};
          });
        }, {at: shot.at, selectors: shot.single_lines, timeline: plan.timeline || 'main'});
        results.push({width, shot: shot.id, at: shot.at, rows});
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify(results));
}
main().catch(e => { console.error(e.message); process.exitCode = 1; });
