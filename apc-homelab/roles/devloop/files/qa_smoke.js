#!/usr/bin/env node
// Preview QA's fixed browser check: open the app's pages, signed in, and report server errors.
// No Claude and no clicking, only GET navigation, so it is safe against a live database.
//
//   devloop-qa-smoke.js <job.json>
//   job: {base, storageState, paths, maxPages, mcp, executablePath, errorText}
//   stdout: {"visited": [...], "problems": [{"page": "...", "issue": "..."}]}
'use strict';

const fs = require('fs');
const path = require('path');

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
// Playwright is the copy that came with the Playwright MCP server, so the browser builds match.
const mcpDir = path.dirname(fs.realpathSync(job.mcp));
const { chromium } = require(require.resolve('playwright', { paths: [mcpDir] }));

// Links that change something on a plain GET, or leave the app for a payment page.
const SKIP = /(log-?out|sign-?out|delete|remove|unsubscribe|checkout|billing|portal|\/api\/)/i;
const origin = new URL(job.base).origin;
const errorText = new RegExp(job.errorText ||
  'Application error|Internal Server Error|Something went wrong|Could not load [^\n.]{1,40}', 'i');

const problems = [];
const seenProblems = new Set();
function problem(page, issue) {
  const key = `${page} ${issue}`;
  if (!seenProblems.has(key)) {
    seenProblems.add(key);
    problems.push({ page, issue });
  }
}
const short = (u) => {
  const url = new URL(u);
  return url.origin === origin ? url.pathname : url.host + url.pathname;   // never the query
};

(async () => {
  const browser = await chromium.launch(job.executablePath ? { executablePath: job.executablePath } : {});
  const context = await browser.newContext({ storageState: job.storageState });
  const page = await context.newPage();
  let current = '/';

  page.on('response', (r) => {
    const status = r.status();
    let host;
    try { host = new URL(r.url()).hostname; } catch { return; }
    // Supabase answers 4xx for a missing table or function, which the app may swallow.
    if (status >= 500 || (status >= 400 && host.endsWith('.supabase.co'))) {
      problem(current, `${r.request().method()} ${short(r.url())} answered ${status}`);
    }
  });
  page.on('pageerror', (e) => problem(current, `uncaught error: ${String(e.message).slice(0, 300)}`));

  const queue = [...(job.paths && job.paths.length ? job.paths : ['/dashboard'])];
  const visited = [];
  const seen = new Set(queue);
  const starts = new Set(queue);
  while (queue.length && visited.length < (job.maxPages || 30)) {
    current = queue.shift();
    visited.push(current);
    try {
      const res = await page.goto(origin + current, { waitUntil: 'load', timeout: 45000 });
      await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
      if (res && res.status() >= 400 && res.status() < 500) problem(current, `the page answered ${res.status()}`);
      const at = new URL(page.url());
      if (at.origin !== origin || /^\/(signin|login)/.test(at.pathname)) {
        if (starts.has(current)) problem(current, `redirected to ${short(page.url())}: the test user is not signed in`);
        continue;
      }
      const shown = await page.locator('body').innerText({ timeout: 10000 });
      const match = shown.match(errorText);
      if (match) problem(current, `the page shows "${match[0]}"`);
      const links = await page.$$eval('a[href]', (as) => as.map((a) => a.href));
      for (const href of links) {
        const url = new URL(href);
        if (url.origin !== origin || SKIP.test(url.pathname) || seen.has(url.pathname)) continue;
        seen.add(url.pathname);
        queue.push(url.pathname);
      }
    } catch (e) {
      problem(current, `did not load: ${String(e.message).split('\n')[0].slice(0, 300)}`);
    }
  }
  await browser.close();
  process.stdout.write(JSON.stringify({ visited, problems }));
})().catch((e) => {
  process.stderr.write(String(e.message || e).slice(0, 1000));
  process.exit(1);
});
