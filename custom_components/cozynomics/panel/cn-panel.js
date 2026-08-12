/**
 * CozyNomics — configuration panel.
 *
 * Visual system: every element is coloured by which fuel it belongs to.
 * Ember = gas and the boiler. Frost = electricity and the AC. That split is
 * the whole point of the product, so it carries the colour rather than
 * decorating it. Figures are set in tabular monospace, ledger-style.
 */

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_LABEL = { mon: "M", tue: "T", wed: "W", thu: "T", fri: "F", sat: "S", sun: "S" };
const MODES = [
  { id: "off", label: "Off", hint: "No climate control in this room" },
  { id: "ac", label: "AC only", hint: "Always use the AC unit" },
  { id: "boiler", label: "Boiler only", hint: "Always use the radiators" },
  { id: "auto", label: "Auto", hint: "Pick whichever is cheaper right now" },
];

// Mirrors SCHEDULE_SLOT_MODES in const.py.
const SLOT_MODES = [
  { id: "auto", label: "Auto" },
  { id: "off", label: "Off" },
];

// Mirrors const.py: a room's thermostat is either an entity the user already
// has, or one CozyNomics generates and manages itself.
const THERMOSTAT_SOURCE_EXISTING = "existing";
const THERMOSTAT_SOURCE_VIRTUAL = "virtual";

// Mirrors virtual_thermostat_entity_id() in const.py — must stay identical or
// the id shown here won't match the entity the backend actually creates.
function virtualThermostatEntityId(roomId) {
  return `climate.cozynomics_${roomId}`;
}

// Mirrors BOILER_PROTOCOLS in const.py. Adding a new protocol is adding an
// entry here plus, if it has its own telemetry, a case in _boilerTelemetryFields.
const BOILER_PROTOCOLS = [
  {
    id: "opentherm",
    label: "OpenTherm",
    hint: "OpenTherm Gateway, Plugwise Emma/Anna in external-control mode, or similar — modulating, with live telemetry.",
  },
  {
    id: "generic",
    label: "Generic",
    hint: "A plain on/off boiler behind a switch or basic thermostat, with no extra telemetry.",
  },
];

// Mirrors NOTIFICATION_EVENT_TYPES in const.py. Adding a new kind of thing to
// notify about is adding an entry here plus in const.py — the delivery
// mechanism (notifications.py) and this page's layout don't change.
const NOTIFICATION_EVENT_TYPES = [
  {
    id: "manual_radiator_action",
    label: "Open/close a manual radiator",
    hint: "A room's radiator isn't smart and needs a person to open or close it by hand.",
  },
  {
    id: "room_blocked",
    label: "Room blocked",
    hint: "A room can't do anything about its requested setpoint right now — e.g. it lost a shared AC unit to another room and has no radiator to fall back on.",
  },
];

const STYLES = `
  :host {
    --ember: #e08a2e;
    --ember-soft: rgba(224, 138, 46, 0.12);
    --frost: #2fa8c4;
    --frost-soft: rgba(47, 168, 196, 0.12);
    --moss: #3f9d6d;
    --moss-soft: rgba(63, 157, 109, 0.12);
    --ink: var(--primary-text-color, #16191d);
    --ink-dim: var(--secondary-text-color, #6b7280);
    --rule: var(--divider-color, rgba(120, 130, 145, 0.24));
    --surface: var(--card-background-color, #ffffff);
    --sunken: rgba(125, 135, 150, 0.07);
    --radius: 10px;
    --mono: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace;
    --sans: var(--paper-font-body1_-_font-family, "Roboto", system-ui, sans-serif);

    display: block;
    height: 100%;
    overflow: hidden;
    background: var(--primary-background-color, #f5f6f8);
    color: var(--ink);
    font-family: var(--sans);
    font-size: 14px;
    line-height: 1.5;
  }

  * { box-sizing: border-box; }
  button { font: inherit; color: inherit; }

  .shell { display: flex; height: 100%; }

  /* ---------- navigation rail ---------- */
  .rail {
    width: 216px;
    flex: 0 0 216px;
    border-right: 1px solid var(--rule);
    background: var(--surface);
    padding: 20px 12px;
    display: flex;
    flex-direction: column;
    gap: 22px;
    overflow-y: auto;
  }
  .brand { padding: 0 8px; }
  .brand .mark {
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    display: flex;
    gap: 3px;
    margin-bottom: 6px;
  }
  .brand .mark i { font-style: normal; }
  .brand .mark i:nth-child(1) { color: var(--ember); }
  .brand .mark i:nth-child(2) { color: var(--frost); }
  .brand .mark i:nth-child(3) { color: var(--ink-dim); }
  .brand h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 650;
    letter-spacing: -0.015em;
  }
  .brand .tagline {
    margin: 3px 0 0;
    font-size: 11px;
    color: var(--ink-dim);
    line-height: 1.3;
  }

  .navgroup > span {
    display: block;
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--ink-dim);
    padding: 0 8px 8px;
  }
  .navitem {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    width: 100%;
    text-align: left;
    background: none;
    border: 0;
    border-radius: 8px;
    padding: 8px 10px;
    cursor: pointer;
    color: var(--ink-dim);
    font-weight: 500;
  }
  .navitem:hover { background: var(--sunken); color: var(--ink); }
  .navitem[aria-current="true"] {
    background: var(--sunken);
    color: var(--ink);
    font-weight: 600;
    box-shadow: inset 2px 0 0 var(--ember);
  }
  .navitem .count {
    font-family: var(--mono);
    font-size: 11px;
    font-variant-numeric: tabular-nums;
    color: var(--ink-dim);
  }

  /* ---------- main pane ---------- */
  .pane { flex: 1; min-width: 0; overflow-y: auto; }
  .pane-inner { max-width: 900px; margin: 0 auto; padding: 28px 28px 120px; }

  .pagehead { margin-bottom: 24px; }
  .pagehead .eyebrow {
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--ink-dim);
  }
  .pagehead h2 {
    margin: 6px 0 6px;
    font-size: 23px;
    font-weight: 650;
    letter-spacing: -0.02em;
  }
  .pagehead p { margin: 0; color: var(--ink-dim); max-width: 62ch; }

  /* ---------- cards ---------- */
  .card {
    background: var(--surface);
    border: 1px solid var(--rule);
    border-radius: var(--radius);
    margin-bottom: 14px;
    overflow: hidden;
  }
  .card > header {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 13px 16px;
    border-bottom: 1px solid var(--rule);
  }
  .card > header h3 {
    margin: 0;
    font-size: 14px;
    font-weight: 620;
    letter-spacing: -0.01em;
    flex: 1;
  }
  .card > header .sub {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--ink-dim);
  }
  .card .body { padding: 16px; }
  .card.ember { border-left: 3px solid var(--ember); }
  .card.frost { border-left: 3px solid var(--frost); }

  /* ---------- form primitives ---------- */
  .field { margin-bottom: 16px; }
  .field:last-child { margin-bottom: 0; }
  .field > label,
  .fieldlabel {
    display: block;
    font-size: 12px;
    font-weight: 600;
    margin-bottom: 5px;
  }
  .field .help {
    font-size: 12px;
    color: var(--ink-dim);
    margin: -1px 0 6px;
  }
  input[type="text"], input[type="number"], input[type="time"], select {
    width: 100%;
    padding: 8px 10px;
    border: 1px solid var(--rule);
    border-radius: 7px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  input[type="text"] { font-family: var(--mono); font-size: 12.5px; }
  input:focus-visible, select:focus-visible, button:focus-visible {
    outline: 2px solid var(--frost);
    outline-offset: 1px;
  }
  .row { display: flex; gap: 12px; flex-wrap: wrap; }
  .row > * { flex: 1; min-width: 170px; }

  /* ---------- multi-entity field rows (windows, radiators, ...) ---------- */
  .entrow { display: flex; gap: 8px; margin-bottom: 8px; }
  .entrow input { flex: 1; }
  .entrow .btn { flex: 0 0 auto; }

  .btn {
    border: 1px solid var(--rule);
    background: var(--surface);
    border-radius: 7px;
    padding: 7px 12px;
    cursor: pointer;
    font-size: 13px;
    font-weight: 550;
  }
  .btn:hover { background: var(--sunken); }
  .btn.primary {
    background: var(--ember);
    border-color: var(--ember);
    color: #fff;
  }
  .btn.primary:hover { filter: brightness(1.06); }
  .btn.ghost { border-style: dashed; color: var(--ink-dim); }
  .btn.danger { color: var(--error-color, #c0392b); border-color: transparent; background: none; }
  .btn.danger:hover { background: rgba(192, 57, 43, 0.09); }
  .btn.tiny { padding: 4px 8px; font-size: 12px; }

  /* ---------- chips ---------- */
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 1px solid var(--rule);
    border-radius: 20px;
    padding: 4px 10px;
    background: var(--surface);
    cursor: pointer;
    font-size: 12px;
    max-width: 100%;
  }
  .chip:hover { background: var(--sunken); }
  .chip[aria-pressed="true"] {
    border-color: var(--frost);
    background: var(--frost-soft);
    color: var(--ink);
    font-weight: 560;
  }
  .chip .eid {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--ink-dim);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .chip.assigned { border-color: var(--moss); background: var(--moss-soft); }
  .chip .x { color: var(--ink-dim); font-weight: 700; line-height: 1; }

  .daybar { display: flex; gap: 3px; }
  .daybtn {
    width: 26px; height: 26px;
    border: 1px solid var(--rule);
    background: var(--surface);
    border-radius: 6px;
    font-size: 11px;
    font-family: var(--mono);
    cursor: pointer;
    color: var(--ink-dim);
  }
  .daybtn[aria-pressed="true"] {
    background: var(--ember-soft);
    border-color: var(--ember);
    color: var(--ink);
    font-weight: 700;
  }

  /* ---------- slots (segmented entity roles) ---------- */
  .slot {
    padding: 14px 0;
    border-top: 1px dashed var(--rule);
  }
  .slot:first-child { border-top: 0; padding-top: 0; }
  .slot .slothead {
    display: flex;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 6px;
  }
  .slot .slothead strong { font-size: 13px; font-weight: 620; }
  .slot .slothead .tag {
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--ink-dim);
  }
  .suggestline {
    display: flex;
    align-items: baseline;
    gap: 8px;
    margin-top: 8px;
    flex-wrap: wrap;
  }
  .suggestline > span {
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--ink-dim);
  }

  /* ---------- room accordion ---------- */
  .roomhead {
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
    background: none;
    border: 0;
    padding: 14px 16px;
    cursor: pointer;
    text-align: left;
  }
  .roomhead:hover { background: var(--sunken); }
  .roomhead .rname { font-size: 15px; font-weight: 620; letter-spacing: -0.01em; }
  .roomhead .rmeta {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--ink-dim);
    margin-left: auto;
    display: flex;
    gap: 10px;
    align-items: center;
  }
  .modetag {
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    padding: 2px 7px;
    border-radius: 20px;
    border: 1px solid var(--rule);
  }
  .modetag.auto { border-color: var(--moss); color: var(--moss); }
  .modetag.ac { border-color: var(--frost); color: var(--frost); }
  .modetag.boiler { border-color: var(--ember); color: var(--ember); }
  .caret { color: var(--ink-dim); font-family: var(--mono); }

  /* ---------- tables ---------- */
  table.ledger { width: 100%; border-collapse: collapse; }
  table.ledger th {
    text-align: left;
    font-family: var(--mono);
    font-size: 10px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--ink-dim);
    font-weight: 500;
    padding: 0 10px 8px 0;
  }
  table.ledger td {
    padding: 7px 10px 7px 0;
    border-top: 1px solid var(--rule);
    vertical-align: middle;
  }
  table.ledger td.num { font-family: var(--mono); font-variant-numeric: tabular-nums; }
  table.ledger input[type="time"] { width: 108px; }
  table.ledger input[type="number"] { width: 88px; }

  /* ---------- empty states ---------- */
  .empty {
    border: 1px dashed var(--rule);
    border-radius: var(--radius);
    padding: 28px 20px;
    text-align: center;
    color: var(--ink-dim);
  }
  .empty strong { display: block; color: var(--ink); font-size: 14px; margin-bottom: 4px; }
  .empty p { margin: 0 auto 14px; max-width: 44ch; font-size: 13px; }

  .notice {
    display: flex;
    gap: 10px;
    padding: 11px 13px;
    border-radius: 8px;
    background: var(--sunken);
    font-size: 12.5px;
    color: var(--ink-dim);
    margin-bottom: 14px;
  }
  .notice b { color: var(--ink); font-weight: 600; }

  /* ---------- save bar ----------
   * Deliberately NOT position:fixed relative to the document — this panel
   * is mounted deep inside Home Assistant's own layout, which may put a
   * transform/contain on an ancestor (for page transitions etc.), and that
   * silently turns "fixed" into something scoped to that ancestor instead of
   * the viewport. The bar can then end up positioned off-screen, which looks
   * exactly like "there is no save button" and "changes don't save" — the
   * dirty state was tracked fine, the bar was just invisible.
   * position:sticky inside .pane (the actual scrolling element) has no
   * such ambiguity: it always sticks to the bottom of that scroll
   * container, which is guaranteed to be on screen. */
  .savebar {
    position: sticky;
    bottom: 0;
    left: 0; right: 0;
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 28px;
    background: var(--surface);
    border-top: 1px solid var(--rule);
    box-shadow: 0 -2px 10px rgba(0, 0, 0, 0.06);
    transform: translateY(110%);
    transition: transform 0.18s ease;
    z-index: 5;
  }
  .savebar.show { transform: none; }
  .savebar .msg { flex: 1; font-size: 13px; }
  .savebar .msg em { font-style: normal; color: var(--ink-dim); }

  @media (prefers-reduced-motion: reduce) {
    .savebar { transition: none; }
  }
  @media (max-width: 820px) {
    .shell { flex-direction: column; }
    .rail {
      width: auto; flex: 0 0 auto;
      flex-direction: row; align-items: center; gap: 12px;
      border-right: 0; border-bottom: 1px solid var(--rule);
      padding: 12px; overflow-x: auto;
    }
    .rail .brand { display: none; }
    .navgroup { display: flex; align-items: center; gap: 6px; }
    .navgroup > span { display: none; }
    .navitem { width: auto; white-space: nowrap; }
    .pane-inner { padding: 20px 16px 140px; }
    .savebar { padding: 12px 16px; }
  }
`;

/* ------------------------------------------------------------------ utils */

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );

const uid = (prefix) =>
  `${prefix}_${Math.random().toString(16).slice(2, 10)}`;

const clone = (o) => JSON.parse(JSON.stringify(o));

const EMPTY_CONFIG = {
  general: {},
  global_schedule: [],
  compressor_groups: [],
  ac_units: [],
  boiler: {},
  rooms: [],
  notification_rules: [],
};

/* --------------------------------------------------------------- element */

class CnPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });

    this._hass = null;
    this._loaded = false;
    this._loading = false;
    this._error = null;
    this._dirty = false;
    this._saving = false;
    this._flash = null;

    this.config = clone(EMPTY_CONFIG);
    this.saved = clone(EMPTY_CONFIG);
    this.meta = { areas: [], entities: [], energy: { available: false }, persons: [] };
    // Live coordinator output — refreshed on a timer, not part of the saved
    // config. Used only to show what's happening right now (e.g. "open this
    // room's radiator by hand"), never written back.
    this.status = { rooms: {}, boiler: null };
    this._statusTimer = null;

    this.view = "dashboard";
    this.openRoom = null;
    this.suggestions = {};
    this._pendingSuggest = {};
    this.boilerSuggestions = null;
    this._pendingBoilerSuggest = false;
    // Staged (not-yet-committed) text for each multi-entity field's trailing
    // "add" row, keyed by `${roomId}:${path}`. Lives here rather than just
    // in the DOM because a suggestion chip click re-renders the page.
    this._draft = {};
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._loaded && !this._loading) this._load();
  }
  get hass() {
    return this._hass;
  }

  connectedCallback() {
    this.shadowRoot.innerHTML = `<style>${STYLES}</style><div class="shell"></div>`;
    this.shadowRoot.addEventListener("click", (e) => this._onClick(e));
    this.shadowRoot.addEventListener("input", (e) => this._onInput(e));
    this.shadowRoot.addEventListener("change", (e) => this._onInput(e));
    this.render();
    this._statusTimer = setInterval(() => this._loadStatus(), 30000);
  }

  disconnectedCallback() {
    if (this._statusTimer) clearInterval(this._statusTimer);
    this._statusTimer = null;
  }

  /* ------------------------------------------------------------ data io */

  async _ws(msg) {
    return this._hass.connection.sendMessagePromise(msg);
  }

  async _load() {
    this._loading = true;
    try {
      const [cfg, meta] = await Promise.all([
        this._ws({ type: "cozynomics/config/get" }),
        this._ws({ type: "cozynomics/meta" }),
      ]);
      this.saved = cfg.config;
      this.config = clone(cfg.config);
      this.meta = meta;
      this._applyEnergyDefaults();
      this._loaded = true;
      this._error = null;
    } catch (err) {
      this._error =
        err?.message || "Could not reach the coordinator. Reload the page to retry.";
    } finally {
      this._loading = false;
      this.render();
    }
    this._loadStatus();
  }

  /** Live coordinator output, polled on a timer — never blocks or shows an
   *  error state; a stale/missing status just means the banners don't
   *  update, not that the panel is broken. */
  async _loadStatus() {
    try {
      const next = await this._ws({ type: "cozynomics/status" });
      const changed = JSON.stringify(next) !== JSON.stringify(this.status);
      this.status = next;
      // Skip the re-render when nothing changed — this runs on a timer, and
      // a full innerHTML re-render mid-poll would otherwise interrupt
      // whatever the user's doing (typing, an open dropdown) every ~30s for
      // no reason.
      if (changed) this.render();
    } catch (err) {
      // best-effort; keep whatever status we last had
    }
  }

  /** Pre-fill gas and electricity from the Energy dashboard on first run. */
  _applyEnergyDefaults() {
    const g = this.config.general || (this.config.general = {});
    const energy = this.meta.energy || {};
    if (g.gas_usage_source !== "manual" && !g.gas_usage_entity && energy.gas?.length) {
      g.gas_usage_entity = energy.gas[0];
    }
    if (
      g.electricity_usage_source !== "manual" &&
      !g.electricity_usage_entity &&
      energy.electricity?.length
    ) {
      g.electricity_usage_entity = energy.electricity[0];
    }

    // Same idea for price: if the user hasn't picked a price source yet and
    // the Energy dashboard has one configured (either a price entity or a
    // static rate), use it as the starting point.
    for (const key of ["gas", "electricity"]) {
      const sourceKey = `${key}_price_source`;
      if (g[sourceKey] && g[sourceKey] !== "none") continue;
      const priceEntities = energy[`${key}_price_entity`] || [];
      const staticPrice = energy[`${key}_static_price`];
      if (priceEntities.length) {
        g[sourceKey] = "entity";
        g[`${key}_price_entity`] = priceEntities[0];
      } else if (typeof staticPrice === "number") {
        g[sourceKey] = "static";
        g[`${key}_static_price`] = staticPrice;
      }
    }
  }

  async _save() {
    if (this._saving) return;
    this._saving = true;
    this.render();
    try {
      const res = await this._ws({
        type: "cozynomics/config/save",
        config: this.config,
      });
      this.saved = res.config;
      this.config = clone(res.config);
      this._dirty = false;
      this._flash = "Settings saved";
      setTimeout(() => {
        this._flash = null;
        this.render();
      }, 2600);
    } catch (err) {
      this._flash = `Not saved — ${err?.message || "the server rejected the change"}`;
    } finally {
      this._saving = false;
      this.render();
    }
  }

  _discard() {
    this.config = clone(this.saved);
    this._dirty = false;
    this.render();
  }

  _touch(rerender = false) {
    this._dirty = true;
    if (rerender) this.render();
    else this._syncSaveBar();
  }

  _syncSaveBar() {
    const bar = this.shadowRoot.querySelector(".savebar");
    if (bar) bar.classList.toggle("show", this._dirty || !!this._flash);
  }

  /** Ask the backend which entities could fill each role in a room. */
  async _fetchSuggestions(room) {
    const key = `${room.id}:${(room.areas || []).join(",")}:${room.name}`;
    if (this._pendingSuggest[room.id] === key) return;
    this._pendingSuggest[room.id] = key;
    try {
      const res = await this._ws({
        type: "cozynomics/suggestions",
        room_name: room.name || "",
        areas: room.areas || [],
      });
      this.suggestions[room.id] = res.suggestions;
    } catch {
      this.suggestions[room.id] = { _error: true };
    }
    this.render();
  }

  /** Ask the backend which entities could fill each boiler role. House-wide
   *  and static, so this only ever needs to run once. */
  async _fetchBoilerSuggestions() {
    if (this.boilerSuggestions || this._pendingBoilerSuggest) return;
    this._pendingBoilerSuggest = true;
    try {
      const res = await this._ws({ type: "cozynomics/boiler_suggestions" });
      this.boilerSuggestions = res.suggestions;
    } catch {
      this.boilerSuggestions = { _error: true };
    }
    this.render();
  }

  /* --------------------------------------------------------- lookups */

  _entityName(entityId) {
    const hit = this.meta.entities.find((e) => e.entity_id === entityId);
    return hit ? hit.name : entityId;
  }

  _acUnit(id) {
    return (this.config.ac_units || []).find((u) => u.id === id);
  }

  _areaName(areaId) {
    const a = this.meta.areas.find((x) => x.area_id === areaId);
    return a ? a.name : areaId;
  }

  _roomsUsingGroup(groupId) {
    return (this.config.ac_units || []).filter((u) => u.group_id === groupId).length;
  }

  /* ---- compressor groups: every AC unit belongs to one. Units that don't
     physically share an outdoor unit with anything else get a private
     ("implicit") group of their own, so heat/cool capability and outdoor
     power metering always live in the same place regardless of whether the
     unit is grouped. Implicit groups never show up in the shared
     compressor-groups list — they're rendered inline on the AC unit card
     instead. */

  _groupFor(groupId) {
    return (this.config.compressor_groups || []).find((g) => g.id === groupId);
  }

  _explicitGroups() {
    return (this.config.compressor_groups || []).filter((g) => !g.implicit);
  }

  _ensureImplicitGroup(unit) {
    let group = this._groupFor(unit.group_id);
    if (group && group.implicit) return group;
    group = {
      id: uid("grp"),
      name: `${unit.name || "Unit"} — own unit`,
      power_entity: null,
      notes: "",
      can_heat: true,
      can_cool: true,
      implicit: true,
    };
    (this.config.compressor_groups || (this.config.compressor_groups = [])).push(group);
    return group;
  }

  _dropImplicitGroup(unit) {
    const groups = this.config.compressor_groups || [];
    const idx = groups.findIndex((g) => g.id === unit.group_id && g.implicit);
    if (idx !== -1) groups.splice(idx, 1);
  }

  // Called when the "Compressor group" <select> on an AC unit card changes.
  _setUnitGroup(unit, groupId) {
    if (groupId) {
      this._dropImplicitGroup(unit);
      unit.group_id = groupId;
    } else {
      unit.group_id = this._ensureImplicitGroup(unit).id;
    }
  }

  _compressorCapabilityChips(group) {
    return `<div class="chips">
      <button class="chip" aria-pressed="${group.can_heat !== false}"
        data-grouptoggle="can_heat" data-group="${esc(group.id)}">Heat</button>
      <button class="chip" aria-pressed="${group.can_cool !== false}"
        data-grouptoggle="can_cool" data-group="${esc(group.id)}">Cool</button>
    </div>`;
  }

  /* ------------------------------------------------------- render root */

  render() {
    const shell = this.shadowRoot?.querySelector(".shell");
    if (!shell) return;

    if (this._error) {
      shell.innerHTML = `<div class="pane"><div class="pane-inner">
        <div class="empty"><strong>Can't load the coordinator</strong>
        <p>${esc(this._error)}</p></div></div></div>`;
      return;
    }
    if (!this._loaded) {
      shell.innerHTML = `<div class="pane"><div class="pane-inner">
        <div class="empty"><p>Reading your configuration…</p></div></div></div>`;
      return;
    }

    shell.innerHTML = `${this._rail()}<div class="pane"><div class="pane-inner">
      ${this._page()}
    </div>${this._saveBar()}</div>`;
    this._syncSaveBar();
  }

  _rail() {
    const c = this.config;
    const item = (id, label, count) => `
      <button class="navitem" data-nav="${id}" aria-current="${this.view === id}">
        <span>${esc(label)}</span>
        ${count !== undefined ? `<span class="count">${count}</span>` : ""}
      </button>`;

    return `<nav class="rail">
      <div class="brand">
        <div class="mark"><i>gas</i><i>·</i><i>power</i></div>
        <h1>CozyNomics</h1>
        <p class="tagline">Smart comfort without stupid energy bills.</p>
      </div>
      <div class="navgroup">
        <span>Overview</span>
        ${item("dashboard", "Dashboard")}
      </div>
      <div class="navgroup">
        <span>Settings</span>
        ${item("sources", "Energy sources")}
        ${item("rooms", "Rooms", (c.rooms || []).length)}
        ${item("ac", "AC units", (c.ac_units || []).length)}
        ${item("boiler", "Boiler")}
        ${item("schedule", "Schedule", (c.global_schedule || []).length)}
        ${item("notifications", "Notifications", (c.notification_rules || []).length)}
      </div>
    </nav>`;
  }

  _saveBar() {
    const msg = this._flash
      ? `<b>${esc(this._flash)}</b>`
      : `<em>Unsaved changes</em>`;
    return `<div class="savebar">
      <div class="msg">${msg}</div>
      ${
        this._dirty
          ? `<button class="btn" data-act="discard">Discard</button>
             <button class="btn primary" data-act="save" ${this._saving ? "disabled" : ""}>
               ${this._saving ? "Saving…" : "Save changes"}
             </button>`
          : ""
      }
    </div>`;
  }

  _page() {
    switch (this.view) {
      case "sources":
        return this._pageSources();
      case "rooms":
        return this._pageRooms();
      case "ac":
        return this._pageAc();
      case "boiler":
        return this._pageBoiler();
      case "schedule":
        return this._pageSchedule();
      case "notifications":
        return this._pageNotifications();
      default:
        return this._pageDashboard();
    }
  }

  /* --------------------------------------------------- shared widgets */

  /** A free-text entity field backed by a native datalist, so it stays fast
   *  with thousands of entities and still allows typing an id by hand. For
   *  a room's list-valued slots (windows, radiators), see
   *  `_multiEntityField` instead — this one is for single-value fields. */
  _entityInput(path, value, placeholder = "sensor.example") {
    return `<input type="text" list="cn-entities" spellcheck="false"
      placeholder="${esc(placeholder)}"
      data-path="${esc(path)}" value="${esc(value || "")}">`;
  }

  _entityDatalist() {
    return `<datalist id="cn-entities">
      ${this.meta.entities
        .map((e) => `<option value="${esc(e.entity_id)}">${esc(e.name)}</option>`)
        .join("")}
    </datalist>`;
  }

  /** Clickable quick-fill chips from the backend's per-room suggestions.
   *
   *  Single-value fields (thermostat, current temperature) set the field
   *  directly, same as always. Multi-value fields (windows, radiators) only
   *  stage the value into the field's trailing "add" row — same as typing
   *  it in by hand — so it still has to be committed with Add. */
  _suggestChips(room, role, path, { multi = false } = {}) {
    const bucket = (this.suggestions[room.id] || {})[role];
    if (!bucket || !bucket.length) return "";
    const draftKey = `${room.id}:${path}`;
    const current = multi ? room[path] || [] : [room[path]];
    const staged = multi ? this._draft[draftKey] : undefined;
    const chips = bucket
      .slice(0, 8)
      .map((s) => {
        const on = current.includes(s.entity_id) || staged === s.entity_id;
        const attrs = multi
          ? `data-draftfill="${esc(path)}" data-room="${esc(room.id)}"
             data-value="${esc(s.entity_id)}"`
          : `data-fill="${esc(path)}" data-room="${esc(room.id)}"
             data-value="${esc(s.entity_id)}"`;
        return `<button class="chip ${on ? "assigned" : ""}" ${attrs}
          title="${esc(s.reason)}">
          <span>${esc(s.name)}</span>
          <span class="eid">${esc(s.entity_id)}</span>
        </button>`;
      })
      .join("");
    return `<div class="suggestline"><span>Found in room</span><div class="chips">${chips}</div></div>`;
  }

  /** Reusable "assign zero or more entities" field — windows, radiators, or
   *  any future slot like them. One input per assigned entity, each with
   *  its own Remove button, plus a trailing blank input whose Add button
   *  commits it and opens a fresh blank row underneath. Pass `role` to also
   *  show "Found in room" suggestions; clicking one only stages its value
   *  into the trailing input, same as typing it — Add still commits it. */
  _multiEntityField(room, path, placeholder, { role } = {}) {
    const list = room[path] || [];
    const draftKey = `${room.id}:${path}`;
    const draftValue = this._draft[draftKey] || "";

    const rows = list
      .map(
        (eid, i) => `<div class="entrow">
          <input type="text" list="cn-entities" spellcheck="false"
            placeholder="${esc(placeholder)}" value="${esc(eid)}"
            data-room="${esc(room.id)}" data-entlist="${esc(path)}" data-index="${i}">
          <button class="btn tiny" data-act="remove-entity-row"
            data-room="${esc(room.id)}" data-entlist="${esc(path)}" data-index="${i}">
            Remove
          </button>
        </div>`
      )
      .join("");

    const addRow = `<div class="entrow">
      <input type="text" list="cn-entities" spellcheck="false"
        placeholder="${esc(placeholder)}" value="${esc(draftValue)}"
        data-room="${esc(room.id)}" data-draft="${esc(path)}">
      <button class="btn tiny" data-act="add-entity-row"
        data-room="${esc(room.id)}" data-entlist="${esc(path)}">Add</button>
    </div>`;

    const suggestions = role ? this._suggestChips(room, role, path, { multi: true }) : "";

    return `${rows}${addRow}${suggestions}`;
  }

  /* ------------------------------------------------------- dashboard */

  _pageDashboard() {
    const c = this.config;
    const g = c.general || {};
    const rooms = c.rooms || [];
    const hasGas = !!g.gas_usage_entity;
    const hasPower = !!g.electricity_usage_entity;
    const hasOutside = !!g.outside_temp_entity;
    const wired = rooms.filter((r) => r.current_temp_entity).length;

    const check = (ok, label, hint, nav) => `
      <tr>
        <td class="num" style="width:1%;color:${ok ? "var(--moss)" : "var(--ink-dim)"}">
          ${ok ? "✓" : "○"}
        </td>
        <td><strong style="font-weight:600">${esc(label)}</strong>
          <div class="help" style="margin:0">${esc(hint)}</div></td>
        <td style="width:1%;text-align:right">
          <button class="btn tiny" data-nav="${nav}">${ok ? "Review" : "Set up"}</button>
        </td>
      </tr>`;

    const needsManualRadiator = rooms
      .map((r) => ({ room: r, status: this.status.rooms[r.id] || {} }))
      .filter((x) => x.status.manual_radiator_needed)
      // Primary (this room's only heat source) before supplemental (extra,
      // optional heat) — the urgent ones shouldn't get buried below FYIs.
      .sort((a, b) => (a.status.manual_radiator_priority === "primary" ? -1 : 1)
        - (b.status.manual_radiator_priority === "primary" ? -1 : 1));
    const anyPrimary = needsManualRadiator.some((x) => x.status.manual_radiator_priority === "primary");

    return `
      <div class="pagehead">
        <div class="eyebrow">Overview</div>
        <h2>Dashboard</h2>
        <p>Once the coordinator is running, this is where the cost comparison lives —
        what you spent, what the cheaper option would have cost, and which rooms
        drove the difference.</p>
      </div>

      ${
        needsManualRadiator.length
          ? `<div class="card" style="border-color:${anyPrimary ? "var(--ember)" : "var(--rule)"}">
              <header><h3>${anyPrimary ? "Action needed" : "Optional — extra heat available"}</h3>
                <span class="sub" style="color:var(--ember)">${needsManualRadiator.length}</span></header>
              <div class="body">
                <table class="ledger"><tbody>
                  ${needsManualRadiator
                    .map(({ room: r, status: s }) => {
                      const supplemental = s.manual_radiator_priority !== "primary";
                      return `<tr>
                        <td class="num" style="width:1%;color:var(--ember)">${supplemental ? "·" : "⚠"}</td>
                        <td><strong style="font-weight:600">${
                          supplemental
                            ? `${esc(r.name)} could use extra heat from its manual radiator too`
                            : `Be sure to open the radiator in ${esc(r.name)}`
                        }</strong>
                          <div class="help" style="margin:0">${
                            supplemental
                              ? "Optional — this room's smart radiators are already handling it."
                              : "It isn't smart — CozyNomics can't open it for you."
                          }</div></td>
                        <td style="width:1%;text-align:right">
                          <button class="btn tiny" data-nav="rooms">Review</button>
                        </td>
                      </tr>`;
                    })
                    .join("")}
                </tbody></table>
              </div>
            </div>`
          : ""
      }

      <div class="card">
        <header><h3>Cost savings</h3><span class="sub">not yet available</span></header>
        <div class="body">
          <div class="empty" style="border:0;padding:22px 8px">
            <strong>Nothing to compare yet</strong>
            <p>Savings need history: a few days of gas and electricity readings
            alongside room temperatures, so the coordinator can learn how your home
            actually holds heat. Finish the setup below and leave it running.</p>
          </div>
        </div>
      </div>

      <div class="card">
        <header><h3>Setup progress</h3>
          <span class="sub">${
            [hasGas || hasPower, rooms.length > 0, wired > 0, hasOutside].filter(Boolean)
              .length
          }/4</span>
        </header>
        <div class="body">
          <table class="ledger"><tbody>
            ${check(
              hasGas || hasPower,
              "Energy sources",
              hasGas && hasPower
                ? "Gas and electricity are both connected."
                : "Connect at least one of gas or electricity usage.",
              "sources"
            )}
            ${check(
              rooms.length > 0,
              "Rooms",
              rooms.length
                ? `${rooms.length} room${rooms.length === 1 ? "" : "s"} defined.`
                : "Define the spaces you want to control.",
              "rooms"
            )}
            ${check(
              wired > 0,
              "Room temperature",
              wired
                ? `${wired} of ${rooms.length} rooms report a temperature.`
                : "Rooms need a temperature sensor before anything can be decided.",
              "rooms"
            )}
            ${check(
              hasOutside,
              "Outside temperature",
              hasOutside
                ? "Used to model how fast your radiators give up their heat."
                : "Pick the sensor that reads outdoors.",
              "sources"
            )}
          </tbody></table>
        </div>
      </div>`;
  }

  /* --------------------------------------------------- energy sources */

  _pageSources() {
    const g = this.config.general || {};
    const energy = this.meta.energy || {};

    const fuelCard = (opts) => {
      const { key, title, tone, detected, unit, priceUnit } = opts;
      const source = g[`${key}_usage_source`] || "energy";
      const auto = source === "energy";
      const detectedList = detected || [];
      const priceSource = g[`${key}_price_source`] || "none";
      const detectedPriceEntities = energy[`${key}_price_entity`] || [];
      const detectedStatic = energy[`${key}_static_price`];
      const hasDetectedStatic = typeof detectedStatic === "number";
      return `<div class="card ${tone}">
        <header>
          <h3>${esc(title)}</h3>
          <span class="sub">${esc(unit)}</span>
        </header>
        <div class="body">
          <div class="field">
            <label>Where the usage figure comes from</label>
            <div class="chips">
              <button class="chip" aria-pressed="${auto}"
                data-path="general.${key}_usage_source" data-set="energy">
                Energy dashboard
              </button>
              <button class="chip" aria-pressed="${!auto}"
                data-path="general.${key}_usage_source" data-set="manual">
                Pick it myself
              </button>
            </div>
          </div>

          ${
            auto && !energy.available
              ? `<div class="notice"><span>The Energy dashboard isn't set up, so there's
                 nothing to read. Configure it in Settings → Dashboards → Energy, or
                 switch to <b>Pick it myself</b>.</span></div>`
              : ""
          }
          ${
            auto && energy.available && !detectedList.length
              ? `<div class="notice"><span>The Energy dashboard has no ${esc(
                  title.toLowerCase()
                )} source, or it uses an external statistic the coordinator can't read
                 live. Switch to <b>Pick it myself</b> to choose a sensor.</span></div>`
              : ""
          }
          ${
            auto && detectedList.length
              ? `<div class="field">
                  <label>Detected in your Energy dashboard</label>
                  <div class="chips">${detectedList
                    .map(
                      (eid) => `<button class="chip"
                        aria-pressed="${g[`${key}_usage_entity`] === eid}"
                        data-path="general.${key}_usage_entity" data-set="${esc(eid)}">
                        <span>${esc(this._entityName(eid))}</span>
                        <span class="eid">${esc(eid)}</span>
                      </button>`
                    )
                    .join("")}</div>
                </div>`
              : ""
          }

          <div class="field">
            <label>Usage entity</label>
            <div class="help">${
              auto
                ? "Filled from the Energy dashboard. You can still override it."
                : "The meter the coordinator should read."
            }</div>
            ${this._entityInput(
              `general.${key}_usage_entity`,
              g[`${key}_usage_entity`],
              key === "gas" ? "sensor.gas_consumption" : "sensor.energy_consumption"
            )}
          </div>

          <div class="field">
            <label>Price</label>
            <div class="help">What this fuel costs, so the coordinator can compare
            money and not just usage. Skip it and it can still compare usage alone.</div>
            <div class="chips">
              <button class="chip" aria-pressed="${priceSource === "none"}"
                data-path="general.${key}_price_source" data-set="none">
                No price tracking
              </button>
              <button class="chip" aria-pressed="${priceSource === "entity"}"
                data-path="general.${key}_price_source" data-set="entity">
                Price entity
              </button>
              <button class="chip" aria-pressed="${priceSource === "static"}"
                data-path="general.${key}_price_source" data-set="static">
                Static price
              </button>
            </div>
          </div>

          ${
            priceSource === "entity"
              ? `${
                  detectedPriceEntities.length
                    ? `<div class="field">
                        <label>Detected in your Energy dashboard</label>
                        <div class="chips">${detectedPriceEntities
                          .map(
                            (eid) => `<button class="chip"
                              aria-pressed="${g[`${key}_price_entity`] === eid}"
                              data-path="general.${key}_price_entity" data-set="${esc(eid)}">
                              <span>${esc(this._entityName(eid))}</span>
                              <span class="eid">${esc(eid)}</span>
                            </button>`
                          )
                          .join("")}</div>
                      </div>`
                    : ""
                }
                <div class="field">
                  <label>Price entity</label>
                  <div class="help">A sensor that reports the current unit price.</div>
                  ${this._entityInput(
                    `general.${key}_price_entity`,
                    g[`${key}_price_entity`],
                    key === "gas" ? "sensor.gas_price" : "sensor.electricity_price"
                  )}
                </div>`
              : ""
          }

          ${
            priceSource === "static"
              ? `${
                  hasDetectedStatic
                    ? `<div class="notice"><span>Your Energy dashboard uses a static
                       price of <b>${esc(detectedStatic)} ${esc(priceUnit)}</b>.
                       <button class="btn tiny" data-path="general.${key}_static_price"
                         data-set="${esc(detectedStatic)}">Use this value</button></span></div>`
                    : ""
                }
                <div class="field">
                  <label>Static price (${esc(priceUnit)})</label>
                  <div class="help">A fixed price per unit — what you pay on a
                  fixed-rate contract, for example.</div>
                  <input type="number" step="0.00001" min="0"
                    data-path="general.${key}_static_price"
                    value="${esc(g[`${key}_static_price`] ?? "")}">
                </div>`
              : ""
          }
        </div>
      </div>`;
    };

    return `
      ${this._entityDatalist()}
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>Energy sources</h2>
        <p>What each fuel costs is the input to every decision the coordinator makes.
        Gas and electricity are read from your Energy dashboard where possible.</p>
      </div>

      ${fuelCard({
        key: "gas",
        title: "Gas",
        tone: "ember",
        unit: "boiler side",
        detected: energy.gas,
        priceUnit: "per m³",
      })}
      ${fuelCard({
        key: "electricity",
        title: "Electricity",
        tone: "frost",
        unit: "AC side",
        detected: energy.electricity,
        priceUnit: "per kWh",
      })}

      <div class="card">
        <header><h3>Outside temperature</h3><span class="sub">manual</span></header>
        <div class="body">
          <div class="notice"><span>There's no reliable way to detect this
          automatically yet, so pick the sensor you trust. If your AC reports an
          accurate outdoor reading, that's usually the best one.</span></div>
          <div class="field">
            <label>Outdoor temperature entity</label>
            ${this._entityInput(
              "general.outside_temp_entity",
              g.outside_temp_entity,
              "sensor.outside_temperature"
            )}
          </div>
        </div>
      </div>

      <div class="card">
        <header><h3>Defaults for every room</h3><span class="sub">inherited</span></header>
        <div class="body">
          <p class="help" style="margin-top:0">Rooms use these unless they set their own.</p>
          <div class="row">
            <div class="field">
              <label>Comfort band (°C)</label>
              <div class="help">How far the room may drift before anything reacts.</div>
              <input type="number" step="0.1" min="0" max="5"
                data-path="general.default_comfort_band"
                value="${esc(g.default_comfort_band ?? 0.4)}">
            </div>
            <div class="field">
              <label>Grace period (minutes)</label>
              <div class="help">Change the temperature this close to a scheduled
              switch and your change carries into it.</div>
              <input type="number" step="5" min="0"
                data-path="general.default_grace_minutes"
                value="${esc(g.default_grace_minutes ?? 120)}">
            </div>
            <div class="field">
              <label>Window override (minutes)</label>
              <div class="help">How long a manual "keep heating anyway" lasts while a
              window is open.</div>
              <input type="number" step="10" min="0"
                data-path="general.default_window_override_minutes"
                value="${esc(g.default_window_override_minutes ?? 120)}">
            </div>
          </div>
        </div>
      </div>`;
  }

  /* --------------------------------------------------------- rooms */

  _pageRooms() {
    const rooms = this.config.rooms || [];

    const head = `
      ${this._entityDatalist()}
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>Rooms</h2>
        <p>A room is whatever you treat as one space. Assign Home Assistant areas to
        it — one, several for an open-plan kitchen and living room, or none at all.</p>
      </div>`;

    if (!rooms.length) {
      return `${head}
        <div class="empty">
          <strong>No rooms yet</strong>
          <p>Add the first space you want to control. You can wire up its sensors
          straight after.</p>
          <button class="btn primary" data-act="add-room">Add a room</button>
        </div>`;
    }

    return `${head}
      ${rooms.map((r) => this._roomCard(r)).join("")}
      <button class="btn ghost" data-act="add-room" style="width:100%">+ Add a room</button>`;
  }

  _roomCard(room) {
    const open = this.openRoom === room.id;
    if (open) this._fetchSuggestions(room);

    const assigned = [
      room.thermostat_source === THERMOSTAT_SOURCE_VIRTUAL ? "virtual" : room.thermostat_entity,
      room.current_temp_entity,
      ...(room.window_entities || []),
      ...(room.radiator_entities || []),
    ].filter(Boolean).length + (room.ac_unit_ids || []).length;

    const areaNote = (room.areas || []).length
      ? `${room.areas.length} area${room.areas.length === 1 ? "" : "s"}`
      : "no areas";

    const roomStatus = this.status.rooms[room.id] || {};
    const needsManualRadiator = !!roomStatus.manual_radiator_needed;
    const manualIsSupplemental = roomStatus.manual_radiator_priority !== "primary";

    return `<div class="card">
      <button class="roomhead" data-toggle-room="${esc(room.id)}">
        <span class="rname">${esc(room.name || "Untitled room")}</span>
        <span class="rmeta">
          ${
            needsManualRadiator
              ? manualIsSupplemental
                ? `<span class="modetag" title="Optional extra heat — this room's smart radiators are already running">· extra radiator</span>`
                : `<span class="modetag boiler" title="Open this room's radiator by hand">⚠ open radiator</span>`
              : ""
          }
          <span class="modetag ${esc(room.mode)}">${esc(room.mode)}</span>
          <span>${esc(areaNote)}</span>
          <span>${assigned} linked</span>
          <span class="caret">${open ? "▾" : "▸"}</span>
        </span>
      </button>
      ${open ? `<div class="body">${this._roomBody(room)}</div>` : ""}
    </div>`;
  }

  _roomBody(room) {
    const sugg = this.suggestions[room.id];
    const basis = sugg?._basis;
    const found = sugg?._count ?? 0;

    return `
      <div class="row">
        <div class="field">
          <label>Room name</label>
          <input type="text" style="font-family:var(--sans);font-size:14px"
            data-room="${esc(room.id)}" data-field="name"
            value="${esc(room.name)}">
        </div>
        <div class="field">
          <label>Mode</label>
          <select data-room="${esc(room.id)}" data-field="mode" data-rerender="1">
            ${MODES.map(
              (m) =>
                `<option value="${m.id}" ${room.mode === m.id ? "selected" : ""}>
                  ${esc(m.label)}
                </option>`
            ).join("")}
          </select>
          <div class="help">${esc(MODES.find((m) => m.id === room.mode)?.hint || "")}</div>
        </div>
      </div>

      <div class="field">
        <label>Areas in this room</label>
        <div class="help">Optional. Assigning areas is how the coordinator knows
        which entities to suggest below.</div>
        <div class="chips">
          ${
            this.meta.areas.length
              ? this.meta.areas
                  .map(
                    (a) => `<button class="chip"
                      aria-pressed="${(room.areas || []).includes(a.area_id)}"
                      data-area="${esc(a.area_id)}" data-room="${esc(room.id)}">
                      ${esc(a.name)}
                    </button>`
                  )
                  .join("")
              : `<span class="help">No areas defined in Home Assistant.</span>`
          }
        </div>
      </div>

      <div class="notice">
        <span>${
          basis === "areas"
            ? `Suggestions come from the <b>${found}</b> entities in the assigned areas.`
            : basis === "name"
            ? `No areas assigned, so suggestions come from the <b>${found}</b> entities
               whose name or ID mentions “${esc(room.name)}”.`
            : `Looking for entities that belong to this room…`
        }</span>
      </div>

      <div class="slot">
        <div class="slothead"><strong>Thermostat</strong>
          <span class="tag">what the person asks for</span></div>
        <div class="help">The dial or input where someone sets the temperature they
        want — your ESP32 display, an input_number, a climate entity, or one
        CozyNomics generates for you if this room doesn't have one yet.</div>
        <div class="chips">
          <button class="chip"
            aria-pressed="${(room.thermostat_source || THERMOSTAT_SOURCE_EXISTING) === THERMOSTAT_SOURCE_EXISTING}"
            data-path="rooms.${room.id}.thermostat_source" data-set="${THERMOSTAT_SOURCE_EXISTING}">
            Use an existing entity
          </button>
          <button class="chip" aria-pressed="${room.thermostat_source === THERMOSTAT_SOURCE_VIRTUAL}"
            data-path="rooms.${room.id}.thermostat_source" data-set="${THERMOSTAT_SOURCE_VIRTUAL}">
            Generate a virtual thermostat
          </button>
        </div>
        ${
          room.thermostat_source === THERMOSTAT_SOURCE_VIRTUAL
            ? `<div class="notice"><span>CozyNomics will create
                <span style="font-family:var(--mono)">${esc(
                  virtualThermostatEntityId(room.id)
                )}</span> — a climate entity you can put on a dashboard or
                expose to HomeKit via the HomeKit Bridge or Homebridge. It
                heats and cools through whatever radiators and AC units are
                wired below; nothing drives them yet, this just gives the
                room a thermostat to control. Save to create it.</span></div>`
            : `${this._entityInput(`rooms.${room.id}.thermostat_entity`, room.thermostat_entity, "number.living_setpoint")}
               ${this._suggestChips(room, "thermostat", "thermostat_entity")}`
        }
      </div>

      <div class="slot">
        <div class="slothead"><strong>Current temperature</strong>
          <span class="tag">what the room actually is</span></div>
        ${this._entityInput(`rooms.${room.id}.current_temp_entity`, room.current_temp_entity, "sensor.living_temperature")}
        ${this._suggestChips(room, "current_temp", "current_temp_entity")}
      </div>

      <div class="slot">
        <div class="slothead"><strong>Windows</strong>
          <span class="tag">optional</span></div>
        <div class="help">Open a window and this room pauses, with an override on the
        thermostat display. Rooms without a window sensor simply never pause.</div>
        ${this._multiEntityField(room, "window_entities", "binary_sensor.living_room_window", {
          role: "window",
        })}
      </div>

      <div class="slot">
        <div class="slothead"><strong>Radiators</strong>
          <span class="tag">boiler side</span></div>
        <div class="help">Smart radiators/TRVs CozyNomics can turn on and off directly.
        Leave empty if this room has none of those — an AC-only room is a perfectly
        valid setup.</div>
        ${this._multiEntityField(room, "radiator_entities", "climate.living_room_radiator", {
          role: "radiator",
        })}
        <div class="chips" style="margin-top:8px">
          <button class="chip" aria-pressed="${!!room.manual_radiator}"
            data-boolpath="rooms.${room.id}.manual_radiator">
            ${
              (room.radiator_entities || []).length
                ? "This room also has a plain, non-smart radiator"
                : "This room has a radiator, but it isn't smart — I'll open/close it by hand"
            }
          </button>
        </div>
        ${
          room.manual_radiator
            ? `<div class="help">No entity needed for this one. When the boiler is heating this
              room, CozyNomics will tell you to open it — on the Dashboard and in the Logbook —
              since it can't do that for you.${
                (room.radiator_entities || []).length
                  ? " Since this room already has smart radiators doing the main work, that'll show up as a lower-priority, optional suggestion rather than something urgent."
                  : ""
              }</div>`
            : ""
        }
      </div>

      <div class="slot">
        <div class="slothead"><strong>AC units</strong>
          <span class="tag">electricity side</span></div>
        ${this._roomAcPicker(room)}
      </div>

      <div class="slot">
        <div class="slothead"><strong>Overrides</strong>
          <span class="tag">blank inherits the default</span></div>
        <div class="row">
          <div class="field">
            <label>Comfort band (°C)</label>
            <input type="number" step="0.1" min="0" max="5"
              placeholder="${esc(this.config.general?.default_comfort_band ?? 0.4)}"
              data-room="${esc(room.id)}" data-field="comfort_band"
              value="${room.comfort_band ?? ""}">
          </div>
          <div class="field">
            <label>Window override (minutes)</label>
            <input type="number" step="10" min="0"
              placeholder="${esc(this.config.general?.default_window_override_minutes ?? 120)}"
              data-room="${esc(room.id)}" data-field="window_override_minutes"
              value="${room.window_override_minutes ?? ""}">
          </div>
        </div>
      </div>

      <div style="display:flex;justify-content:space-between;align-items:center;
                  padding-top:14px;border-top:1px dashed var(--rule)">
        <button class="btn tiny" data-nav="schedule">Edit this room's schedule</button>
        <button class="btn danger tiny" data-act="remove-room" data-room="${esc(room.id)}">
          Remove room
        </button>
      </div>`;
  }

  _roomAcPicker(room) {
    const units = this.config.ac_units || [];
    if (!units.length) {
      return `<div class="help">No AC units defined yet.
        <button class="btn tiny" data-nav="ac" style="margin-left:6px">Add one</button></div>`;
    }
    const taken = new Map();
    (this.config.rooms || []).forEach((r) => {
      if (r.id === room.id) return;
      (r.ac_unit_ids || []).forEach((id) => taken.set(id, r.name));
    });

    return `<div class="chips">
      ${units
        .map((u) => {
          const on = (room.ac_unit_ids || []).includes(u.id);
          const other = taken.get(u.id);
          const group = this._groupFor(u.group_id);
          const groupLabel = group && !group.implicit ? group.name : "own outdoor unit";
          return `<button class="chip" aria-pressed="${on}"
            data-acunit="${esc(u.id)}" data-room="${esc(room.id)}"
            ${other ? `title="Also assigned to ${esc(other)}"` : ""}>
            <span>${esc(u.name)}</span>
            <span class="eid">${esc(groupLabel)}</span>
          </button>`;
        })
        .join("")}
    </div>`;
  }

  /* ------------------------------------------------- AC units & groups */

  _pageAc() {
    const units = this.config.ac_units || [];
    const groups = this._explicitGroups();

    return `
      ${this._entityDatalist()}
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>AC units</h2>
        <p>Each indoor unit is its own object here, so power metering and, later,
        measured efficiency can hang off it. Group units that share an outdoor
        compressor — grouped units can't heat and cool at the same time.</p>
      </div>

      <div class="card frost">
        <header>
          <h3>Compressor groups</h3>
          <span class="sub">${groups.length} defined</span>
        </header>
        <div class="body">
          <p class="help" style="margin-top:0">Only group units that physically share
          an outdoor unit. Units left ungrouped are treated as fully independent —
          each gets its own outdoor unit settings on its own card below.</p>
          ${
            groups.length
              ? `<table class="ledger">
                  <thead><tr>
                    <th style="width:26%">Group</th>
                    <th>Outdoor unit power sensor</th>
                    <th style="width:18%">Can</th>
                    <th style="width:1%">Units</th>
                    <th style="width:1%"></th>
                  </tr></thead>
                  <tbody>
                  ${groups
                    .map(
                      (g) => `<tr>
                      <td><input type="text" style="font-family:var(--sans);font-size:14px"
                        data-group="${esc(g.id)}" data-field="name" value="${esc(g.name)}"></td>
                      <td><input type="text" list="cn-entities" spellcheck="false"
                        placeholder="sensor.outdoor_unit_power"
                        data-group="${esc(g.id)}" data-field="power_entity"
                        value="${esc(g.power_entity || "")}"></td>
                      <td>${this._compressorCapabilityChips(g)}</td>
                      <td class="num">${this._roomsUsingGroup(g.id)}</td>
                      <td><button class="btn danger tiny" data-act="remove-group"
                        data-group="${esc(g.id)}">Remove</button></td>
                    </tr>`
                    )
                    .join("")}
                  </tbody></table>`
              : `<div class="help">No groups yet. If every AC unit has its own outdoor
                 unit, you don't need any.</div>`
          }
          <button class="btn ghost" data-act="add-group" style="width:100%;margin-top:14px">
            + Add a compressor group
          </button>
        </div>
      </div>

      ${
        units.length
          ? units.map((u) => this._acUnitCard(u)).join("")
          : `<div class="empty">
              <strong>No AC units yet</strong>
              <p>If your home is radiators-only, you can skip this entirely — the
              coordinator still works, it just won't have anything to compare against.</p>
              <button class="btn primary" data-act="add-ac">Add an AC unit</button>
            </div>`
      }
      ${
        units.length
          ? `<button class="btn ghost" data-act="add-ac" style="width:100%">+ Add an AC unit</button>`
          : ""
      }`;
  }

  _acUnitCard(unit) {
    const groups = this._explicitGroups();
    const group = this._groupFor(unit.group_id);
    const isShared = !!(group && !group.implicit);
    const inRoom = (this.config.rooms || []).find((r) =>
      (r.ac_unit_ids || []).includes(unit.id)
    );

    return `<div class="card frost">
      <header>
        <h3>${esc(unit.name || "Untitled unit")}</h3>
        <span class="sub">${esc(inRoom ? inRoom.name : "not assigned to a room")}</span>
        <button class="btn danger tiny" data-act="remove-ac" data-ac="${esc(unit.id)}">Remove</button>
      </header>
      <div class="body">
        <div class="row">
          <div class="field">
            <label>Name</label>
            <input type="text" style="font-family:var(--sans);font-size:14px"
              data-ac="${esc(unit.id)}" data-field="name" value="${esc(unit.name)}">
          </div>
          <div class="field">
            <label>Compressor group</label>
            <select data-ac="${esc(unit.id)}" data-field="group_id" data-rerender="1">
              <option value="" ${isShared ? "" : "selected"}>Independent — own outdoor unit</option>
              ${groups
                .map(
                  (g) =>
                    `<option value="${esc(g.id)}" ${
                      unit.group_id === g.id ? "selected" : ""
                    }>${esc(g.name)}</option>`
                )
                .join("")}
            </select>
          </div>
        </div>
        <div class="row">
          <div class="field">
            <label>Climate entity</label>
            <div class="help">The indoor unit as Home Assistant sees it.</div>
            <input type="text" list="cn-entities" spellcheck="false"
              placeholder="climate.living_room_ac"
              data-ac="${esc(unit.id)}" data-field="climate_entity"
              value="${esc(unit.climate_entity || "")}">
          </div>
          <div class="field">
            <label>Power sensor</label>
            <div class="help">What this unit draws. Used to learn its real efficiency.</div>
            <input type="text" list="cn-entities" spellcheck="false"
              placeholder="sensor.living_room_ac_power"
              data-ac="${esc(unit.id)}" data-field="power_entity"
              value="${esc(unit.power_entity || "")}">
          </div>
        </div>
        ${
          isShared
            ? `<div class="help">Outdoor unit power sensor and heat/cool capability
               are set once for the whole <strong>${esc(group.name)}</strong>
               compressor group, above.</div>`
            : this._compressorFields(group)
        }
      </div>
    </div>`;
  }

  // The outdoor-unit settings (power sensor + heat/cool capability) for an
  // independent unit's own private compressor group. Shares its markup and
  // data-* wiring with the shared-group table above — same fields, same
  // handlers, just laid out for a single unit's card instead of a table row.
  _compressorFields(group) {
    if (!group) return "";
    return `<div class="row">
      <div class="field">
        <label>Outdoor unit power sensor</label>
        <div class="help">What the compressor itself draws.</div>
        <input type="text" list="cn-entities" spellcheck="false"
          placeholder="sensor.outdoor_unit_power"
          data-group="${esc(group.id)}" data-field="power_entity"
          value="${esc(group.power_entity || "")}">
      </div>
      <div class="field">
        <label>This compressor can</label>
        ${this._compressorCapabilityChips(group)}
      </div>
    </div>`;
  }

  /* ---------------------------------------------------------- boiler */

  /** What optional telemetry is worth asking for, per protocol. A "generic"
   *  on/off boiler has none — CozyNomics can still drive it through the
   *  control entity alone. */
  _boilerTelemetryFields(protocol) {
    if (protocol !== "opentherm") return [];
    return [
      {
        field: "flame_entity",
        role: "boiler_flame",
        label: "Flame / burner status",
        placeholder: "binary_sensor.boiler_flame",
        help: "Whether the burner is actively firing right now.",
      },
      {
        field: "water_temp_entity",
        role: "boiler_water_temp",
        label: "Flow (water) temperature",
        placeholder: "sensor.boiler_water_temperature",
        help: "The water temperature leaving the boiler.",
      },
      {
        field: "return_temp_entity",
        role: "boiler_return_temp",
        label: "Return temperature",
        placeholder: "sensor.boiler_return_temperature",
        help: "The water temperature coming back from the radiators.",
      },
      {
        field: "modulation_entity",
        role: "boiler_modulation",
        label: "Modulation",
        placeholder: "sensor.boiler_modulation",
        help: "How hard the burner is working, as a percentage.",
      },
      {
        field: "dhw_entity",
        role: "boiler_dhw",
        label: "Domestic hot water",
        placeholder: "water_heater.boiler_dhw",
        help: "Optional — only if the boiler also handles hot water.",
      },
    ];
  }

  /** Quick-fill chips from the house-wide boiler suggestions. Reuses the
   *  same data-path/data-set wiring as every other chip-set field. */
  _boilerSuggestChips(role, path) {
    const bucket = (this.boilerSuggestions || {})[role];
    if (!bucket || !bucket.length) return "";
    const field = path.split(".")[1];
    const current = (this.config.boiler || {})[field];
    const chips = bucket
      .slice(0, 6)
      .map(
        (s) => `<button class="chip ${current === s.entity_id ? "assigned" : ""}"
          data-path="${esc(path)}" data-set="${esc(s.entity_id)}" title="${esc(s.reason)}">
          <span>${esc(s.name)}</span>
          <span class="eid">${esc(s.entity_id)}</span>
        </button>`
      )
      .join("");
    return `<div class="suggestline"><span>Suggested</span><div class="chips">${chips}</div></div>`;
  }

  _pageBoiler() {
    const b = this.config.boiler || (this.config.boiler = {});
    const enabled = !!b.enabled;
    const protocol = b.protocol || "opentherm";
    if (enabled) this._fetchBoilerSuggestions();

    const telemetry = this._boilerTelemetryFields(protocol);

    return `
      ${this._entityDatalist()}
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>Boiler</h2>
        <p>The boiler and its radiators are one shared piece of equipment for the
        whole house — unlike AC units there's nothing to group, just how CozyNomics
        talks to it. Radiator-less, AC-only homes can leave this off.</p>
      </div>

      <div class="card ember">
        <header><h3>This home</h3></header>
        <div class="body">
          <div class="chips">
            <button class="chip" aria-pressed="${enabled}" data-boolpath="boiler.enabled">
              This home has a boiler
            </button>
          </div>
        </div>
      </div>

      ${
        !enabled
          ? `<div class="empty">
              <strong>No boiler configured</strong>
              <p>Rooms can still list their own radiators for later — without a
              boiler wired up here, though, nothing will be able to drive them.</p>
            </div>`
          : `<div class="card ember">
              <header>
                <h3>${esc(b.name || "Boiler")}</h3>
                <span class="sub">${esc(protocol)}</span>
              </header>
              <div class="body">
                <div class="row">
                  <div class="field">
                    <label>Name</label>
                    <input type="text" style="font-family:var(--sans);font-size:14px"
                      data-path="boiler.name" value="${esc(b.name || "")}" placeholder="Boiler">
                  </div>
                  <div class="field">
                    <label>Protocol</label>
                    <div class="help">How CozyNomics talks to it. A new protocol slots
                    in here without changing anything else.</div>
                    <div class="chips">
                      ${BOILER_PROTOCOLS.map(
                        (p) => `<button class="chip" aria-pressed="${protocol === p.id}"
                          data-path="boiler.protocol" data-set="${p.id}" title="${esc(p.hint)}">
                          ${esc(p.label)}
                        </button>`
                      ).join("")}
                    </div>
                  </div>
                </div>

                <div class="field">
                  <label>Control entity</label>
                  <div class="help">The single point CozyNomics turns heat on/off and
                  sends a setpoint through — an OpenTherm Gateway or Plugwise Emma/Anna
                  climate entity in external-control mode, for example.</div>
                  ${this._entityInput("boiler.climate_entity", b.climate_entity, "climate.boiler")}
                  ${this._boilerSuggestChips("boiler_climate", "boiler.climate_entity")}
                </div>

                ${
                  telemetry.length
                    ? `<div class="slot">
                        <div class="slothead"><strong>Telemetry</strong>
                          <span class="tag">optional</span></div>
                        ${telemetry
                          .map((f) => {
                            const path = `boiler.${f.field}`;
                            return `<div class="field">
                                <label>${esc(f.label)}</label>
                                <div class="help">${esc(f.help)}</div>
                                ${this._entityInput(path, b[f.field], f.placeholder)}
                                ${this._boilerSuggestChips(f.role, path)}
                              </div>`;
                          })
                          .join("")}
                      </div>`
                    : `<div class="help">Generic boilers don't expose extra telemetry —
                       CozyNomics can still turn it on and off through the control
                       entity above.</div>`
                }
              </div>
            </div>`
      }`;
  }

  /* ------------------------------------------------------- schedule */

  _pageSchedule() {
    const rooms = this.config.rooms || [];
    return `
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>Schedule</h2>
        <p>Set the temperature you want at each point in the day. Rooms follow the
        house schedule until you give them one of their own.</p>
      </div>

      <div class="card ember">
        <header><h3>House schedule</h3>
          <span class="sub">${(this.config.global_schedule || []).length} time slots</span>
        </header>
        <div class="body">
          ${this._slotTable(this.config.global_schedule || [], { scope: "global" })}
        </div>
      </div>

      ${
        rooms.length
          ? rooms.map((r) => this._roomScheduleCard(r)).join("")
          : `<div class="empty"><strong>No rooms to schedule</strong>
             <p>Add a room first, then it can either follow the house schedule or
             run its own.</p>
             <button class="btn primary" data-nav="rooms">Go to rooms</button></div>`
      }`;
  }

  _roomScheduleCard(room) {
    const useGlobal = room.use_global_schedule !== false;
    return `<div class="card">
      <header>
        <h3>${esc(room.name)}</h3>
        <span class="sub">${useGlobal ? "follows the house schedule" : `${(room.schedule || []).length} own slots`}</span>
      </header>
      <div class="body">
        <div class="chips" style="margin-bottom:${useGlobal ? "0" : "14px"}">
          <button class="chip" aria-pressed="${useGlobal}"
            data-schedmode="global" data-room="${esc(room.id)}">Follow the house schedule</button>
          <button class="chip" aria-pressed="${!useGlobal}"
            data-schedmode="own" data-room="${esc(room.id)}">Set its own times</button>
        </div>
        ${useGlobal ? "" : this._slotTable(room.schedule || [], { scope: room.id })}
      </div>
    </div>`;
  }

  _slotTable(slots, { scope }) {
    const isGlobal = scope === "global";
    const room = isGlobal ? null : (this.config.rooms || []).find((r) => r.id === scope);
    const hasOffSlot = slots.some((s) => s.mode === "off");
    const globalMinTemp = this.config.general?.default_min_temp;
    const effectiveMinTemp = isGlobal ? globalMinTemp : (room?.min_temp ?? globalMinTemp);

    const rows = slots
      .map(
        (s) => `<tr>
          <td class="num"><input type="time" data-slot="${esc(s.id)}" data-scope="${esc(scope)}"
            data-field="start" value="${esc(s.start)}"></td>
          <td class="num">${
            s.mode === "off"
              ? `<input type="number" value="${effectiveMinTemp != null ? esc(effectiveMinTemp) : ""}"
                  disabled title="Minimum temp while off — this slot's own target
                  stays saved but is ignored while off" style="opacity:0.5">`
              : `<input type="number" step="0.5" min="5" max="35"
                  data-slot="${esc(s.id)}" data-scope="${esc(scope)}" data-field="temp"
                  value="${esc(s.temp)}">`
          }</td>
          <td><div class="daybar">
            ${DAYS.map(
              (d) => `<button class="daybtn" aria-pressed="${(s.days || []).includes(d)}"
                data-day="${d}" data-slot="${esc(s.id)}" data-scope="${esc(scope)}"
                title="${esc(d)}">${DAY_LABEL[d]}</button>`
            ).join("")}
          </div></td>
          <td><select data-slot="${esc(s.id)}" data-scope="${esc(scope)}" data-field="mode"
              data-rerender="1">
            ${SLOT_MODES.map(
              (m) => `<option value="${m.id}" ${(s.mode || "auto") === m.id ? "selected" : ""}>
                ${m.label}</option>`
            ).join("")}
          </select></td>
          <td class="num"><input type="number" step="5" min="0"
            placeholder="${esc(this.config.general?.default_grace_minutes ?? 120)}"
            data-slot="${esc(s.id)}" data-scope="${esc(scope)}" data-field="grace_minutes"
            value="${s.grace_minutes ?? ""}" style="width:74px"></td>
          <td><button class="btn danger tiny" data-act="remove-slot"
            data-slot="${esc(s.id)}" data-scope="${esc(scope)}">Remove</button></td>
        </tr>`
      )
      .join("");

    return `
      ${
        hasOffSlot
          ? `<div class="field" style="max-width:240px">
              <label>Min temp while off (°C)</label>
              <div class="help">Keeps the ${isGlobal ? "home" : "room"} from dropping
              below this even in an "off" slot — protects pipes and avoids an
              expensive reheat. Leave blank for no floor.</div>
              ${
                isGlobal
                  ? `<input type="number" step="0.5" min="0" max="15"
                      placeholder="5" data-path="general.default_min_temp"
                      value="${esc(globalMinTemp ?? "")}">`
                  : `<input type="number" step="0.5" min="0" max="15"
                      placeholder="${globalMinTemp != null ? esc(globalMinTemp) : "none"}"
                      data-room="${esc(scope)}" data-field="min_temp"
                      value="${esc(room?.min_temp ?? "")}">`
              }
            </div>`
          : ""
      }
      ${
        slots.length
          ? `<table class="ledger">
              <thead><tr>
                <th>From</th><th>Target °C</th><th>Days</th><th>Mode</th>
                <th title="Blank uses the default">Grace</th><th></th>
              </tr></thead>
              <tbody>${rows}</tbody>
            </table>`
          : `<div class="help">No time slots yet. Without any, the temperature just
             stays wherever it was last set.</div>`
      }
      <button class="btn ghost" data-act="add-slot" data-scope="${esc(scope)}"
        style="width:100%;margin-top:14px">+ Add a time slot</button>`;
  }

  /* ------------------------------------------------------- notifications */

  _pageNotifications() {
    const persons = this.meta.persons || [];
    const rules = this.config.notification_rules || [];
    const ruleFor = (personId, eventId) =>
      rules.find((r) => r.person_entity_id === personId && r.event_type === eventId);

    const rows = persons
      .map((p) => {
        const cells = NOTIFICATION_EVENT_TYPES.map((evt) => {
          const rule = ruleFor(p.entity_id, evt.id);
          const on = !!(rule && rule.enabled !== false);
          return `<td style="width:1%;text-align:center">
            <button class="chip ${on ? "assigned" : ""}" aria-pressed="${on}"
              data-notify-person="${esc(p.entity_id)}" data-notify-event="${esc(evt.id)}"
              title="${esc(evt.hint)}">${esc(evt.label)}</button>
          </td>`;
        }).join("");
        return `<tr>
          <td><strong style="font-weight:600">${esc(p.name)}</strong>
            ${
              !p.has_user_id
                ? `<div class="help" style="margin:0">No Home Assistant user linked — always falls back to an in-app notification</div>`
                : ""
            }
          </td>
          ${cells}
        </tr>`;
      })
      .join("");

    return `
      <div class="pagehead">
        <div class="eyebrow">Settings</div>
        <h2>Notifications</h2>
        <p>Pick who hears about what. A person needs the Home Assistant mobile app
        installed and signed in to get a push notification — anyone without one still
        gets an in-app notification instead, so nothing opted into is ever silently
        lost.</p>
      </div>

      <div class="card">
        <header><h3>People</h3><span class="sub">${persons.length}</span></header>
        <div class="body">
          ${
            persons.length
              ? `<table class="ledger">
                  <thead><tr>
                    <th>Person</th>
                    ${NOTIFICATION_EVENT_TYPES.map((e) => `<th>${esc(e.label)}</th>`).join("")}
                  </tr></thead>
                  <tbody>${rows}</tbody>
                </table>`
              : `<div class="empty">
                  <strong>No people found</strong>
                  <p>Add a Person under Home Assistant's own Settings → People first,
                  then come back here to choose what they get notified about.</p>
                </div>`
          }
        </div>
      </div>`;
  }

  /* ------------------------------------------------------- mutation */

  _setPath(path, value) {
    const parts = path.split(".");
    if (parts[0] === "general") {
      (this.config.general || (this.config.general = {}))[parts[1]] = value;
      return;
    }
    if (parts[0] === "boiler") {
      (this.config.boiler || (this.config.boiler = {}))[parts[1]] = value;
      return;
    }
    if (parts[0] === "rooms") {
      const room = (this.config.rooms || []).find((r) => r.id === parts[1]);
      if (room) room[parts[2]] = value;
    }
  }

  _slotList(scope) {
    if (scope === "global") {
      return this.config.global_schedule || (this.config.global_schedule = []);
    }
    const room = (this.config.rooms || []).find((r) => r.id === scope);
    if (!room) return [];
    return room.schedule || (room.schedule = []);
  }

  _toggleInList(list, value) {
    const i = list.indexOf(value);
    if (i === -1) list.push(value);
    else list.splice(i, 1);
  }

  /* ------------------------------------------------------- listeners */

  _onInput(e) {
    const el = e.target;
    if (!el || !el.dataset) return;
    const d = el.dataset;
    const raw = el.value;
    const num = () => (raw === "" ? null : Number(raw));

    // General / room entity fields addressed by dotted path
    if (d.path && el.tagName === "INPUT") {
      const numeric = el.type === "number";
      this._setPath(d.path, numeric ? num() : raw.trim() || null);
      this._touch();
      return;
    }

    // A row inside a room's multi-entity field (windows, radiators, ...) —
    // editing an already-committed entry in place.
    if (d.room && d.entlist !== undefined && d.index !== undefined) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      const list = room[d.entlist] || (room[d.entlist] = []);
      list[Number(d.index)] = raw.trim();
      this._touch();
      return;
    }

    // The trailing "staging" input of a multi-entity field — not saved
    // until Add is clicked, so this only updates the draft, not the config.
    if (d.draft !== undefined && d.room) {
      this._draft[`${d.room}:${d.draft}`] = raw;
      return;
    }

    // Room field
    if (d.room && d.field) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      room[d.field] = el.type === "number" ? num() : raw;
      this._touch(d.rerender === "1");
      return;
    }

    // AC unit field
    if (d.ac && d.field) {
      const unit = this._acUnit(d.ac);
      if (!unit) return;
      if (d.field === "group_id") {
        this._setUnitGroup(unit, raw.trim() || null);
      } else {
        unit[d.field] = raw.trim() || "";
      }
      this._touch(d.rerender === "1");
      return;
    }

    // Compressor group field
    if (d.group && d.field) {
      const group = (this.config.compressor_groups || []).find((g) => g.id === d.group);
      if (!group) return;
      group[d.field] = raw.trim() || null;
      this._touch();
      return;
    }

    // Schedule slot field
    if (d.slot && d.field) {
      const slot = this._slotList(d.scope).find((s) => s.id === d.slot);
      if (!slot) return;
      slot[d.field] = el.type === "number" ? num() : raw;
      this._touch(d.rerender === "1");
    }
  }

  _onClick(e) {
    const btn = e.target.closest("button");
    if (!btn) return;
    const d = btn.dataset;

    // ---- navigation
    if (d.nav) {
      this.view = d.nav;
      this.render();
      this.shadowRoot.querySelector(".pane")?.scrollTo(0, 0);
      return;
    }

    // ---- save bar
    if (d.act === "save") return void this._save();
    if (d.act === "discard") return void this._discard();

    // ---- chip that sets a fixed value
    if (d.path && d.set !== undefined) {
      this._setPath(d.path, d.set || null);
      this._touch(true);
      return;
    }

    // ---- chip that flips a boolean at a dotted path (e.g. "boiler.enabled"
    // or "rooms.<id>.manual_radiator")
    if (d.boolpath) {
      const parts = d.boolpath.split(".");
      if (parts[0] === "boiler") {
        const b = this.config.boiler || (this.config.boiler = {});
        b[parts[1]] = b[parts[1]] !== true;
      } else if (parts[0] === "rooms") {
        const room = (this.config.rooms || []).find((r) => r.id === parts[1]);
        if (room) room[parts[2]] = room[parts[2]] !== true;
      }
      this._touch(true);
      return;
    }

    // ---- notification preferences: person x event-type toggle matrix
    if (d.notifyPerson && d.notifyEvent) {
      const rules = this.config.notification_rules || (this.config.notification_rules = []);
      const existing = rules.find(
        (r) => r.person_entity_id === d.notifyPerson && r.event_type === d.notifyEvent
      );
      if (existing) {
        existing.enabled = existing.enabled !== true;
      } else {
        rules.push({
          id: uid("notif"),
          person_entity_id: d.notifyPerson,
          event_type: d.notifyEvent,
          enabled: true,
        });
      }
      this._touch(true);
      return;
    }

    // ---- rooms
    if (d.toggleRoom) {
      this.openRoom = this.openRoom === d.toggleRoom ? null : d.toggleRoom;
      this.render();
      return;
    }
    if (d.act === "add-room") {
      const room = {
        id: uid("room"),
        name: `Room ${(this.config.rooms || []).length + 1}`,
        areas: [],
        mode: "auto",
        thermostat_source: THERMOSTAT_SOURCE_EXISTING,
        thermostat_entity: null,
        current_temp_entity: null,
        window_entities: [],
        radiator_entities: [],
        manual_radiator: false,
        ac_unit_ids: [],
        comfort_band: null,
        window_override_minutes: null,
        use_global_schedule: true,
        schedule: [],
      };
      (this.config.rooms || (this.config.rooms = [])).push(room);
      this.openRoom = room.id;
      this.view = "rooms";
      this._touch(true);
      return;
    }
    if (d.act === "remove-room") {
      this.config.rooms = (this.config.rooms || []).filter((r) => r.id !== d.room);
      if (this.openRoom === d.room) this.openRoom = null;
      this._touch(true);
      return;
    }
    if (d.area && d.room) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      this._toggleInList((room.areas ||= []), d.area);
      delete this._pendingSuggest[room.id]; // area change invalidates suggestions
      this._touch(true);
      return;
    }

    // ---- quick-fill chip for a single-value field (thermostat, current temp)
    if (d.fill && d.room) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      room[d.fill] = room[d.fill] === d.value ? null : d.value;
      this._touch(true);
      return;
    }

    // ---- quick-fill chip for a multi-entity field: stage into the trailing
    // "add" row rather than committing straight away.
    if (d.draftfill && d.room) {
      this._draft[`${d.room}:${d.draftfill}`] = d.value;
      this._touch(true);
      return;
    }

    // ---- multi-entity field row management
    if (d.act === "add-entity-row" && d.room && d.entlist) {
      const key = `${d.room}:${d.entlist}`;
      const value = (this._draft[key] || "").trim();
      if (value) {
        const room = (this.config.rooms || []).find((r) => r.id === d.room);
        if (room) {
          const list = room[d.entlist] || (room[d.entlist] = []);
          if (!list.includes(value)) list.push(value);
        }
        delete this._draft[key];
        this._touch(true);
      }
      return;
    }
    if (d.act === "remove-entity-row" && d.room && d.entlist !== undefined) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      const list = room[d.entlist] || [];
      list.splice(Number(d.index), 1);
      this._touch(true);
      return;
    }

    if (d.acunit && d.room) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      this._toggleInList((room.ac_unit_ids ||= []), d.acunit);
      this._touch(true);
      return;
    }

    // ---- AC units and groups
    if (d.act === "add-ac") {
      const unit = {
        id: uid("ac"),
        name: `AC ${(this.config.ac_units || []).length + 1}`,
        climate_entity: null,
        power_entity: null,
        group_id: null,
      };
      unit.group_id = this._ensureImplicitGroup(unit).id;
      (this.config.ac_units || (this.config.ac_units = [])).push(unit);
      this.view = "ac";
      this._touch(true);
      return;
    }
    if (d.act === "remove-ac") {
      const unit = this._acUnit(d.ac);
      if (unit) this._dropImplicitGroup(unit);
      this.config.ac_units = (this.config.ac_units || []).filter((u) => u.id !== d.ac);
      (this.config.rooms || []).forEach((r) => {
        r.ac_unit_ids = (r.ac_unit_ids || []).filter((id) => id !== d.ac);
      });
      this._touch(true);
      return;
    }
    if (d.grouptoggle && d.group) {
      const group = this._groupFor(d.group);
      if (!group) return;
      group[d.grouptoggle] = group[d.grouptoggle] === false;
      this._touch(true);
      return;
    }
    if (d.act === "add-group") {
      (this.config.compressor_groups || (this.config.compressor_groups = [])).push({
        id: uid("grp"),
        name: `Group ${String.fromCharCode(65 + this._explicitGroups().length)}`,
        power_entity: null,
        notes: "",
        can_heat: true,
        can_cool: true,
        implicit: false,
      });
      this._touch(true);
      return;
    }
    if (d.act === "remove-group") {
      this.config.compressor_groups = (this.config.compressor_groups || []).filter(
        (g) => g.id !== d.group
      );
      (this.config.ac_units || []).forEach((u) => {
        if (u.group_id === d.group) u.group_id = this._ensureImplicitGroup(u).id;
      });
      this._touch(true);
      return;
    }

    // ---- schedule
    if (d.schedmode && d.room) {
      const room = (this.config.rooms || []).find((r) => r.id === d.room);
      if (!room) return;
      room.use_global_schedule = d.schedmode === "global";
      // Seed a room schedule from the house one so nobody starts from nothing.
      if (!room.use_global_schedule && !(room.schedule || []).length) {
        room.schedule = clone(this.config.global_schedule || []).map((s) => ({
          ...s,
          id: uid("slot"),
        }));
      }
      this._touch(true);
      return;
    }
    if (d.act === "add-slot") {
      const list = this._slotList(d.scope);
      list.push({
        id: uid("slot"),
        start: list.length ? "18:00" : "07:00",
        temp: 20,
        days: [...DAYS],
        mode: "auto",
        grace_minutes: null,
      });
      this._touch(true);
      return;
    }
    if (d.act === "remove-slot") {
      const list = this._slotList(d.scope);
      const i = list.findIndex((s) => s.id === d.slot);
      if (i > -1) list.splice(i, 1);
      this._touch(true);
      return;
    }
    if (d.day && d.slot) {
      const slot = this._slotList(d.scope).find((s) => s.id === d.slot);
      if (!slot) return;
      this._toggleInList((slot.days ||= []), d.day);
      this._touch(true);
    }
  }
}

customElements.define("cn-panel", CnPanel);
