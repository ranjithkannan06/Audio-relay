const fs = require('fs');
const path = require('path');

console.log("--- Testing Frontend UI & CSS Integrity ---");

const jsPath = path.join(__dirname, 'web', 'script.js');
const cssPath = path.join(__dirname, 'web', 'style.css');
const htmlPath = path.join(__dirname, 'web', 'index.html');

const jsContent = fs.readFileSync(jsPath, 'utf8');
const cssContent = fs.readFileSync(cssPath, 'utf8');
const htmlContent = fs.readFileSync(htmlPath, 'utf8');

// 1. Check CSS FSM classes & animations
const requiredCss = [
  '.output-live-state.state-playing',
  '.output-live-state.state-gated',
  '.output-live-state.state-resetting',
  '.output-live-state.state-error',
  '.output-reset',
  '.card-telemetry-row',
  '.telemetry-pill'
];

requiredCss.forEach(selector => {
  if (!cssContent.includes(selector)) {
    console.error(`FAIL: Missing CSS selector ${selector}`);
    process.exit(1);
  }
  console.log(`  [PASS] CSS contains ${selector}`);
});

// 2. Check JS functions & integrations
const requiredJsTokens = [
  'getDeviceFSMState',
  'resettingDevices',
  'state-resetting',
  'state-gated',
  'Gated (Muted)',
  'output-reset',
  '/api/audio_outputs/reset',
  'telemetry-buffer',
  'telemetry-drift',
  'telemetry-delay'
];

requiredJsTokens.forEach(token => {
  if (!jsContent.includes(token)) {
    console.error(`FAIL: Missing JS token ${token}`);
    process.exit(1);
  }
  console.log(`  [PASS] JS contains token '${token}'`);
});

console.log("\nALL FRONTEND INTEGRITY CHECKS PASSED!");
