// The browser side of the web version. Plain JavaScript, no framework.
// Everything that comes from the server is inserted as text, never as HTML.

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

/** el('a', {href: '/x', onclick: f}, 'text', otherNode) */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== 'list') node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c != null && c !== false));
  return node;
}

let state = {};                 // what /api/state said last
let panel = 'chat';
let stream = null;              // the live event connection
let shown = null;               // the conversation on screen; null = not known yet
let waitingForReply = 0;        // questions asked in this window: only the window that asked reads the answer aloud

// ---------------------------------------------------------------- server
async function api(method, path, body) {
  let response;
  try {
    response = await fetch('/api' + path, {
      method,
      headers: body === undefined ? {} : {'Content-Type': 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("The assistant can't be reached right now.");
  }
  const json = response.headers.get('content-type')?.includes('json') ? await response.json() : null;
  if (response.status === 401 && path !== '/login') showSignIn();
  if (!response.ok) throw new Error(typeof json?.detail === 'string' ? json.detail : `That didn't work (error ${response.status}).`);
  return json;
}

let toastTimer;
function toast(text) {
  $('toast').textContent = text;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 6000);
}
/** Run something that talks to the server, and show its error message if it fails. */
const attempt = (fn) => async (...args) => {
  try { return await fn(...args); } catch (error) { toast(error.message); }
};

// --------------------------------------------------------------- sign in
function showSignIn() {
  stream?.close();
  stream = null;
  $('app').hidden = true;
  $('signin').hidden = false;
  $('token').focus();
}

$('signin-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('signin-error').textContent = '';
  try {
    await api('POST', '/login', {token: $('token').value});
    $('token').value = '';
    await start();
  } catch (error) {
    $('signin-error').textContent = error.message;
  }
});
$('sign-out').addEventListener('click', attempt(async () => { await api('POST', '/logout'); showSignIn(); }));

async function start() {
  let session;
  try {
    session = await api('GET', '/session');
  } catch {
    setTimeout(start, 3000);          // the server is restarting
    return;
  }
  document.title = session.name;
  if (!session.signed_in) return showSignIn();
  $('signin').hidden = true;
  $('app').hidden = false;
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) api('POST', '/timezone', {name: zone}).catch(() => {});       // "at 6 pm" means 6 pm here, not on the server
  connect();
}

function connect() {
  stream?.close();
  stream = new EventSource('/api/events');
  stream.onopen = attempt(async () => {                  // also after a break, to show what was missed
    await loadState();
    if (!state.thinking) waitingForReply = 0;
  });
  stream.onmessage = (message) => {
    const event = JSON.parse(message.data);
    on[event.type]?.(event);
  };
  stream.onerror = () => {
    setStatus({offline: true});
    if (stream?.readyState === EventSource.CLOSED) {     // refused: signed out, or the server is starting
      stream = null;
      setTimeout(start, 3000);
    }
  };
}

async function loadState() {
  state = await api('GET', '/state');
  document.title = state.name;
  document.documentElement.dataset.theme = state.settings.theme;
  $('name').textContent = state.name;
  $('brain').textContent = state.brain;
  $('version').textContent = `v${state.version}${state.pc_control ? ' · controls the PC' : ''}`;
  $('sign-out').hidden = !state.sign_out;
  $('title').textContent = state.conversation.title || 'New conversation';
  if (shown !== null && shown !== state.conversation.id) $('log').replaceChildren();
  shown = state.conversation.id;
  for (const m of state.messages) {
    addMessage(m.source === 'reminder' ? 'reminder' : m.role, m.content, {id: m.id, meta: m.created_at.slice(11, 16)});
  }
  if (!$('log').children.length) {
    addMessage('system', `Hi${state.user_name ? ' ' + state.user_name : ''}! I'm ${state.name}. Type below, or tap the microphone and speak.`);
  }
  showQuestion(state.question);
  setStatus({offline: false, thinking: state.thinking});
  if (panel !== 'chat') show(panel);
}

// ----------------------------------------------------------------- events
const clock = () => new Date().toTimeString().slice(0, 5);
// An answer that arrives after the user opened another chat is stored in its own chat (see History), not shown here.
const inShownChat = (e) => e.conversation_id == null || shown === null || e.conversation_id === shown;
const on = {
  user(e) {
    if (!inShownChat(e)) return;
    addMessage('user', e.text, {meta: `${clock()} · ${e.source === 'voice' ? '🎤 voice' : '⌨ typed'}`});
    if ($('title').textContent === 'New conversation') $('title').textContent = e.text.slice(0, 60);
  },
  assistant(e) {
    const here = inShownChat(e);
    if (here) addMessage('assistant', e.text, {id: e.id, meta: [clock(), e.model].filter(Boolean).join(' · '), image: e.image});
    if (waitingForReply > 0) {
      waitingForReply -= 1;
      if (here) speech.say(e.speak);
    }
    if (panel === 'history') show(panel);
  },
  thinking(e) { setStatus({thinking: e.active}); },
  confirm(e) { if (!e.active || inShownChat(e)) showQuestion(e.active ? e.text : null); },
  open_url(e) {
    if (/^https?:\/\//.test(e.url)) addMessage('assistant', '', {link: e});
  },
  reminder(e) {
    addMessage('reminder', e.text, {id: e.id, meta: clock()});
    if (!document.hidden) speech.say(`Reminder: ${e.reminder.text}`);
    if (window.Notification?.permission === 'granted') {
      try { new Notification(state.name, {body: e.text, icon: '/static/icon-180.png'}); } catch { /* not possible on Android */ }
    }
  },
  tool(e) { setStatus({doing: e.name.replaceAll('_', ' ')}); },
  status(e) { setStatus({doing: e.text}); },
  error(e) { toast(e.text); },
  data_changed(e) { if (panel === e.table) show(panel); },
  settings_changed: attempt(loadState),
  conversation_reset() {
    $('log').replaceChildren();
    shown = null;
    attempt(loadState)();
  },
};

const status = {offline: true, thinking: false, speaking: false, listening: false, doing: ''};
function setStatus(change) {
  Object.assign(status, change);
  if (change.thinking === false) status.doing = '';
  const name = ['offline', 'listening', 'speaking', 'thinking'].find((s) => status[s]) || 'ready';
  $('status').className = `pill ${name}`;
  $('status').textContent = {offline: 'Reconnecting…', listening: 'Listening…', speaking: 'Speaking', thinking: status.doing || 'Thinking…', ready: 'Ready'}[name];
  $('mic').classList.toggle('on', status.listening);
  $('app').classList.toggle('busy', name !== 'ready');
}

function showQuestion(text) {
  $('confirm').hidden = !text;
  $('question').textContent = text || '';
}

// --------------------------------------------------------------- messages
/** `code`, **bold**, *italic*, [text](https://…) and plain links */
function inline(text) {
  const pattern = /`([^`\n]+)`|\*\*(.+?)\*\*|(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s<>]+[^\s<>.,;:!?)\]'"])/g;
  const out = [];
  let end = 0;
  for (const m of text.matchAll(pattern)) {
    out.push(text.slice(end, m.index));
    end = m.index + m[0].length;
    if (m[1]) out.push(el('code', {}, m[1]));
    else if (m[2]) out.push(el('strong', {}, ...inline(m[2])));
    else if (m[3]) out.push(el('em', {}, ...inline(m[3])));
    else out.push(el('a', {href: m[5] || m[6], target: '_blank', rel: 'noopener noreferrer'}, m[4] || m[6]));
  }
  out.push(text.slice(end));
  return out;
}

/** The small part of Markdown that the AI models use. */
function rich(text) {
  const out = document.createDocumentFragment();
  text.split('```').forEach((part, i) => {
    if (i % 2) {
      out.append(el('pre', {}, el('code', {}, part.replace(/^[\w+#.-]*\n/, '').trimEnd())));
      return;
    }
    let list = null;
    for (const line of part.split('\n')) {
      const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.+)$/);
      const heading = line.match(/^\s{0,3}#{1,6}\s+(.+)$/);
      if (item) {
        const tag = item[1] ? 'OL' : 'UL';
        if (list?.tagName !== tag) {
          list = el(tag, item[1] ? {start: Number(item[1])} : {});
          out.append(list);
        }
        list.append(el('li', {}, ...inline(item[2])));
      } else if (line.trim()) {
        list = null;
        out.append(heading ? el('h4', {}, ...inline(heading[1])) : el('p', {}, ...inline(line)));
      }
    }
  });
  return out;
}

/** Messages have numbers, because the same one can come as an event and with the state. A question has none until then. */
function addMessage(role, text, {id, meta, image, link} = {}) {
  const log = $('log');
  const rows = [...log.children];
  if (id) {
    const known = rows.find((r) => r.message.id === id) ?? rows.find((r) => !r.message.id && r.message.role === role && r.message.text === text);
    if (known) {
      known.message.id = id;
      return;
    }
  }
  const bubble = el('div', {className: 'bubble'}, role === 'user' ? text : rich(text));
  if (image) bubble.append(el('a', {href: image, target: '_blank'}, el('img', {src: image, alt: 'Screenshot'})));
  if (link) bubble.append(el('a', {className: 'button primary', href: link.url, target: '_blank', rel: 'noopener noreferrer'}, `Open ${link.label} ↗`));
  const row = el('div', {className: `row ${role}`}, bubble, meta && el('small', {}, meta));
  row.message = {id, role, text};
  log.insertBefore(row, (id && rows.find((r) => r.message.id > id)) || null);
  log.scrollTop = log.scrollHeight;
}

// ---------------------------------------------------------------- composer
const send = attempt(async (text, source = 'text') => {
  text = text.trim();
  if (!text) return;
  speech.stop();
  show('chat');
  waitingForReply += 1;
  try {
    const {reply_expected: expected} = await api('POST', '/chat', {text, source});
    if (!expected) waitingForReply -= 1;                 // "stop" has no answer
  } catch (error) {
    waitingForReply -= 1;
    throw error;
  }
});

const sent = [];
let sentAt = 0;
const prompt = $('prompt');
const resize = () => { prompt.style.height = 'auto'; prompt.style.height = `${prompt.scrollHeight + 2}px`; };
prompt.addEventListener('input', resize);
prompt.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $('composer').requestSubmit();
  } else if ((event.key === 'ArrowUp' || event.key === 'ArrowDown') && sent.length && !prompt.value.includes('\n')) {
    event.preventDefault();
    sentAt = Math.max(0, Math.min(sent.length, sentAt + (event.key === 'ArrowUp' ? -1 : 1)));
    prompt.value = sent[sentAt] ?? '';
  }
});
$('composer').addEventListener('submit', (event) => {
  event.preventDefault();
  const text = prompt.value.trim();
  if (!text) return;
  if (sent.at(-1) !== text) sent.push(text);
  sentAt = sent.length;
  prompt.value = '';
  resize();
  send(text);
});
$('confirm').addEventListener('click', (event) => { if (event.target.dataset.say) send(event.target.dataset.say); });
$('new-chat').addEventListener('click', attempt(() => api('POST', '/conversations')));

const stopAll = attempt(async () => {
  speech.stop();
  ears.stop();
  await api('POST', '/stop');
});
$('stop').addEventListener('click', stopAll);
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !$('app').hidden) stopAll(); });

for (const [label, command] of [['What can you do?', 'what can you do'], ['☀ Weather', "what's the weather"], ['📰 News', 'tell me the news'],
  ['⏰ Reminders', 'show my reminders'], ['✅ To-dos', 'show my to-do list'], ['⚖ Compare models', 'compare models: explain recursion in one sentence']]) {
  $('chips').append(el('button', {type: 'button', onclick: () => send(command)}, label));
}

// ---------------------------------------------------------------- speaking
const synth = window.speechSynthesis;
const speech = {
  on: localStorage.getItem('speak') !== 'off',
  current: 0,

  say(text) {
    if (!synth || !this.on || !state.settings?.voice_enabled || !text || ears.active) { ears.again(); return; }
    this.stop();
    const id = ++this.current;
    // Short pieces: Chrome goes silent in the middle of long ones.
    const parts = text.match(/[^.!?।\n]+[.!?।\n]*\s*/g) ?? [text];
    const pieces = parts.reduce((all, part) => {
      if (all.length && all.at(-1).length + part.length < 200) all[all.length - 1] += part; else all.push(part);
      return all;
    }, []);
    let open = pieces.length;
    setStatus({speaking: true});
    for (const piece of pieces) {
      const u = new SpeechSynthesisUtterance(piece);
      const mine = state.settings.stt_language || 'en-IN';
      const hindi = /[\u0900-\u097F]/.test(piece);
      u.lang = hindi ? (/^(hi|mr)/.test(mine) ? mine : 'hi-IN') : (mine.startsWith('en') ? mine : 'en-IN');
      u.rate = Math.min(2, Math.max(0.5, (state.settings.tts_rate || 175) / 175));
      const voices = synth.getVoices();
      const voice = voices.find((v) => v.lang.replace('_', '-') === u.lang) ?? voices.find((v) => v.lang.startsWith(u.lang.slice(0, 2)));
      if (voice) u.voice = voice;
      u.onend = u.onerror = () => {
        open -= 1;
        if (!open && id === this.current) { setStatus({speaking: false}); ears.again(); }
      };
      synth.speak(u);
    }
  },
  stop() {
    this.current += 1;
    synth?.cancel();
    setStatus({speaking: false});
  },
  show() {
    $('speaker').textContent = this.on ? '🔊' : '🔇';
    $('speaker').setAttribute('aria-pressed', this.on);
    $('speaker').setAttribute('aria-label', 'Read answers aloud');
    $('speaker').hidden = !synth;
  },
};
$('speaker').addEventListener('click', () => {
  speech.on = !speech.on;
  localStorage.setItem('speak', speech.on ? 'on' : 'off');
  if (!speech.on) speech.stop();
  speech.show();
});
speech.show();
// Phones only allow speech after a tap has started some.
document.addEventListener('pointerdown', () => synth?.speak(new SpeechSynthesisUtterance('')), {once: true});

// --------------------------------------------------------------- listening
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const ears = {
  active: null,
  quiet: 0,                       // hands-free rounds in which nobody spoke

  listen() {
    if (!window.isSecureContext) return toast('The microphone only works over https:// or on localhost.');
    if (!Recognition) return toast("This browser can't recognise speech. Use Chrome, Edge or Safari, or type.");
    if (this.active) return this.stop();
    speech.stop();
    const r = this.active = new Recognition();
    let heard = '';
    r.lang = state.settings?.stt_language || 'en-IN';
    r.interimResults = true;
    r.onresult = (event) => {
      const text = [...event.results].map((result) => result[0].transcript).join('');
      prompt.value = text;
      if (event.results[event.results.length - 1].isFinal) heard = text;
    };
    r.onerror = (event) => {
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        $('handsfree').checked = false;
        toast('The microphone is blocked. Allow it in the address bar of the browser.');
      } else if (event.error === 'network') toast("The browser's speech service can't be reached.");
      else if (event.error === 'audio-capture') toast('No microphone found.');
    };
    r.onend = () => {
      if (this.active !== r) return;
      this.active = null;
      setStatus({listening: false});
      prompt.value = '';
      if (heard.trim()) { this.quiet = 0; send(heard, 'voice'); } else { this.quiet += 1; this.again(); }
    };
    setStatus({listening: true});
    r.start();
  },
  /** Hands-free: the answer is finished, so listen again. Three silent rounds switch it off. */
  again() {
    if (!$('handsfree').checked || this.active || status.thinking) return;
    if (this.quiet >= 3) { $('handsfree').checked = false; this.quiet = 0; return; }
    setTimeout(() => { if ($('handsfree').checked && !this.active && !status.speaking) this.listen(); }, 400);
  },
  stop() {
    const r = this.active;
    this.active = null;
    $('handsfree').checked = false;
    setStatus({listening: false});
    r?.abort();
  },
};
$('mic').addEventListener('click', () => { ears.quiet = 0; ears.listen(); });
$('handsfree').addEventListener('change', () => { ears.quiet = 0; if ($('handsfree').checked) { if (!ears.active) ears.listen(); } else ears.stop(); });
$('handsfree-row').hidden = !Recognition;

// ------------------------------------------------------------------ panels
const PANELS = {
  chat: ['💬', 'Chat'], reminders: ['⏰', 'Reminders'], todos: ['✅', 'To-dos'], notes: ['📝', 'Notes'],
  memories: ['🧠', 'Memory'], contacts: ['👤', 'Contacts'], history: ['🕘', 'History'], settings: ['⚙', 'Settings'],
};
for (const [name, [icon, label]] of Object.entries(PANELS)) {
  $('nav').append(el('button', {id: `nav-${name}`, onclick: () => show(name)}, `${icon}  ${label}`));
}

function show(name) {
  const changed = name !== panel;
  panel = name;
  for (const key of Object.keys(PANELS)) $(`nav-${key}`).toggleAttribute('aria-current', false);
  $(`nav-${name}`).setAttribute('aria-current', 'page');
  $(`nav-${name}`).scrollIntoView({block: 'nearest', inline: 'nearest'});       // the tabs scroll on a phone
  $('chat').hidden = name !== 'chat';
  $('panel').hidden = name === 'chat';
  if (name === 'chat') {
    $('log').scrollTop = $('log').scrollHeight;
    if (changed && matchMedia('(min-width: 761px)').matches) prompt.focus();
    return;
  }
  if (changed) $('panel').replaceChildren();
  ({history: showHistory, settings: showSettings}[name] ?? (() => showList(name)))();
}

const heading = (name) => el('header', {}, el('h2', {}, PANELS[name][1]));
const LISTS = {
  reminders: {placeholder: 'e.g. “pay the electricity bill tomorrow at 10 am” or “drink water every 2 hours”', button: 'Add reminder', empty: 'No upcoming reminders.',
    detail: (r) => (r.status === 'failed' ? 'Delivery failed · ' : '') + r.when + (r.repeats ? `, ${r.repeats}` : '')},
  todos: {placeholder: 'New task…', button: 'Add', empty: 'Nothing to do.', title: (t) => t.task, detail: (t) => t.due && `due ${t.due}`},
  notes: {placeholder: 'Quick note…', button: 'Save', empty: 'No notes yet.', title: (n) => n.content, detail: (n) => n.created_at.slice(0, 16)},
  memories: {placeholder: 'e.g. I prefer short answers', button: 'Remember', empty: 'Nothing saved about you yet.', title: (m) => m.fact},
  contacts: {empty: 'No contacts yet.', title: (c) => c.name, detail: (c) => [c.email, c.phone].filter(Boolean).join(' · ')},
};

const showList = attempt(async (name) => {
  const spec = LISTS[name];
  const items = await api('GET', `/data/${name}`);
  if (panel !== name) return;
  let form = $('panel').querySelector('form');           // keep what is being typed
  if (!form) {
    form = name === 'contacts'
      ? el('form', {className: 'entry'}, el('input', {name: 'name', placeholder: 'Name', 'aria-label': 'Name', required: true}),
        el('input', {name: 'email', type: 'email', placeholder: 'E-mail', 'aria-label': 'E-mail'}), el('input', {name: 'phone', type: 'tel', placeholder: 'Phone', 'aria-label': 'Phone'}), el('button', {className: 'primary'}, 'Save'))
      : el('form', {className: 'entry'}, el('input', {name: 'text', placeholder: spec.placeholder, 'aria-label': spec.button, required: true}),
        el('button', {className: 'primary'}, spec.button));
    form.addEventListener('submit', attempt(async (event) => {
      event.preventDefault();
      const body = Object.fromEntries(new FormData(form));
      if (name === 'reminders') await send(/^(remind|set)\b/i.test(body.text) ? body.text : `remind me to ${body.text}`);
      else { await api('POST', `/data/${name}`, body); await showList(name); }
      form.reset();
    }));
    $('panel').replaceChildren(heading(name), form, el('div', {className: 'scroll'}));
  }
  const remove = (item) => attempt(async () => {
    if (name === 'contacts' && !confirm(`Delete ${item.name}?`)) return;
    await api('DELETE', `/data/${name}/${item.id}`);
    await showList(name);
  });
  $('panel').querySelector('.scroll').replaceChildren(...items.map((item) => {
    const title = spec.title ? spec.title(item) : item.text;
    return el('div', {className: `item${item.done ? ' done' : ''}`},
      name === 'todos' && el('input', {type: 'checkbox', checked: Boolean(item.done), 'aria-label': `Done: ${title}`,
        onchange: attempt(async (event) => { await api('PATCH', `/data/todos/${item.id}`, {done: event.target.checked}); await showList(name); })}),
      el('div', {}, title, spec.detail?.(item) && el('small', {}, spec.detail(item))),
      el('button', {className: 'danger', onclick: remove(item), 'aria-label': `Delete ${title}`}, '✕'));
  }));
  if (!items.length) $('panel').querySelector('.scroll').append(el('p', {className: 'muted'}, spec.empty));
});

const showHistory = attempt(async () => {
  const all = await api('GET', '/conversations');
  if (panel !== 'history') return;
  const list = el('div', {className: 'scroll'});
  const search = el('form', {className: 'entry'}, el('input', {name: 'q', type: 'search', placeholder: 'Search all conversations…', 'aria-label': 'Search'}), el('button', {}, 'Search'));
  const overview = () => list.replaceChildren(...all.map((c) => el('button', {className: 'item', onclick: () => read(c)},
    el('div', {}, c.title, el('small', {}, `${c.updated_at.slice(0, 16)} · ${c.messages} messages`)))));
  const lines = (messages) => messages.map((m) => el('div', {className: 'item'},
    el('div', {className: 'bubble'}, el('small', {}, `${m.role === 'user' ? 'You' : state.name} · ${m.created_at.slice(0, 16)}${m.title ? ` · ${m.title}` : ''}`), rich(m.content))));
  const read = attempt(async (c) => {
    const messages = await api('GET', `/conversations/${c.id}`);
    list.replaceChildren(el('div', {className: 'entry'}, el('button', {onclick: overview}, '← Back'),
      el('button', {className: 'primary', onclick: attempt(async () => { await api('POST', `/conversations/${c.id}/open`); show('chat'); })}, 'Continue this conversation'),
      el('button', {className: 'danger', onclick: attempt(async () => {
        if (!confirm('Delete this conversation permanently?')) return;
        await api('DELETE', `/conversations/${c.id}`);
        await showHistory();
      })}, 'Delete')), ...lines(messages));
  });
  search.addEventListener('submit', attempt(async (event) => {
    event.preventDefault();
    const q = new FormData(search).get('q').trim();
    if (!q) return overview();
    const found = await api('GET', `/search?q=${encodeURIComponent(q)}`);
    list.replaceChildren(...(found.length ? lines(found) : [el('p', {className: 'muted'}, `No results for “${q}”.`)]));
  }));
  overview();
  $('panel').replaceChildren(heading('history'), search, list);
});

const LABELS = {
  assistant_name: "Assistant's name", user_name: 'Your name', default_city: 'Your city', weather_units: 'Weather units', news_country: 'News country', whatsapp_country_code: 'WhatsApp country code', theme: 'Theme',
  confirm_sensitive: 'Ask before e-mails and deleting', voice_enabled: 'Speak answers', tts_rate: 'Words per minute', max_spoken_chars: 'Read at most (characters)',
  stt_language: 'Language you speak', routing_mode: 'Who decides', fallback_order: 'If one model fails, try', history_turns: 'Messages of context',
};
const showSettings = attempt(async () => {
  if ($('panel').querySelector('form')) return;            // don't overwrite what is being edited
  const [settings, ai] = await Promise.all([api('GET', '/settings'), api('GET', '/providers')]);
  if (panel !== 'settings') return;

  const provider = el('select', {id: 'provider'}, el('option', {value: 'auto'}, 'Automatic (best available)'),
    ...ai.providers.map((p) => el('option', {value: p.name, disabled: !p.available}, `${p.label}${p.available ? '' : ' (not set up)'}`)));
  provider.value = ai.chosen;
  const model = el('input', {id: 'model', list: 'models'});
  const models = el('datalist', {id: 'models'});
  const showModel = () => {
    const p = ai.providers.find((x) => x.name === provider.value);
    model.value = p?.model ?? '';
    model.disabled = !p;
    models.replaceChildren();
    if (p) api('GET', `/providers/${p.name}/models`).then((names) => models.append(...names.map((n) => el('option', {value: n})))).catch(() => {});
  };
  provider.addEventListener('change', showModel);
  showModel();
  const field = (id, label, input, help) => el('div', {className: 'field'}, el('label', {htmlFor: id}, label), input, help && el('small', {}, help));
  const aiForm = el('form', {}, el('fieldset', {}, el('legend', {}, 'AI MODEL'), field('provider', 'Provider', provider), field('model', 'Model', model), models,
    el('div', {className: 'entry'}, el('button', {className: 'primary'}, 'Use this model'))));
  aiForm.addEventListener('submit', attempt(async (event) => {
    event.preventDefault();
    const answer = await api('POST', '/providers', {name: provider.value, model: model.value});
    toast(`Now using ${answer.brain}.`);
  }));

  const controls = {};
  const rows = settings.map((s) => {
    const id = `set-${s.key}`;
    const input = controls[s.key] = s.type === 'choice' ? el('select', {id}, ...s.choices.map((c) => el('option', {value: c}, c)))
      : el('input', {id, type: {switch: 'checkbox', number: 'number'}[s.type] ?? 'text', min: s.min, max: s.max});
    if (s.type === 'switch') input.checked = s.value; else input.value = s.value;
    return field(id, LABELS[s.key] ?? s.key, input, s.help.replace(' (true/false)', ''));
  });
  const form = el('form', {}, el('fieldset', {}, el('legend', {}, 'PREFERENCES'), ...rows, el('div', {className: 'entry'}, el('button', {className: 'primary'}, 'Save settings'))));
  form.addEventListener('submit', attempt(async (event) => {
    event.preventDefault();
    const value = (s) => (s.type === 'switch' ? controls[s.key].checked : controls[s.key].value);
    const changes = Object.fromEntries(settings.filter((s) => String(value(s)) !== String(s.value)).map((s) => [s.key, value(s)]));
    const {saved, problems} = await api('PATCH', '/settings', changes);
    for (const s of settings) if (saved.includes(s.key)) s.value = value(s);
    const wrong = Object.entries(problems).map(([key, why]) => `${LABELS[key] ?? key}: ${why}`);
    toast(wrong.join('; ') || 'Saved.');
  }));

  const notify = el('button', {type: 'button', onclick: async () => { toast(await Notification.requestPermission() === 'granted' ? 'Reminders will also appear as notifications.' : 'Notifications are blocked in this browser.'); }}, 'Show reminders as notifications');
  $('panel').replaceChildren(heading('settings'), el('div', {className: 'scroll'}, aiForm, form, window.Notification?.permission === 'default' ? el('div', {}, notify) : null));
});

show('chat');
start();
