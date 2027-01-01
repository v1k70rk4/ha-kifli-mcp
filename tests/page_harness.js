// Runs the sign-in page's script against a minimal fake page and lets one poll of /status happen.
// test_page_script.py drives it:  node page_harness.js '<scenario as JSON>' < the script
const scenario = JSON.parse(process.argv[2]);
const script = require('fs').readFileSync(0, 'utf8');

const boxes = [true, false].map((on) => ({checked: on, defaultChecked: on}));  // as saved: on, off
// a tool Kifli no longer offers: shown as saved (on), cannot be changed and is not sent on save
const missing = {checked: true, defaultChecked: true, disabled: true};
boxes.push(missing);
const field = {value: '', form: {requestSubmit() {}}, addEventListener() {}, focus() {}};
const body = {dataset: {status: 'ok', key: 'shown'}};
const seen = {fetched: 0, reloaded: false};
let poll;
let answer = () => {};

globalThis.document = {
  body,
  hidden: false,
  activeElement: body,
  addEventListener() {},
  querySelector: (selector) => (selector === 'input[name=url]' ? field : null),
  querySelectorAll: (selector) => (selector === 'input[name=tool]' ? boxes : []),
};
globalThis.location = {href: 'http://ha.test/app/', replace() { seen.reloaded = true; }};
globalThis.matchMedia = () => ({matches: false});
globalThis.addEventListener = () => {};
globalThis.setInterval = (fn) => { poll = fn; };
globalThis.fetch = () => {
  seen.fetched += 1;
  return new Promise((resolve) => { answer = () => resolve({json: async () => ({key: scenario.key})}); });
};

const actions = {
  untick: () => { boxes[0].checked = false; },
  tick_back: () => { boxes[0].checked = true; },
  all_on: () => boxes.forEach((box) => { box.checked = true; }),  // "Mind be": no event is fired
  clear_missing: () => { missing.checked = false; },  // e.g. by a script: nothing a save would send
  type: () => { field.value = 'http://localhost:3334/oauth/callb'; },
  hide: () => { document.hidden = true; },
};

(async () => {
  new Function(script)();
  for (const name of scenario.before) actions[name]();
  const polled = poll();
  for (const name of scenario.during) actions[name]();  // while the answer of /status is on its way
  answer();
  await polled;
  console.log(JSON.stringify(seen));
})();
