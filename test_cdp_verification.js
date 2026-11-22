const { spawn, execSync } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');

async function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function httpGet(url) {
  return new Promise((resolve, reject) => {
    http.get(url, res => {
      let data = '';
      res.on('data', chunk => data += chunk);
      res.on('end', () => {
        try {
          resolve({ status: res.statusCode, body: data, json: JSON.parse(data) });
        } catch {
          resolve({ status: res.statusCode, body: data, json: null });
        }
      });
    }).on('error', reject);
  });
}

async function waitForServer(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await httpGet(url);
      if (res.status === 200) return true;
    } catch {}
    await sleep(300);
  }
  return false;
}

async function run() {
  console.log('=== STEP 1: Launching server.py ===');
  const serverProcess = spawn('python', ['server.py'], {
    cwd: __dirname,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  serverProcess.stdout.on('data', d => process.stdout.write(`[SERVER OUT] ${d}`));
  serverProcess.stderr.on('data', d => process.stderr.write(`[SERVER ERR] ${d}`));

  const serverReady = await waitForServer('http://127.0.0.1:5000/api/info', 15000);
  if (!serverReady) {
    console.error('FAIL: server.py did not respond on http://127.0.0.1:5000/api/info');
    serverProcess.kill();
    process.exit(1);
  }
  console.log('SUCCESS: server.py is responding on http://127.0.0.1:5000/api/info');

  console.log('\n=== STEP 2: Launching Headless Chromium/Edge with CDP ===');
  const edgePath = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
  const chromePath = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  const browserPath = fs.existsSync(edgePath) ? edgePath : chromePath;
  console.log('Using browser binary:', browserPath);

  const tmpUserDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'syncspeaker-cdp-'));
  const browserProcess = spawn(browserPath, [
    '--headless=new',
    '--remote-debugging-port=9222',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    `--user-data-dir=${tmpUserDataDir}`,
    'http://127.0.0.1:5000'
  ], { stdio: 'ignore' });

  const cdpReady = await waitForServer('http://127.0.0.1:9222/json/version', 10000);
  if (!cdpReady) {
    console.error('FAIL: Browser CDP not reachable on port 9222');
    browserProcess.kill();
    serverProcess.kill();
    process.exit(1);
  }

  // Get active targets
  const targets = (await httpGet('http://127.0.0.1:9222/json/list')).json;
  console.log(`Discovered ${targets.length} targets`);
  const pageTarget = targets.find(t => t.type === 'page' && t.url.includes('127.0.0.1:5000')) || targets[0];
  console.log('Attaching to page target:', pageTarget.title, pageTarget.url);

  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);

  const consoleEvents = [];
  const networkEvents = [];
  const errors = [];
  let reqId = 1;
  const pendingRequests = new Map();

  function sendCDP(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = reqId++;
      pendingRequests.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  }

  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve);
    ws.addEventListener('error', reject);
  });
  console.log('CDP WebSocket connected!');

  ws.addEventListener('message', event => {
    const msg = JSON.parse(event.data.toString());
    if (msg.id && pendingRequests.has(msg.id)) {
      const { resolve, reject } = pendingRequests.get(msg.id);
      pendingRequests.delete(msg.id);
      if (msg.error) reject(msg.error);
      else resolve(msg.result);
      return;
    }

    if (msg.method === 'Runtime.consoleAPICalled') {
      const text = msg.params.args.map(a => a.value ?? a.description ?? JSON.stringify(a)).join(' ');
      consoleEvents.push({ type: msg.params.type, text });
      console.log(`[BROWSER CONSOLE ${msg.params.type.toUpperCase()}] ${text}`);
      if (msg.params.type === 'error') {
        errors.push(`Console Error: ${text}`);
      }
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const text = msg.params.exceptionDetails.text + ' ' + (msg.params.exceptionDetails.exception?.description || '');
      errors.push(`Exception: ${text}`);
      console.error(`[BROWSER EXCEPTION] ${text}`);
    } else if (msg.method === 'Log.entryAdded') {
      consoleEvents.push({ type: msg.params.entry.level, text: msg.params.entry.text });
      if (msg.params.entry.level === 'error') {
        errors.push(`Log Error: ${msg.params.entry.text}`);
      }
    } else if (msg.method === 'Network.responseReceived') {
      networkEvents.push({
        url: msg.params.response.url,
        status: msg.params.response.status,
        mimeType: msg.params.response.mimeType
      });
    } else if (msg.method === 'Network.loadingFailed') {
      console.warn(`[BROWSER NET FAIL] ${msg.params.errorText} for request ${msg.params.requestId}`);
    }
  });

  await sendCDP('Runtime.enable');
  await sendCDP('Log.enable');
  await sendCDP('Network.enable');
  await sendCDP('Page.enable');

  console.log('\n=== STEP 3: Waiting 5s for Socket.IO connection and genuine sync_state ===');
  await sleep(5000);

  console.log('\n=== STEP 4: Evaluating State & UI in Headless Browser ===');
  async function evalJs(expr) {
    const res = await sendCDP('Runtime.evaluate', { expression: expr, returnByValue: true });
    return res.result.value;
  }

  const pageState = await evalJs(`({
    connState: STATE.connState,
    socketConnected: STATE.socket ? STATE.socket.connected : false,
    socketId: STATE.socket ? STATE.socket.id : null,
    connLabel: document.getElementById('conn-label')?.textContent,
    connIndicatorClass: document.getElementById('conn-indicator')?.className,
    quickConnStatus: document.getElementById('quick-conn-status')?.textContent,
    currentIp: document.getElementById('current-ip')?.textContent,
    deviceCountDisplay: document.getElementById('device-count-display')?.textContent,
    retryBtnDisplay: document.getElementById('btn-conn-retry')?.style.display,
    devicesSize: STATE.devices.size,
    isHostClient: STATE.isHostClient
  })`);

  console.log('Evaluated Browser State:');
  console.log(JSON.stringify(pageState, null, 2));

  console.log('\n=== STEP 5: Verification Assertions ===');
  let allPass = true;

  function assert(name, condition, detail = '') {
    if (condition) {
      console.log(`  PASS: ${name} ${detail}`);
    } else {
      console.error(`  FAIL: ${name} ${detail}`);
      allPass = false;
    }
  }

  console.log('Errors list:', JSON.stringify(errors, null, 2));
  assert('No unhandled JS exceptions or fatal errors', errors.length === 0, `(errors found: ${errors.length})`);
  assert('STATE.connState reaches "connected"', pageState.connState === 'connected', `(was: "${pageState.connState}")`);
  assert('Socket.IO is genuinely connected', pageState.socketConnected === true, `(id: ${pageState.socketId})`);
  assert('conn-label says "Connected"', pageState.connLabel === 'Connected', `(was: "${pageState.connLabel}")`);
  assert('quick-conn-status says "Connected"', pageState.quickConnStatus === 'Connected', `(was: "${pageState.quickConnStatus}")`);
  assert('current-ip is genuine IP, not placeholder', pageState.currentIp && pageState.currentIp !== '---.---.---.---', `(was: "${pageState.currentIp}")`);
  assert('device-count-display is >= 1, not 0', parseInt(pageState.deviceCountDisplay, 10) >= 1, `(was: "${pageState.deviceCountDisplay}")`);
  assert('Retry button exists and is hidden when connected', pageState.retryBtnDisplay === 'none', `(was: "${pageState.retryBtnDisplay}")`);

  console.log(`\nNetwork responses captured: ${networkEvents.length}`);
  networkEvents.forEach(n => console.log(`  [NET] ${n.status} ${n.url}`));

  console.log('\nCleaning up processes...');
  try { ws.close(); } catch {}
  try { browserProcess.kill(); } catch {}
  try { serverProcess.kill(); } catch {}
  try { fs.rmSync(tmpUserDataDir, { recursive: true, force: true }); } catch {}

  if (allPass) {
    console.log('\n>>> ALL AGENT E REQUIREMENTS PASSED FULLY! <<<');
    process.exit(0);
  } else {
    console.error('\n>>> SOME ASSERTIONS FAILED! <<<');
    process.exit(1);
  }
}

run().catch(err => {
  console.error('Unhandled test script error:', err);
  process.exit(1);
});
