// The socket to cuse. It lives here, not in the service worker: a service
// worker is stopped after 30 s with nothing to do, and a stopped one cannot
// notice that cuse has started. This page is never stopped, so it tries once a
// second, and cuse finds the browser within a second of asking.
//
// It only relays: every command goes to the service worker, which alone may
// touch tabs, and its answer comes back here to be sent on.
const PORT = 17891;
let socket = null;

function connect() {
  if (socket) return;
  const ws = new WebSocket(`ws://127.0.0.1:${PORT}/`);
  socket = ws;
  ws.onopen = () => chrome.runtime.sendMessage({cmd: 'hello'}).then(
    info => ws.send(JSON.stringify({hello: info})));
  ws.onmessage = event => {
    const request = JSON.parse(event.data);
    chrome.runtime.sendMessage(request)
      .then(reply => ws.send(JSON.stringify({id: request.id, ...reply})))
      .catch(e => ws.send(JSON.stringify({id: request.id, error: String(e.message || e)})));
  };
  ws.onclose = () => {
    socket = null;
    chrome.runtime.sendMessage({cmd: 'status', connected: false}).catch(() => {});
  };
  ws.onerror = () => {};              // onclose follows, and the next try with it
}

setInterval(connect, 1000);
connect();
