// cuse's hands and eyes inside the person's own browser: no debugging port, no
// second Chrome. cuse (agent/web/bridge.py) sends one command at a time; each is
// answered here with the tabs API or with page.js run in the tab.
//
// page.js runs in the extension's own isolated world: it shares the page's DOM
// but not its JavaScript, so a page cannot see or tamper with what cuse keeps
// about it. Clicks and typing are not done here at all: cuse makes them through
// Windows, as real input, at the point page.js reports (agent/web/tab.py).

const OFFSCREEN = 'offscreen.html';

async function keepConnected() {
  if (await chrome.offscreen.hasDocument()) return;
  try {
    await chrome.offscreen.createDocument({
      url: OFFSCREEN, reasons: ['DOM_SCRAPING'],
      justification: 'Holds the connection to the cuse agent on this computer.'});
  } catch (e) {
    if (!String(e.message).includes('Only a single offscreen')) throw e;
  }
}

chrome.runtime.onInstalled.addListener(keepConnected);
chrome.runtime.onStartup.addListener(keepConnected);
chrome.alarms.create('cuse-keep', {periodInMinutes: 1});
chrome.alarms.onAlarm.addListener(keepConnected);
keepConnected();

function product() {
  const brands = (navigator.userAgentData && navigator.userAgentData.brands) || [];
  if (brands.some(b => /Edge/.test(b.brand)) || / Edg\//.test(navigator.userAgent)) return 'edge';
  return 'chrome';
}

// One per browser profile, kept for good: two profiles open at once are two
// connections, and cuse tells them apart by it.
async function instance() {
  let {instance} = await chrome.storage.local.get('instance');
  if (!instance) {
    instance = crypto.randomUUID();
    await chrome.storage.local.set({instance});
  }
  return instance;
}

const tabRow = t => ({id: t.id, windowId: t.windowId, active: t.active, title: t.title || '',
                      url: t.url || '', openerTabId: t.openerTabId ?? null, status: t.status});

// Run page.js's function `fn` in the tab's top frame. page.js is injected the
// first time a document is asked anything, and again after every navigation.
async function run(tab, fn, arg) {
  const call = () => chrome.scripting.executeScript({
    target: {tabId: tab, frameIds: [0]},
    func: (fn, arg) => globalThis.__cuseRun ? {value: globalThis.__cuseRun[fn](arg)} : {missing: true},
    args: [fn, arg ?? null]});
  let [result] = await call();
  if (result && result.result && result.result.missing) {
    await chrome.scripting.executeScript({target: {tabId: tab, frameIds: [0]}, files: ['page.js']});
    [result] = await call();
  }
  if (!result || !result.result) return {error: 'the page gave no answer'};
  return {value: result.result.value ?? null};
}

async function handle(m) {
  switch (m.cmd) {
    case 'hello':
      return {browser: product(), instance: await instance(),
              version: navigator.userAgent.match(/Chrom(e|ium)\/([\d.]+)/)?.[2] || ''};
    case 'status':
      chrome.action.setBadgeText({text: m.connected ? 'on' : ''});
      chrome.action.setTitle({title: m.connected ? 'cuse bridge: cuse is connected'
                                                 : 'cuse bridge: waiting for cuse'});
      return {};
    case 'tabs':
      return {value: (await chrome.tabs.query({})).map(tabRow)};
    case 'run':
      return await run(m.tab, m.fn, m.arg);
    case 'activate': {
      const t = await chrome.tabs.update(m.tab, {active: true});
      await chrome.windows.update(t.windowId, {focused: true});
      return {value: tabRow(t)};
    }
    case 'open': {
      const t = await chrome.tabs.create({url: m.url, active: true,
                                          ...(m.windowId ? {windowId: m.windowId} : {})});
      return {value: tabRow(t)};
    }
    case 'navigate':
      return {value: tabRow(await chrome.tabs.update(m.tab, {url: m.url}))};
    case 'close':
      await chrome.tabs.remove(m.tab);
      return {value: true};
    case 'capture':
      return {value: await chrome.tabs.captureVisibleTab(m.windowId, {format: 'png'})};
    default:
      return {error: `no such command: ${m.cmd}`};
  }
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message.cmd === 'hello') chrome.action.setBadgeText({text: 'on'});
  handle(message).then(reply, e => reply({error: String(e.message || e)}));
  return true;                        // the reply comes later
});
