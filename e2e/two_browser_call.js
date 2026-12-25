#!/usr/bin/env node
// Browser end-to-end run of a Campuslink random call (see e2e/README.md).
//
// Two headless Chromium contexts (separate cookies and storage, synthetic
// camera and microphone) log in as students of two colleges, choose
// cross-college mode, get paired, connect a real WebRTC call through the
// production React build, exchange an in-call chat message and end the call.
//
// It then measures match-discovery latency: user A waits in the queue, user B
// clicks Connect at a random point of A's 650 ms poll cycle, and we time B's
// click -> A's call view. This is done with the server's match_found push
// (the normal client) and with the push suppressed (polling only).
//
// Usage: node e2e/two_browser_call.js [--trials 10] [--out test_reports/e2e_browser_call.json] [--shots dir]

const fs = require('fs');
const path = require('path');
const { execSync } = require('child_process');
const { chromium } = require('playwright');

const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(`--${name}`);
  return index >= 0 ? args[index + 1] : fallback;
};
const BASE = option('base', 'http://127.0.0.1:3000');
const TRIALS = Number(option('trials', '10'));
const OUT = option('out', path.join(__dirname, '..', 'test_reports', 'e2e_browser_call.json'));
const SHOTS = option('shots', null);
const PASSWORD = 'DemoPass123!';

const log = (...parts) => console.log(new Date().toISOString().slice(11, 23), ...parts);
const percentile = (values, p) => {
  const sorted = [...values].sort((a, b) => a - b);
  const rank = (p / 100) * (sorted.length - 1);
  const low = Math.floor(rank);
  const high = Math.ceil(rank);
  return sorted[low] + (sorted[high] - sorted[low]) * (rank - low);
};
const summarize = (values) => ({
  n: values.length,
  min_ms: Math.min(...values),
  p50_ms: percentile(values, 50),
  p95_ms: percentile(values, 95),
  max_ms: Math.max(...values),
  mean_ms: values.reduce((sum, value) => sum + value, 0) / values.length,
});
const shot = async (page, name) => {
  if (SHOTS) {
    fs.mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: path.join(SHOTS, name) });
  }
};

async function login(context, email, screenshotName) {
  const page = await context.newPage();
  await page.goto(`${BASE}/login`);
  await page.getByTestId('login-email-input').fill(email);
  await page.getByTestId('login-password-input').fill(PASSWORD);
  if (screenshotName) await shot(page, screenshotName);
  await page.getByTestId('login-submit-btn').click();
  await page.getByTestId('connect-cross_college').waitFor({ timeout: 15000 });
  // Records when the call view mounts, and lets a run suppress match_found.
  await page.evaluate(() => {
    // The app's own listener is registered first, so the event is dropped at
    // dispatch time rather than by a later listener.
    window.__blockMatchFound = false;
    const dispatch = window.dispatchEvent.bind(window);
    window.dispatchEvent = (event) => (
      window.__blockMatchFound && event.type === 'campuslink:match_found' ? true : dispatch(event)
    );
    window.__callViewAt = null;
    new MutationObserver(() => {
      if (!window.__callViewAt && document.querySelector('[data-testid="end-call-btn"]')) {
        window.__callViewAt = Date.now();
      }
      if (!document.querySelector('[data-testid="end-call-btn"]')) window.__callViewAt = null;
    }).observe(document.body, { childList: true, subtree: true });
  });
  return page;
}

const remoteVideoPlaying = () => [...document.querySelectorAll('video')]
  .some((video) => !video.muted && video.videoWidth > 0 && video.readyState >= 2);

async function functionalRun(a, b) {
  const t0 = Date.now();
  await a.getByTestId('connect-cross_college').click();
  await a.getByTestId('cancel-matching-btn').waitFor();
  await shot(a, 'matching.png');
  await b.waitForTimeout(500);
  await b.getByTestId('connect-cross_college').click();
  for (const page of [a, b]) await page.getByTestId('end-call-btn').waitFor({ timeout: 20000 });
  for (const page of [a, b]) await page.waitForFunction(remoteVideoPlaying, null, { timeout: 30000 });
  const connectedMs = Date.now() - t0;
  await a.waitForSelector('text=Connected', { timeout: 15000 });

  await a.getByTestId('chat-btn').click();
  await a.getByPlaceholder('Type a message...').fill('Hi from IIIT Lucknow!');
  await a.getByPlaceholder('Type a message...').press('Enter');
  await b.getByTestId('chat-btn').click();
  await b.locator('text=Hi from IIIT Lucknow!').waitFor({ timeout: 10000 });
  await a.waitForTimeout(1500);
  await shot(a, 'call_a.png');
  await shot(b, 'call_b.png');

  // B ends the call: B returns to the modes screen, A (peer_left) requeues.
  await b.getByTestId('end-call-btn').click();
  await b.getByTestId('connect-cross_college').waitFor({ timeout: 10000 });
  await a.getByTestId('cancel-matching-btn').waitFor({ timeout: 10000 });
  await a.getByTestId('cancel-matching-btn').click();
  await a.getByTestId('connect-cross_college').waitFor({ timeout: 10000 });
  return {
    paired_in_call_view: true,
    remote_video_playing_both_sides: true,
    chat_delivered: true,
    end_call_returns_peer_to_queue: true,
    first_click_to_both_videos_ms: connectedMs,
  };
}

async function discoveryTrial(a, b, blockPush) {
  await a.evaluate((block) => { window.__blockMatchFound = block; }, blockPush);
  await a.getByTestId('connect-cross_college').click();
  await a.getByTestId('cancel-matching-btn').waitFor();
  // Random phase relative to A's poll timer.
  await a.waitForTimeout(700 + Math.floor(Math.random() * 700));
  const clickedAt = await b.evaluate(() => Date.now());
  await b.getByTestId('connect-cross_college').click();
  await a.waitForFunction(() => window.__callViewAt !== null, null, { timeout: 15000 });
  const seenAt = await a.evaluate(() => window.__callViewAt);
  await a.waitForFunction(remoteVideoPlaying, null, { timeout: 30000 });
  const videoAt = await a.evaluate(() => Date.now());
  await b.getByTestId('end-call-btn').waitFor();
  await b.getByTestId('end-call-btn').click();
  await b.getByTestId('connect-cross_college').waitFor({ timeout: 10000 });
  await a.getByTestId('cancel-matching-btn').waitFor({ timeout: 10000 });
  await a.getByTestId('cancel-matching-btn').click();
  await a.getByTestId('connect-cross_college').waitFor({ timeout: 10000 });
  return { discovery_ms: seenAt - clickedAt, click_to_remote_video_ms: videoAt - clickedAt };
}

(async () => {
  const browser = await chromium.launch({
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  });
  const contextOptions = { viewport: { width: 1280, height: 800 }, permissions: ['camera', 'microphone'] };
  const ctxA = await browser.newContext(contextOptions);
  const ctxB = await browser.newContext(contextOptions);

  const landing = await ctxA.newPage();
  await landing.goto(BASE);
  await landing.getByTestId('get-started-btn').waitFor();
  await shot(landing, 'landing.png');
  await landing.close();

  const a = await login(ctxA, 'asha@iiitl.ac.in', 'login.png');
  const b = await login(ctxB, 'bilal@iitb.ac.in');
  await a.waitForTimeout(800);
  await shot(a, 'dashboard.png');
  log('logged in');

  const functional = await functionalRun(a, b);
  log('functional run ok', functional);

  const results = { push: [], poll_only: [] };
  for (let trial = 0; trial < TRIALS; trial += 1) {
    for (const variant of trial % 2 ? ['poll_only', 'push'] : ['push', 'poll_only']) {
      const outcome = await discoveryTrial(a, b, variant === 'poll_only');
      results[variant].push(outcome);
      log(variant, outcome);
    }
  }

  await a.getByTestId('tab-history').click();
  await a.waitForTimeout(1200);
  await shot(a, 'history.png');
  const browserVersion = browser.version();
  await browser.close();

  let gitCommit = null;
  try {
    gitCommit = execSync('git rev-parse HEAD', { cwd: __dirname }).toString().trim();
  } catch (error) { /* not a git checkout */ }

  const report = {
    generated_at: new Date().toISOString(),
    git_commit: gitCommit,
    environment: {
      browser: `Chromium ${browserVersion} (headless, Playwright)`,
      media: 'Chromium synthetic camera and microphone (--use-fake-device-for-media-stream)',
      topology: 'Both browsers, the React production build and the backend on one machine (127.0.0.1)',
      backend: 'backend/server.py served by uvicorn; in-memory MongoDB (mongomock_motor) and in-memory queues',
      node: process.version,
    },
    functional,
    discovery: {
      methodology: 'A waits in cross-college mode; after a random 700-1400 ms B clicks Connect. '
        + 'discovery_ms = B click -> A call view mounted; click_to_remote_video_ms = B click -> A playing '
        + "B's video. push: normal client (server emits match_found to A). poll_only: the event is "
        + 'suppressed in the page, so A learns of the match at its next 650 ms poll. Variants alternate.',
      caveats: 'Loopback only: no network latency, NAT or TURN. Headless rendering. Small sample.',
      push: { ...summarize(results.push.map((r) => r.discovery_ms)), trials: results.push },
      poll_only: { ...summarize(results.poll_only.map((r) => r.discovery_ms)), trials: results.poll_only },
      push_click_to_remote_video: summarize(results.push.map((r) => r.click_to_remote_video_ms)),
      poll_only_click_to_remote_video: summarize(results.poll_only.map((r) => r.click_to_remote_video_ms)),
    },
  };
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, `${JSON.stringify(report, null, 2)}\n`);
  log('E2E OK ->', OUT);
})().catch((error) => {
  console.error('E2E FAILED', error);
  process.exit(1);
});
