// 2D-Ansicht: LED-Streifen dem Bildrand zuordnen.
// Randposition: 0–50 im Uhrzeigersinn ab unten links (links 9, oben 16, rechts 9, unten 16), wie in core.py.
const PERIMETER = 50, UNIT = 50, W = 16 * UNIT, H = 9 * UNIT, MARGIN = 135;
const CORNERS = [0, 9, 25, 34];
const LED_OUT = 28, START_OUT = 66, END_OUT = 108;
const COLORS = ["#e4572e", "#2e86de", "#17a673", "#b455d9", "#d99a00", "#00a5b5"];

export const mod = (v) => ((v % PERIMETER) + PERIMETER) % PERIMETER;

/** Randposition -> Punkt, um out nach außen versetzt. */
export function point(pos, out = 0) {
  const p = mod(pos);
  if (p < 9) return [-out, H - p * UNIT];
  if (p < 25) return [(p - 9) * UNIT, -out];
  if (p < 34) return [W + out, (p - 25) * UNIT];
  return [W - (p - 34) * UNIT, H + out];
}

/** Punkt -> nächste Randposition. */
export function nearest(x, y) {
  const cx = Math.min(W, Math.max(0, x)), cy = Math.min(H, Math.max(0, y));
  const sides = [
    [Math.hypot(x, y - cy), (H - cy) / UNIT],
    [Math.hypot(x - cx, y), 9 + cx / UNIT],
    [Math.hypot(x - W, y - cy), 25 + cy / UNIT],
    [Math.hypot(x - cx, y - H), 34 + (W - cx) / UNIT],
  ];
  return mod(sides.reduce((a, b) => (b[0] < a[0] ? b : a))[1]);
}

/** Position jeder LED, null = dunkel. */
export function expand(sections) {
  return sections.flatMap(({ leds, start, end }) => Array.from({ length: leds }, (_, i) =>
    start === null ? null : mod(start + ((i + 0.5) / leds) * (end - start))));
}

/** Farbe an einer Randposition, zwischen den Nachbarzonen gemischt. */
export function sample(zones, pos) {
  let i = zones.findIndex(([p]) => p >= pos), p, c, q, d;
  if (i < 0) {
    [p, c] = zones[0]; [q, d] = zones[zones.length - 1]; p += PERIMETER;
  } else {
    [p, c] = zones[i]; [q, d] = zones[(i || zones.length) - 1];
    if (i === 0) q -= PERIMETER;
  }
  const t = (pos - q) / (p - q);
  return d.map((v, k) => v + (c[k] - v) * t);
}

/** Verschiebt start oder end zur neuen Randposition, ohne über die Naht bei 0 zu springen. */
export function move(section, key, target) {
  const s = { ...section }, cur = s[key];
  s[key] = cur + mod(target - cur + PERIMETER / 2) - PERIMETER / 2;
  const other = key === "end" ? s.start : s.end;
  s[key] = Math.min(other + PERIMETER, Math.max(other - PERIMETER, s[key]));
  return normalize(s);
}

/** start liegt danach in 0–50, der Verlauf bleibt gleich. */
export function normalize(s) {
  if (s.start === null) return s;
  const round = (v) => Math.round(v * 1e6) / 1e6, start = round(mod(s.start));
  let end = round(s.end + start - s.start);
  end = Math.min(start + PERIMETER, Math.max(start - PERIMETER, end));
  return { ...s, start: start === PERIMETER ? 0 : start, end: start === PERIMETER ? end - PERIMETER : end };
}

export const reverse = (sections) => sections.slice().reverse()
  .map((s) => normalize({ ...s, start: s.end, end: s.start }));

/** LEDs nach Seitenlänge verteilen; die Summe stimmt immer. */
export function distribute(ranges, total) {
  const length = ranges.reduce((sum, [a, b]) => sum + Math.abs(b - a), 0);
  let done = 0, before = 0;
  return ranges.map(([start, end]) => {
    done += Math.abs(end - start);
    const upTo = Math.round((total * done) / length), leds = upTo - before;
    before = upTo;
    return normalize({ leds, start, end });
  }).filter((s) => s.leds > 0);
}

export const PRESETS = {
  lor: [[0, 9], [9, 25], [25, 34]],
  lur: [[9, 0], [50, 34], [34, 25]],
  all: [[0, 9], [9, 25], [25, 34], [34, 50]],
  line: [[0, 34]],
};

const TEXT = {
  de: {
    intro: "Ziehe die Griffe am Bildrand, bis jeder Abschnitt dort liegt, wo du ihn haben möchtest. Ansicht von vorn. Gefüllter Griff = Anfang, hohler Griff = Ende. Tippe eine LED an, dann leuchtet sie am Streifen 3 Sekunden weiß.",
    presets: "Vorlage", lor: "Links, oben, rechts", lur: "Links, unten, rechts", all: "Rundum", line: "Gerader Streifen",
    reverse: "Streifenrichtung umkehren", sections: "Abschnitte ab der ersten LED", add: "Abschnitt hinzufügen",
    leds: "LEDs", dark: "dunkel", flip: "Richtung umkehren", remove: "Entfernen", section: "Abschnitt", start: "Anfang", end: "Ende",
    apply: "Übernehmen", discard: "Verwerfen", saved: "Gespeichert.", changed: "Noch nicht übernommen.",
    count: (n, c) => `${n} von ${c} LEDs zugeordnet`, countOnly: (n) => `${n} LEDs zugeordnet`,
    fewer: (n) => `${n} LEDs sind nicht zugeordnet und bleiben dunkel.`, more: (n) => `${n} LEDs zu viel. WLED hat weniger.`,
    offline: "WLED ist nicht erreichbar, die LED-Anzahl kann gerade nicht geprüft werden.",
    off: "Die Synchronisation ist aus. Farben erscheinen hier, wenn sie läuft.", waiting: "Der TV liefert gerade keine Farben.",
    sync: "Synchronisation", syncLive: (fps) => `Läuft, TV verbunden${fps ? ` · ${fps} Bilder pro Sekunde` : ""}`,
    syncWait: "Läuft, wartet auf Farben vom TV", syncOff: "Aus", noSwitch: "Der Schalter ist deaktiviert oder fehlt.",
    settings: "Einstellungen", save: "Speichern", settingsHint: "Speichern startet die Synchronisation kurz neu. Der TV braucht gut 50 ms je Abfrage: eine Verbindung schafft etwa 18 pro Sekunde, zwei rund 30.",
    labels: { brightness: "Helligkeit (%)", saturation: "Sättigung (%)", gamma: "Gamma", smoothing_ms: "Glättung (ms)", tv_fps: "TV-Abfragen pro Sekunde", tv_requests: "Gleichzeitige TV-Abfragen", led_fps: "LED-Bilder pro Sekunde" },
    range: (a, b) => `${a} bis ${b}`,
    none: "Keine eingerichtete Integration gefunden.", unsaved: "Die Änderungen sind noch nicht übernommen. Trotzdem das Gerät wechseln?", lost: "Keine Verbindung zur Integration, versuche es weiter …", loading: "Lädt …", error: "Fehler", retry: "Neu laden", device: "Gerät", first: "Erste LED", view: "TV mit LED-Streifen",
    codes: { not_found: "Eintrag nicht gefunden", not_loaded: "Die Integration ist nicht geladen" },
  },
  en: {
    intro: "Drag the handles along the screen edge until each section sits where you want it. Front view. Filled handle = start, hollow handle = end. Tap an LED to light it up white on the strip for 3 seconds.",
    presets: "Template", lor: "Left, top, right", lur: "Left, bottom, right", all: "All around", line: "Straight strip",
    reverse: "Reverse strip direction", sections: "Sections from the first LED", add: "Add section",
    leds: "LEDs", dark: "dark", flip: "Reverse direction", remove: "Remove", section: "Section", start: "Start", end: "End",
    apply: "Apply", discard: "Discard", saved: "Saved.", changed: "Not applied yet.",
    count: (n, c) => `${n} of ${c} LEDs assigned`, countOnly: (n) => `${n} LEDs assigned`,
    fewer: (n) => `${n} LEDs are not assigned and stay dark.`, more: (n) => `${n} LEDs too many. WLED has fewer.`,
    offline: "WLED cannot be reached, so the LED count cannot be checked right now.",
    off: "Sync is off. Colours appear here while it is running.", waiting: "The TV is not sending colours right now.",
    sync: "Sync", syncLive: (fps) => `Running, TV connected${fps ? ` · ${fps} frames per second` : ""}`,
    syncWait: "Running, waiting for colours from the TV", syncOff: "Off", noSwitch: "The switch is disabled or missing.",
    settings: "Settings", save: "Save", settingsHint: "Saving briefly restarts the sync. The TV needs a little over 50 ms per request: one connection manages about 18 per second, two around 30.",
    labels: { brightness: "Brightness (%)", saturation: "Saturation (%)", gamma: "Gamma", smoothing_ms: "Smoothing (ms)", tv_fps: "TV requests per second", tv_requests: "Concurrent TV requests", led_fps: "LED frames per second" },
    range: (a, b) => `${a} to ${b}`,
    none: "No configured integration found.", unsaved: "The changes are not applied yet. Switch device anyway?", lost: "No connection to the integration, retrying …", loading: "Loading …", error: "Error", retry: "Reload", device: "Device", first: "First LED", view: "TV with LED strip",
    codes: { not_found: "Entry not found", not_loaded: "The integration is not loaded" },
  },
};

const CSS = `
:host { display: block; min-height: 100vh; background: var(--primary-background-color, #fafafa); color: var(--primary-text-color, #212121); font-family: var(--ha-font-family-body, Roboto, sans-serif); }
header { display: flex; align-items: center; gap: 8px; min-height: 56px; padding: 0 16px; background: var(--app-header-background-color, #03a9f4); color: var(--app-header-text-color, #fff); font-size: 20px; }
main { max-width: 1000px; margin: 0 auto; padding: 16px; box-sizing: border-box; }
.card { background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, #ddd); border-radius: 12px; padding: 16px; margin-bottom: 16px; }
p { margin: 0 0 12px; line-height: 1.5; }
h2 { font-size: 16px; font-weight: 500; margin: 0 0 12px; }
svg { display: block; width: 100%; touch-action: none; user-select: none; -webkit-user-select: none; }
.tv { fill: #111; stroke: #555; stroke-width: 4; }
.led { stroke: var(--secondary-text-color, #777); stroke-width: 1.5; cursor: pointer; }
.handle { cursor: grab; outline: none; }
.handle:focus-visible circle { stroke: var(--primary-text-color, #000); stroke-width: 7; }
.handle text { fill: #fff; font-size: 22px; font-weight: 700; text-anchor: middle; dominant-baseline: central; pointer-events: none; }
.handle.end text { fill: var(--primary-text-color, #212121); }
.first { fill: none; stroke: var(--primary-text-color, #212121); stroke-width: 4; pointer-events: none; }
.row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.section { padding: 8px 0; border-top: 1px solid var(--divider-color, #ddd); }
.badge { width: 28px; height: 28px; border-radius: 50%; color: #fff; display: grid; place-items: center; font-weight: 700; flex: none; }
button, select, input[type=number] { font: inherit; color: inherit; min-height: 40px; border: 1px solid var(--divider-color, #bbb); border-radius: 8px; background: transparent; padding: 0 12px; box-sizing: border-box; }
button { cursor: pointer; } button:disabled { opacity: .45; cursor: default; }
button.primary { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); border-color: transparent; }
input[type=number] { width: 84px; } label { display: inline-flex; align-items: center; gap: 6px; min-height: 40px; }
.spacer { flex: 1; } .muted { color: var(--secondary-text-color, #666); } .error { color: var(--error-color, #c62828); }
.status { min-height: 1.5em; margin: 8px 0 0; } .actions { margin-top: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 4px 24px; }
.grid label { justify-content: space-between; } .grid input.bad { border-color: var(--error-color, #c62828); }
.switch { font-size: 16px; font-weight: 500; gap: 12px; } .switch input { width: 22px; height: 22px; accent-color: var(--primary-color, #03a9f4); }
[hidden] { display: none !important; }`;

const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs, parent) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  parent?.append(el);
  return el;
}
function html(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}
const total = (sections) => sections.reduce((sum, s) => sum + s.leds, 0);
const color = (i) => COLORS[i % COLORS.length];

class AmbilightWledPanel extends (globalThis.HTMLElement ?? Object) {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._sections = []; this._saved = "[]"; this._zones = []; this._grips = []; this._leds = []; this._message = ""; this._load = 0;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (this._menu) this._menu.hass = hass;
    if (first && this.isConnected) this._init();
  }
  set narrow(v) { this._narrow = v; if (this._menu) this._menu.narrow = v; }

  connectedCallback() {
    if (this._hass && !this._t) this._init();
    else if (this._svg) this._subscribe();
    document.addEventListener("visibilitychange", this._visible);
  }
  disconnectedCallback() {
    this._unsubscribe();
    document.removeEventListener("visibilitychange", this._visible);
  }
  // Unsichtbarer Tab: nichts schicken lassen.
  _visible = () => (document.hidden ? this._unsubscribe() : this._svg && this._subscribe());

  _call(type, data = {}) { return this._hass.callWS({ type: `ambilight_wled/${type}`, ...data }); }

  /** Fehlertext in der Sprache der Oberfläche. Nur Fehler der Integration selbst (own) haben deutsche
   *  Texte; Home Assistant nutzt dieselben Codes auch für andere Fälle, etwa einen fehlenden Dienst. */
  _error(err, own = true) {
    return `${this._t.error}: ${(own && this._t.codes[err && err.code]) || (err && err.message) || err}`;
  }

  async _init() {
    this._t = TEXT[(this._hass.language || "en").startsWith("de") ? "de" : "en"];
    const t = this._t;
    this._menu = document.createElement("ha-menu-button");
    this._menu.hass = this._hass; this._menu.narrow = this._narrow;
    this._main = html("main", {}, html("p", { textContent: t.loading }));
    this.shadowRoot.replaceChildren(
      html("style", { textContent: CSS }), html("header", {}, this._menu, "Ambilight WLED"), this._main);
    try {
      this._entries = await this._call("entries");
    } catch (err) { return this._fail(err, () => this._init()); }
    if (!this._entries.length) return this._main.replaceChildren(html("p", { textContent: t.none }));
    this._entry = this._entries[0].entry_id;
    this._build();
    await this._loadLayout();
    if (this.isConnected) this._subscribe();  // Seite inzwischen verlassen: nichts anmelden
  }

  _fail(err, retry) {
    this._main.replaceChildren(
      html("p", { className: "error", textContent: this._error(err) }),
      html("button", { textContent: this._t.retry, onclick: retry }));
  }

  _build() {
    const t = this._t, btn = (text, onclick, className = "") => html("button", { type: "button", textContent: text, onclick, className });
    const device = html("select", { onchange: () => {
      if ((this._dirty() || this._settingsDirty()) && !confirm(this._t.unsaved)) { device.value = this._entry; return; }
      this._entry = device.value; this._zones = []; this._syncUnknown(); this._loadLayout(); this._subscribe();
    } },
      ...this._entries.map((e) => html("option", { value: e.entry_id, textContent: e.title })));
    this._svg = svg("svg", { viewBox: `${-MARGIN} ${-MARGIN} ${W + 2 * MARGIN} ${H + 2 * MARGIN}`, role: "group", "aria-label": t.view });
    svg("rect", { class: "tv", x: 0, y: 0, width: W, height: H, rx: 6 }, this._svg);
    this._zoneLayer = svg("g", {}, this._svg);
    this._lines = svg("g", {}, this._svg);
    this._ledLayer = svg("g", {}, this._svg);
    this._handles = svg("g", {}, this._svg);
    this._svg.onpointerdown = (ev) => this._down(ev);
    this._svg.onpointermove = (ev) => this._drag && this._dragTo(ev);
    this._svg.onpointerup = this._svg.onpointercancel = () => { this._drag = null; };
    this._live = html("p", { className: "muted status" });
    this._count = html("p", { className: "status" });
    this._status = html("p", { className: "muted status", role: "status" });
    this._list = html("div");
    this._apply = btn(t.apply, () => this._save(), "primary");
    this._discard = btn(t.discard, () => { this._sections = JSON.parse(this._saved); this._changed(true); });
    this._toggle = html("input", { type: "checkbox", role: "switch", disabled: true, onchange: () => this._switchTo(this._toggle.checked) });
    this._syncState = html("span", { className: "muted" });
    this._fields = html("div", { className: "grid" });
    this._saveSettings = btn(t.save, () => this._storeSettings(), "primary");
    this._resetSettings = btn(t.discard, () => this._renderSettings());
    this._settingsStatus = html("p", { className: "muted status", role: "status" });
    this._main.replaceChildren(
      html("label", { hidden: this._entries.length < 2 }, t.device, device),
      html("div", { className: "card row" }, html("label", { className: "switch" }, this._toggle, t.sync), this._syncState),
      html("div", { className: "card" }, html("p", { textContent: t.intro }), this._svg, this._live),
      html("div", { className: "card" }, html("h2", { textContent: t.presets }),
        html("div", { className: "row" }, ...Object.entries(PRESETS).map(([key, ranges]) => btn(t[key], () => {
          this._sections = distribute(ranges, this._wled ?? total(this._sections)); this._changed(true);
        })), btn(t.reverse, () => { this._sections = reverse(this._sections); this._changed(true); }))),
      html("div", { className: "card" }, html("h2", { textContent: t.sections }), this._list,
        html("div", { className: "row section" }, btn(t.add, () => this._add())), this._count,
        html("div", { className: "row actions" }, this._apply, this._discard), this._status),
      html("div", { className: "card" }, html("h2", { textContent: t.settings }), html("p", { className: "muted", textContent: t.settingsHint }),
        this._fields, html("div", { className: "row actions" }, this._saveSettings, this._resetSettings), this._settingsStatus));
  }

  /** Schalter der Integration bedienen, damit sein Zustand auch nach einem Neustart stimmt. */
  async _switchTo(on) {
    const entry = this._entry;
    this._toggle.disabled = true; this._switching = true; this._switchError = "";
    try {
      await this._hass.callService("switch", on ? "turn_on" : "turn_off", { entity_id: this._switch });
      if (entry === this._entry) this._running = on;
    } catch (err) { if (entry === this._entry) this._switchError = this._error(err, false); }
    this._switching = false; this._showSync();
  }

  _showSync(state) {
    if (state) Object.assign(this, { _running: state.running, _online: state.tv_online, _fps: state.fps });
    if (this._switching) return;
    const t = this._t;
    const known = this._running !== undefined;  // unbekannt: Gerät gewechselt oder Integration lädt neu
    this._toggle.disabled = !this._switch || !known;
    this._toggle.checked = !!this._running;
    this._syncState.textContent = this._switchError || (!this._switch ? t.noSwitch : !known ? this._syncNote || t.loading
      : !this._running ? t.syncOff : this._online ? t.syncLive(this._fps) : t.syncWait);
  }

  _syncUnknown(note = "") {
    Object.assign(this, { _running: undefined, _online: undefined, _fps: undefined, _syncNote: note });
    this._showSync();
  }

  _renderSettings() {
    const t = this._t;
    this._inputs = Object.entries(this._ranges || {}).map(([key, [low, high, float]]) => {
      const input = html("input", { type: "number", min: low, max: high, step: float ? 0.1 : 1, value: this._settings[key],
        ariaLabel: t.labels[key], title: t.range(low, high), oninput: () => this._settingsChanged() });
      input.dataset.key = key;
      return input;
    });
    this._fields.replaceChildren(...this._inputs.map((input) => html("label", {}, t.labels[input.dataset.key], input)));
    this._settingsMessage = "";
    this._settingsChanged();
  }

  /** Eingaben prüfen; null, wenn etwas nicht passt. */
  _readSettings() {
    let ok = true;
    const values = Object.fromEntries((this._inputs || []).map((input) => {
      const [low, high, float] = this._ranges[input.dataset.key], v = Number(input.value);
      const good = input.value !== "" && v >= low && v <= high && (float || Number.isInteger(v));
      input.classList.toggle("bad", !good); ok &&= good;
      return [input.dataset.key, v];
    }));
    return ok ? values : null;
  }
  _settingsDirty() {
    return (this._inputs || []).some((input) => Number(input.value) !== this._settings[input.dataset.key] || input.value === "");
  }

  _settingsChanged() {
    const dirty = this._settingsDirty(), values = this._readSettings();
    if (dirty) this._settingsMessage = "";
    this._saveSettings.disabled = this._storing || !dirty || !values;
    this._resetSettings.disabled = this._storing || !dirty;
    this._settingsStatus.textContent = this._settingsMessage || (dirty ? this._t.changed : "");
  }

  async _storeSettings() {
    const settings = this._readSettings(), entry = this._entry;
    if (!settings) return;
    this._storing = true; this._settingsChanged();
    try {
      await this._call("settings", { entry_id: entry, settings });
      if (entry === this._entry) { this._settings = settings; this._settingsMessage = this._t.saved; }
    } catch (err) { this._settingsMessage = this._error(err); }
    this._storing = false; this._settingsChanged();
  }

  async _loadLayout() {
    const load = ++this._load;
    try {
      const layout = await this._call("layout", { entry_id: this._entry });
      if (load !== this._load) return;
      this._wled = layout.count;
      this._switch = layout.switch; this._switchError = ""; this._settings = layout.settings; this._ranges = layout.ranges;
      this._renderSettings(); this._showSync();
      this._sections = layout.sections.map(normalize);
      this._saved = JSON.stringify(this._sections);
      this._message = "";
      this._changed(true);
    } catch (err) {
      if (load === this._load) this._fail(err, () => { this._t = null; this._init(); });
    }
  }

  async _save() {
    const sections = this._sections, entry = this._entry;
    this._saving = true; this._update();
    try {
      await this._call("save", { entry_id: entry, sections });
      if (entry === this._entry) { this._saved = JSON.stringify(sections); this._message = this._t.saved; }
    } catch (err) { this._message = this._error(err); }
    this._saving = false; this._update();
  }

  _add() {
    const last = this._sections.filter((s) => s.start !== null).pop(), start = last ? last.end : 0;
    const leds = Math.max(1, (this._wled ?? 0) - total(this._sections));
    const step = last && last.end < last.start ? -4 : 4;
    this._sections = [...this._sections, normalize({ leds, start, end: start + step })];
    this._changed(true);
  }

  _set(i, patch, list = false) {
    this._sections = this._sections.map((s, k) => (k === i ? { ...s, ...patch } : s));
    this._changed(list);
  }

  /** Zeichnet alles neu; die Liste nur bei Bedarf, damit Eingabefelder den Fokus behalten. */
  _changed(list) {
    if (list) this._renderList();
    this._renderStrip();
    if (this._dirty()) this._message = "";
    this._update();
  }
  _dirty() { return JSON.stringify(this._sections) !== this._saved; }

  _update() {
    const t = this._t, n = total(this._sections), c = this._wled;
    const diff = c == null ? 0 : c - n;
    this._count.textContent = c == null ? `${t.countOnly(n)}. ${t.offline}`
      : `${t.count(n, c)}. ${diff > 0 ? t.fewer(diff) : diff < 0 ? t.more(-diff) : ""}`;
    this._count.classList.toggle("error", diff < 0);
    const dirty = this._dirty();
    this._apply.disabled = this._saving || !dirty || !this._sections.length || diff < 0;
    this._discard.disabled = this._saving || !dirty;
    this._status.textContent = this._message || (dirty ? t.changed : "");
  }

  _renderList() {
    const t = this._t;
    this._list.replaceChildren(...this._sections.map((s, i) => {
      const badge = html("span", { className: "badge", textContent: i + 1 });
      badge.style.background = color(i);
      const name = `${t.section} ${i + 1}`;
      const count = html("input", { type: "number", min: 1, max: 4096, value: s.leds, ariaLabel: `${name}: ${t.leds}`,
        oninput: () => { const v = Math.floor(Number(count.value)); if (v >= 1 && v <= 4096) this._set(i, { leds: v }); },
        onblur: () => { count.value = this._sections[i]?.leds ?? count.value; } });
      const dark = html("input", { type: "checkbox", checked: s.start === null,
        onchange: () => this._set(i, dark.checked ? { start: null, end: null } : { start: 0, end: 9 }, true) });
      return html("div", { className: "row section" }, badge, html("label", {}, count, t.leds), html("label", {}, dark, t.dark),
        html("span", { className: "spacer" }),
        html("button", { type: "button", textContent: t.flip, ariaLabel: `${name}: ${t.flip}`, disabled: s.start === null, onclick: () => {
          const cur = this._sections[i]; this._set(i, normalize({ ...cur, start: cur.end, end: cur.start }));
        } }),
        html("button", { type: "button", textContent: t.remove, ariaLabel: `${name}: ${t.remove}`, onclick: () => {
          this._sections = this._sections.filter((_, k) => k !== i); this._changed(true);
        } }));
    }));
  }

  _renderStrip() {
    const pos = this._pos = expand(this._sections), r = Math.max(4, Math.min(13, 900 / (pos.length || 1)));
    this._ledLayer.replaceChildren(); this._lines.replaceChildren();
    const owner = this._sections.flatMap((s, i) => Array(s.leds).fill(i));
    this._leds = pos.map((p, i) => {
      if (p === null) return null;
      const [cx, cy] = point(p, LED_OUT);
      const dot = svg("circle", { class: "led", cx, cy, r }, this._ledLayer);
      svg("title", {}, dot).textContent = `LED ${i + 1}`;
      dot.dataset.section = owner[i];
      return dot;
    });
    if (pos.length && pos[0] !== null) {
      const [cx, cy] = point(pos[0], LED_OUT);
      svg("title", {}, svg("circle", { class: "first", cx, cy, r: r + 7 }, this._ledLayer)).textContent = this._t.first;
    }
    this._renderHandles();
    this._paint();
  }

  _renderHandles() {
    // Vorhandene Griffe weiterverwenden, sonst geht beim Ziehen der Fokus verloren.
    const wanted = this._sections.flatMap((s, i) => (s.start === null ? [] : [[i, "start"], [i, "end"]]));
    const old = new Map([...this._handles.children].map((g) => [g.dataset.key, g]));
    this._grips = wanted.map(([i, key]) => {
      const id = `${i}-${key}`, s = this._sections[i], out = key === "start" ? START_OUT : END_OUT;
      // Das Ende minimal in den Abschnitt rücken, damit es an Ecken auf der richtigen Seite steht.
      const dir = Math.sign(s.end - s.start) || 1, shown = key === "start" ? s.start + dir * 0.01 : s.end - dir * 0.01;
      const [x, y] = point(shown, out), [x0, y0] = point(shown, 0);
      svg("line", { x1: x0, y1: y0, x2: x, y2: y, stroke: color(i), "stroke-width": 3 }, this._lines);
      let g = old.get(id);
      if (!g) {
        g = svg("g", { class: `handle ${key}`, tabindex: 0, role: "slider", "aria-valuemin": 0, "aria-valuemax": PERIMETER,
          "aria-label": `${this._t.section} ${i + 1}: ${this._t[key]}` }, this._handles);
        g.dataset.key = id;
        svg("circle", { r: 20, "stroke-width": 5, stroke: color(i), fill: key === "start" ? color(i) : "var(--card-background-color, #fff)" }, g);
        svg("text", {}, g).textContent = i + 1;
        g.onkeydown = (ev) => {
          const step = { ArrowRight: 0.25, ArrowUp: 0.25, ArrowLeft: -0.25, ArrowDown: -0.25 }[ev.key];
          if (!step) return;
          ev.preventDefault();
          const cur = this._sections[i]; this._set(i, move(cur, key, cur[key] + step));
        };
      }
      old.delete(id);
      g.setAttribute("transform", `translate(${x} ${y})`);
      g.setAttribute("aria-valuenow", mod(s[key]).toFixed(2));
      return { i, key, x, y, g };
    });
    old.forEach((g) => g.remove());
  }

  _point(ev) {
    const p = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(this._svg.getScreenCTM().inverse());
    return [p.x, p.y];
  }

  _down(ev) {
    if (ev.button || this._drag) return;
    const [x, y] = this._point(ev), reach = 22 / this._svg.getScreenCTM().a; // auch am Handy gut zu treffen
    const closest = (items, px, py) => items.reduce((best, item) => {
      const d = Math.hypot(px(item) - x, py(item) - y);
      return d < best[0] ? [d, item] : best;
    }, [Infinity, null]);
    const [dGrip, grip] = closest(this._grips, (g) => g.x, (g) => g.y);
    const [dLed, led] = closest(this._leds.filter(Boolean), (c) => c.cx.baseVal.value, (c) => c.cy.baseVal.value);
    if (grip && dGrip <= Math.max(26, reach) && dGrip <= dLed + 10) {
      ev.preventDefault();
      this._drag = grip;
      this._svg.setPointerCapture(ev.pointerId);
      grip.g.focus({ focusVisible: false });
    } else if (led && dLed <= Math.max(16, reach)) {
      this._identify(this._leds.indexOf(led));
    }
  }

  _dragTo(ev) {
    const { i, key } = this._drag;
    let target = nearest(...this._point(ev));
    const others = this._sections.flatMap((s, k) => (s.start === null ? [] : [k === i && key === "start" ? null : s.start, k === i && key === "end" ? null : s.end]));
    const snap = [...CORNERS, ...others.filter((v) => v !== null).map(mod)]
      .map((v) => [Math.abs(mod(v - target + PERIMETER / 2) - PERIMETER / 2), v]).sort((a, b) => a[0] - b[0])[0];
    if (snap[0] < 0.4) target = snap[1];
    this._set(i, move(this._sections[i], key, target));
  }

  async _identify(led) {
    try {
      await this._call("identify", { entry_id: this._entry, led, count: Math.max(this._wled ?? 0, this._pos.length) });
      clearTimeout(this._markTimer);
      this._mark = led; this._paint();
      this._markTimer = setTimeout(() => { this._mark = null; this._paint(); }, 3000);
    } catch (err) { this._message = this._error(err); this._update(); }
  }

  /** Die Integration schickt Farben und Zustand, sobald sich etwas ändert; die Seite fragt nicht nach. */
  async _subscribe() {
    this._unsubscribe();
    if (!this.isConnected || document.hidden || !this._entry) return;
    const entry = this._entry, sub = this._sub = {};
    try {
      const unsub = await this._hass.connection.subscribeMessage((state) => this._state(entry, state),
        { type: "ambilight_wled/subscribe", entry_id: entry });
      if (this._sub === sub) sub.unsub = unsub; else unsub();
    } catch { // z. B. Eintrag gelöscht: später erneut versuchen
      if (this._sub !== sub) return;
      this._state(entry, { loaded: false });
      this._retry = setTimeout(() => this._subscribe(), 2000);
    }
  }

  _unsubscribe() {
    clearTimeout(this._retry);
    const sub = this._sub;
    this._sub = null;
    sub?.unsub?.().catch?.(() => {});
  }

  _state(entry, state) {
    if (entry !== this._entry || !this._svg) return;
    const t = this._t;
    if (state.loaded) {
      this._zones = state.zones; this._showSync(state);
      this._live.textContent = state.zones.length ? "" : state.running ? t.waiting : t.off;
    } else { // während die Integration neu lädt
      this._zones = []; this._live.textContent = t.lost; this._syncUnknown(t.lost);
    }
    this._paint();
  }

  _paint() {
    if (!this._svg) return;
    const rgb = (c) => `rgb(${c.map(Math.round).join(" ")})`, zones = this._zones;
    this._leds?.forEach((dot, i) => dot && dot.setAttribute("fill",
      this._mark != null ? (i === this._mark ? "#fff" : "#000")
        : zones.length > 1 ? rgb(sample(zones, this._pos[i])) : color(Number(dot.dataset.section))));
    const key = zones.map(([p]) => p).join();
    if (key !== this._zoneKey) {
      this._zoneKey = key; this._zoneLayer.replaceChildren();
      const sides = [[0, 9], [9, 25], [25, 34], [34, 50]].map(([a, b]) => zones.filter(([p]) => p > a && p < b).length);
      this._zoneRects = zones.map(([p]) => {
        const side = p < 9 ? 0 : p < 25 ? 1 : p < 34 ? 2 : 3, length = ((side % 2 ? W : H) / sides[side]) - 4;
        const [x, y] = point(p, -16);
        return svg("rect", side % 2 ? { x: x - length / 2, y: y - 12, width: length, height: 24 }
          : { x: x - 12, y: y - length / 2, width: 24, height: length }, this._zoneLayer);
      });
    }
    zones.forEach(([, c], i) => this._zoneRects[i].setAttribute("fill", rgb(c)));
  }
}

if (globalThis.customElements && !customElements.get("ambilight-wled-panel")) {
  customElements.define("ambilight-wled-panel", AmbilightWledPanel);
}
