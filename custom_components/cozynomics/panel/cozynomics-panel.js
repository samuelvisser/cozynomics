/**
 * CozyNomics: the overview page in the sidebar.
 *
 * Cost comes first, since saving money on heat is what CozyNomics is for:
 * what AC heat costs next to gas heat, what the coming day will cost, what
 * the last days cost, and how much of that is measured. Then the rooms and
 * the house.
 *
 * An overview, not a settings editor: settings live in Home Assistant's own
 * dialogs (Settings > Devices & services > CozyNomics), and every "Edit"
 * here links there. The data comes from one websocket subscription
 * (cozynomics/overview/subscribe) that pushes a fresh overview after every
 * decision cycle. Plain web component, no build step.
 */

const INTEGRATION_PATH = "/config/integrations/integration/cozynomics";

// The AC's heat cost as a share of gas heat, in the terms the preferences
// use: how much more gas heat costs than AC heat (cost.cost_comparison).
function costComparison(ratio) {
  if (ratio === null || ratio === undefined || ratio <= 0) return "";
  const premium = Math.round((1 / ratio - 1) * 100);
  if (premium === 0) return "Gas heat and AC heat cost the same";
  if (premium > 0) return `Gas heat costs ${premium}% more than AC heat`;
  return `AC heat costs ${Math.round((ratio - 1) * 100)}% more than gas heat`;
}

const MODE_LABELS = { auto: "Auto", ac: "AC only", boiler: "Radiator only", off: "Off" };

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

const SOURCE_LABELS = { boiler: "Gas", ac: "AC" };
// Categorical slots 1 and 2, light and dark (validated pair).
const SOURCE_CLASS = { boiler: "s1", ac: "s2" };
// Heat channels (channels.py), in the order they're shown.
const CHANNEL_LABELS = {
  boiler_heat: "Radiator heating",
  ac_heat: "AC heating",
  heater_heat: "Electric heater",
  ac_cool: "AC cooling",
};

const money = (value, currency, digits = 2) => {
  if (value === null || value === undefined) return "–";
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency || "EUR",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(value);
  } catch (_err) {
    return Number(value).toFixed(digits);
  }
};

const kwh = (value) => (value === null || value === undefined ? "–" : `${Number(value).toFixed(value >= 10 ? 1 : 2)} kWh`);

const temp = (value) => (value === null || value === undefined ? "–" : `${Number(value).toFixed(1)} °C`);

class CozyNomicsPanel extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._narrow = false;
    this._data = null;
    this._error = null;
    this._unsub = null;
    this._lastRender = 0;
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>${CozyNomicsPanel.styles}</style>
      <div class="toolbar">
        <ha-menu-button></ha-menu-button>
        <div class="title">CozyNomics</div>
        <button class="link" data-nav="${INTEGRATION_PATH}">Settings</button>
      </div>
      <div class="content"></div>`;
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) {
      menu.hass = hass;
      menu.narrow = this._narrow;
    }
    if (first) this._subscribe();
    // Friendly names and states come from hass; redraw now and then, not on
    // every state change in the house.
    if (Date.now() - this._lastRender > 5000) this._render();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) menu.narrow = narrow;
  }

  set panel(_panel) {}
  set route(_route) {}

  _onResize() {
    const target = this.shadowRoot.querySelector(".tuning .preview");
    if (!target || !this._lastPreview) return;
    if (Math.abs((this._previewWidth || 0) - target.clientWidth) < 24) return;
    this._previewWidth = target.clientWidth;
    target.innerHTML = this._previewHtml(this._lastPreview, target.clientWidth);
  }

  connectedCallback() {
    if (!this._resizeObserver && window.ResizeObserver) {
      this._resizeObserver = new ResizeObserver(() => this._onResize());
      this._resizeObserver.observe(this);
    }
    if (this._hass && !this._unsub) this._subscribe();
  }

  disconnectedCallback() {
    if (this._unsub) {
      this._unsub.then((unsub) => unsub()).catch(() => {});
      this._unsub = null;
    }
  }

  _subscribe() {
    if (this._unsub || !this._hass) return;
    this._unsub = this._hass.connection.subscribeMessage(
      (data) => {
        this._data = data;
        this._error = null;
        this._render();
      },
      { type: "cozynomics/overview/subscribe" },
    );
    this._unsub.catch((err) => {
      this._unsub = null;
      this._error = err?.message || "CozyNomics isn't running.";
      this._render();
    });
  }

  _onClick(ev) {
    const target = ev.composedPath().find((el) => el.dataset && (el.dataset.entity || el.dataset.nav));
    if (!target) return;
    ev.preventDefault();
    if (target.dataset.entity) {
      this.dispatchEvent(
        new CustomEvent("hass-more-info", {
          detail: { entityId: target.dataset.entity },
          bubbles: true,
          composed: true,
        }),
      );
    } else {
      history.pushState(null, "", target.dataset.nav);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }
  }

  _name(entityId) {
    const state = this._hass?.states?.[entityId];
    return state?.attributes?.friendly_name || entityId;
  }

  _entity(entityId, extra = "") {
    if (!entityId) return "";
    const state = this._hass?.states?.[entityId];
    const missing = !state || state.state === "unavailable";
    return `<button class="chip${missing ? " missing" : ""}" data-entity="${esc(entityId)}"
      title="${esc(entityId)}">${esc(this._name(entityId))}${extra ? ` <span class="dim">${esc(extra)}</span>` : ""}</button>`;
  }

  _status(room) {
    const d = room.decision;
    if (!d) return { label: "Starting", tone: "idle" };
    if (d.mode === "off") return { label: "Off", tone: "off" };
    if (d.pinned_device) {
      const helping = (d.helper_devices || []).map((e) => this._name(e));
      const label = `Set by hand: ${this._name(d.pinned_device)}`;
      return { label: helping.length ? `${label}, ${helping.join(", ")} helping` : label, tone: "manual" };
    }
    if (d.window_open) return { label: "Window open", tone: "warn" };
    if (d.full_blast === "heat") return { label: "Full blast heating", tone: "heat" };
    if (d.full_blast === "cool") return { label: "Full blast cooling", tone: "cool" };
    const cool = d.direction === "cool";
    if (d.source === "ac" && d.radiator_assist !== null && d.radiator_assist !== undefined)
      return { label: `AC + radiator ${Math.round(d.radiator_assist)}%`, tone: "heat" };
    if (d.source === "heater") return { label: "Heating with the electric heater", tone: "heat" };
    if (d.source === "ac") return { label: cool ? "Cooling with the AC" : "Heating with the AC", tone: cool ? "cool" : "heat" };
    if (d.source === "boiler") return { label: "Heating with the radiator", tone: "heat" };
    if (d.blocked) return { label: "Waiting", tone: "warn" };
    return { label: "Comfortable", tone: "idle" };
  }

  _row(label, body) {
    return `<div class="row"><div class="label">${esc(label)}</div><div class="value">${body || '<span class="dim">None</span>'}</div></div>`;
  }

  _roomCard(room) {
    const d = room.decision || {};
    const status = this._status(room);
    const acs = room.ac_entities
      .map((ac) => this._entity(ac.entity_id, ac.outdoor_unit ? `outdoor unit ${ac.outdoor_unit}` : ""))
      .join("");
    const radiators = [
      ...room.radiator_entities.map((v) => this._entity(v)),
      room.manual_radiator
        ? `<span class="chip plain">Manual radiator${
            room.manual_radiator_setting === 0
              ? ", off"
              : room.manual_radiator_setting !== null && room.manual_radiator_setting !== undefined
                ? `, ${esc(room.manual_radiator_setting)}%`
                : ""
          }</span>`
        : "",
    ].join("");
    const sources = room.temperature_sources
      .map((s) => {
        const parts = [];
        if (room.temperature_sources.length > 1) parts.push(s.weight > 0 ? `weight ${s.weight}` : "shown only");
        if (s.offset) parts.push(`${s.offset > 0 ? "+" : ""}${s.offset} °C`);
        return this._entity(s.entity, parts.join(", "));
      })
      .join("");
    const base = this._data.boiler.radiator_base_opening;
    return `
      <div class="card">
        <div class="card-head">
          <button class="room-name" data-entity="${esc(room.thermostat_entity)}">${esc(room.name)}</button>
          <span class="mode">${esc(MODE_LABELS[room.mode] || room.mode)}</span>
        </div>
        <div class="temps">
          <div><div class="big">${temp(d.current)}</div><div class="dim">now</div></div>
          <div class="arrow">→</div>
          <div><div class="big">${temp(d.target)}</div><div class="dim">target</div></div>
          <span class="status ${status.tone}">${esc(status.label)}</span>
        </div>
        ${d.reason ? `<div class="reason">${esc(d.reason)}</div>` : ""}
        ${d.schedule_hold ? `<div class="reason">Target ${esc(d.schedule_hold)}</div>` : ""}
        ${d.problem ? `<div class="problem">${esc(d.problem)}</div>` : ""}
        ${this._roomWarmth(room)}
        <details>
          <summary>Setup</summary>
          ${this._row("Thermostat", this._entity(room.thermostat_entity))}
          ${this._row("AC", acs)}
          ${this._row("Radiator", radiators)}
          ${room.radiator_entities.length && room.ac_entities.length ? this._row("Radiator base", `<span>${esc(base ? `${Math.round(base)}% under the AC` : "Off")}</span>`) : ""}
          ${room.manual_radiator ? this._row("Boiler off above", room.boiler_off_above !== null && room.boiler_off_above !== undefined ? `<span>${esc(temp(room.boiler_off_above))}</span>` : "") : ""}
          ${this._row("Windows", room.window_entities.map((w) => this._entity(w)).join(""))}
          ${this._row("Temperature", sources)}
        </details>
      </div>`;
  }

  _roomWarmth(room) {
    const costs = this._data.costs;
    const entries = costs?.warmth_prices?.rooms?.[room.id];
    if (!entries) return "";
    return `
      <details class="warmth">
        <summary>Cost per degree-hour</summary>
        ${this._warmthPriceRows(entries, costs.currency)}
      </details>`;
  }

  _boilerCard() {
    const b = this._data.boiler;
    if (!b.enabled) return "";
    const served = b.room_ids
      .map((id) => this._data.rooms.find((r) => r.id === id)?.name || id)
      .join(", ");
    const state = b.guard ? "Held off" : b.firing ? "Heating" : "Idle";
    const tone = b.guard ? "warn" : b.firing ? "heat" : "idle";
    return `
      <div class="card">
        <div class="card-head">
          <div class="room-name">Boiler</div>
          <span class="status ${tone}">${state}</span>
        </div>
        ${b.guard ? `<div class="reason">${esc(b.guard)}</div>` : ""}
        ${served ? `<div class="reason">For ${esc(served)}</div>` : ""}
        <details>
          <summary>Setup</summary>
          ${this._row("Thermostat", this._entity(b.climate_entity))}
          ${b.flow_entity ? this._row("Flow temperature", this._entity(b.flow_entity)) : ""}
          ${this._row(
            "Keep off above",
            b.boiler_off_above !== null && b.boiler_off_above !== undefined
              ? `<span>${esc(temp(b.boiler_off_above))} in rooms with a manual radiator</span>`
              : "",
          )}
        </details>
      </div>`;
  }

  _groupsCard() {
    const groups = this._data.compressor_groups;
    if (!groups.length) return "";
    return `
      <div class="card">
        <div class="card-head"><div class="room-name">Outdoor units</div></div>
        ${groups
          .map((g) => {
            const can = [g.can_heat ? "heats" : "", g.can_cool ? "cools" : ""].filter(Boolean).join(" and ");
            return this._row(g.name, `${g.ac_entities.map((e) => this._entity(e)).join("")}<span class="dim">${esc(can)}</span>`);
          })
          .join("")}
      </div>`;
  }

  // -- Costs ----------------------------------------------------------------

  _priceCard(c) {
    const pct = c.ratio === null || c.ratio === undefined ? null : Math.round(c.ratio * 100);
    const m = c.measured;
    const house = c.warmth_prices?.house || {};
    const learned = Math.round(
      100 * Math.min(house.boiler_heat?.measured ?? 0, house.ac_heat?.measured ?? 0),
    );
    const basis =
      c.basis === "unknown"
        ? "Set gas and electricity prices to compare"
        : learned >= 95
          ? `Measured from ${Math.round(m.days)} heating days of your own meters`
          : learned > 0
            ? `${learned}% measured from your meters, the rest from the starting estimates`
            : "Starting estimates, until your meters have measured enough";
    const verdict = pct === null ? "" : costComparison(c.ratio);
    const base = c.radiator_base;
    return `
      <div class="card" data-key="price">
        <div class="card-head"><div class="room-name">AC heat vs gas heat</div><span class="dim">coming day</span></div>
        <div class="hero">${pct === null ? "–" : `${pct}%`}</div>
        <div class="reason">${esc(pct === null ? "No prices to compare yet." : `What a unit of warmth from the AC costs, as a share of gas. ${verdict}.`)}</div>
        <div class="dim">${esc(basis)}</div>
        ${this._row("Radiator base", `<span>${esc(base ? `${Math.round(base)}% under a heating AC` : "Shut while the AC heats")}</span>`)}
        ${this._warmthPriceRows(house, c.currency)}
        ${this._row("Gas", `<span>${esc(money(c.prices.boiler, c.currency))} per m³</span>`)}
        ${this._row("Electricity", `<span>${esc(money(c.prices.ac, c.currency))} per kWh</span>`)}
      </div>`;
  }

  // What a degree-hour (one degree above, or below, outside for an hour)
  // costs from each heat channel: for the house, or for one room.
  _warmthPriceRows(entries, currency) {
    return Object.entries(CHANNEL_LABELS)
      .filter(([key]) => entries && entries[key])
      .map(([key, label]) => {
        const w = entries[key];
        const share = Math.round(100 * (w.measured || 0));
        const how = share >= 95 ? "measured" : share > 0 ? `${share}% measured` : "estimate";
        const body =
          w.price === null || w.price === undefined
            ? `<span class="dim">No price set</span>`
            : `<span>${esc(money(w.price, currency, 3))} per degree-hour</span><span class="dim">${esc(how)}</span>`;
        return this._row(label, body);
      })
      .join("");
  }

  _comingCard(c) {
    const next = c.coming_day;
    const only = next?.cost_if_only || {};
    const sources = Object.keys(only);
    let body;
    if (!next) {
      body = `<div class="reason">Needs the weather forecast and a few days of measurements.</div>`;
    } else {
      const cheapest = sources.length ? sources.reduce((a, b) => (only[a] <= only[b] ? a : b)) : null;
      body = `
        <div class="temps">
          <div><div class="big">${temp(next.outside)}</div><div class="dim">outside, forecast</div></div>
          <div class="arrow">→</div>
          <div><div class="big">${temp(next.inside)}</div><div class="dim">inside, as lately</div></div>
        </div>
        ${sources.length
          ? sources
              .map((s) => {
                const after = next.cost_if_only_after_solar?.[s];
                const fuel = next.fuel_if_only?.[s];
                const parts = [`<span class="${s === cheapest && after === undefined ? "strong" : ""}">${esc(money(only[s], c.currency))}</span>`];
                if (after !== undefined) {
                  parts.push(`<span class="dim">if all bought;</span><span class="strong">${esc(money(after, c.currency))}</span><span class="dim">after solar</span>`);
                }
                if (s !== "boiler" && fuel !== undefined) parts.push(`<span class="dim">${esc(`(${kwh(fuel)}${next.solar_covers?.[s] ? `, ${kwh(next.solar_covers[s])} from the panels` : ""})`)}</span>`);
                return this._row(`${SOURCE_LABELS[s] || s} only`, parts.join(""));
              })
              .join("")
          : `<div class="reason">Costs appear once each source is measured (${esc(c.measured.reason || "not yet")}).</div>`}
        ${this._solarComingRow(c)}
        <div class="dim">${esc(`${next.degree_hours} degree-hours, ${next.free_degree_hours} of them free (sun through the windows, people, appliances). CozyNomics' mix lands between these.`)}</div>`;
    }
    return `
      <div class="card" data-key="coming">
        <div class="card-head"><div class="room-name">The coming day</div></div>
        ${body}
      </div>`;
  }

  _solarComingRow(c) {
    const sun = c.solar;
    if (!sun) return "";
    if (!sun.coming) return this._row("Solar", `<span class="dim">${esc(sun.reason || "No solar forecast yet")}</span>`);
    const from = sun.model ? `from the ${sun.model.label} forecast` : "";
    return this._row("Solar", `<span>${esc(`${kwh(sun.coming.expected_kwh)} expected`)}</span><span class="dim">${esc(from)}</span>`);
  }

  // How well each weather forecast predicted the panels, and what the one
  // in use has learned (solar.py).
  _solarCard(c) {
    const sun = c.solar;
    if (!sun) return "";
    const m = sun.model;
    const forecasts = sun.forecasts || [];
    let body;
    if (!m) {
      body = `<div class="reason">${esc(sun.reason || "Not learned yet.")}</div>`;
    } else {
      const scored = forecasts.filter((f) => f.error !== null);
      const baseline = scored.length ? Math.max(...scored.map((f) => f.baseline ?? 0)) : null;
      const rank = forecasts
        .slice()
        .sort((a, b) => (a.error ?? 99) - (b.error ?? 99))
        .map((f) =>
          this._row(
            f.label,
            f.error === null
              ? `<span class="dim">${esc(`not scored yet (${f.days} days)`)}</span>`
              : `<span class="${f.used ? "strong" : ""}">${esc(`off by ${kwh(f.error)} a day`)}</span>${f.used ? `<span class="dim">in use</span>` : ""}`,
          ),
        )
        .join("");
      const learned =
        m.kind === "clouds"
          ? m.bands
              .map((b) => {
                const share = Math.round(100 * b.measured);
                const how = share >= 95 ? "measured" : share > 0 ? `${share}% measured` : "estimate";
                return this._row(`${b.low}–${b.high}% clouds`, `<span>${esc(`${kwh(b.midday_kwh)} an hour at midday`)}</span><span class="dim">${esc(how)}</span>`);
              })
              .join("")
          : this._row("Sunlight", `<span>${esc(`${m.kwh_per_kwh_m2} kWh per kWh/m² forecast`)}</span>`);
      body = `
        <div class="reason">${esc(`Each forecast is scored on how well it would have predicted your panels on each past day, from what it expected a day ahead. ${scored.length ? `Guessing the average day would be off by ${kwh(baseline)}.` : "Scores appear after a few days."}`)}</div>
        ${rank}
        <details>
          <summary>${esc(`What ${m.label} has learned (${Math.round(sun.hours)} daylight hours)`)}</summary>
          ${learned}
        </details>`;
    }
    const used = sun.entities?.length ? `<div class="dim">${esc(`Production from ${sun.entities.join(", ")}.`)}</div>` : "";
    return `
      <div class="card" data-key="solar">
        <div class="card-head"><div class="room-name">Solar panels</div><span class="dim">free electricity, used by the AC first</span></div>
        ${body}
        ${used}
      </div>`;
  }

  _daysCard(c) {
    const days = c.days || [];
    if (!days.length) {
      return `
        <div class="card wide" data-key="days">
          <div class="card-head"><div class="room-name">What heating cost</div></div>
          <div class="reason">Appears once the gas meter, the AC power sensors and the temperatures have a full day of history (${esc(c.measured.reason || "")}).</div>
        </div>`;
    }
    const sources = ["boiler", "ac"].filter((s) => days.some((d) => d.cost[s] !== undefined));
    // Bought: after solar where it is known, else all of it.
    const bought = (d, s) => d.cost_after_solar?.[s] ?? d.cost[s] ?? 0;
    const fromSun = (d, s) => Math.max(0, (d.cost[s] || 0) - bought(d, s));
    const total = (d) => sources.reduce((sum, s) => sum + (d.cost[s] || 0), 0);
    const totalAfter = (d) => sources.reduce((sum, s) => sum + bought(d, s), 0);
    const hasSolar = days.some((d) => d.solar);
    const max = Math.max(...days.map(total), 0.01);
    const label = (d) => new Date(`${d.day}T12:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric" });
    const bars = days
      .map((d) => {
        const sunPart = sources.reduce((sum, s) => sum + fromSun(d, s), 0);
        const tip = `${label(d)}: ${sources.map((s) => `${SOURCE_LABELS[s]} ${money(d.cost[s], c.currency)}`).join(", ")}, total ${money(total(d), c.currency)}${hasSolar ? `, ${money(totalAfter(d), c.currency)} after solar` : ""}; outside ${temp(d.outside)}`;
        const segments = [
          ...sources.map((s) => [SOURCE_CLASS[s], bought(d, s)]),
          ["s3", sunPart],
        ]
          .map(([cls, value]) => {
            const h = (value / max) * 100;
            return h > 0 ? `<div class="seg ${cls}" style="height:${h}%"></div>` : "";
          })
          .join("");
        return `<div class="bar" title="${esc(tip)}"><div class="stack">${segments}</div><div class="tick">${esc(String(new Date(`${d.day}T12:00:00`).getDate()))}</div></div>`;
      })
      .join("");
    const solarCols = hasSolar ? ["AC kWh", "From solar", "Solar made"] : [];
    const num = (v) => (v === null || v === undefined ? "–" : Number(v).toFixed(2));
    const rows = days
      .map((d) => {
        const sunny = hasSolar
          ? [num(d.fuel?.ac), num(d.solar?.covered?.ac ?? (d.solar ? 0 : null)), num(d.solar?.produced)]
          : [];
        const after = hasSolar ? [money(totalAfter(d), c.currency)] : [];
        return `<tr><td>${esc(label(d))}</td><td>${esc(temp(d.outside))}</td>${sources.map((s) => `<td>${esc(money(d.cost[s], c.currency))}</td>`).join("")}${sunny.map((v) => `<td>${esc(v)}</td>`).join("")}<td>${esc(money(total(d), c.currency))}</td>${after.map((v) => `<td class="strong">${esc(v)}</td>`).join("")}</tr>`;
      })
      .join("");
    const sum = days.reduce((acc, d) => acc + total(d), 0);
    const sumAfter = days.reduce((acc, d) => acc + totalAfter(d), 0);
    const head = hasSolar
      ? `${money(sum, c.currency)} if all bought, ${money(sumAfter, c.currency)} after solar, over ${days.length} days at today's prices`
      : `${money(sum, c.currency)} over ${days.length} days, at today's prices`;
    const legend = [...sources.map((s) => [SOURCE_CLASS[s], SOURCE_LABELS[s]]), ...(hasSolar ? [["s3", "Paid by solar"]] : [])];
    return `
      <div class="card wide" data-key="days">
        <div class="card-head"><div class="room-name">What heating cost</div><span class="dim">${esc(head)}</span></div>
        <div class="legend">${legend.map(([cls, name]) => `<span><i class="key ${cls}"></i>${esc(name)}</span>`).join("")}</div>
        <div class="bars" style="--top:'${esc(money(max, c.currency))}'">${bars}</div>
        <details>
          <summary>Table</summary>
          <div class="scroll"><table><thead><tr><th>Day</th><th>Outside</th>${sources.map((s) => `<th>${esc(SOURCE_LABELS[s])}</th>`).join("")}${solarCols.map((h) => `<th>${esc(h)}</th>`).join("")}<th>Total</th>${hasSolar ? "<th>After solar</th>" : ""}</tr></thead><tbody>${rows}</tbody></table></div>
        </details>
      </div>`;
  }

  _measureCard(c) {
    const m = c.measured;
    const units = { boiler: "per m³ of gas", ac: "per kWh of electricity" };
    const yields = Object.entries(m.per_unit)
      .map(([s, v]) => this._row(SOURCE_LABELS[s] || s, `<span>${esc(`${v} degree-hours ${units[s] || ""}`)}</span>`))
      .join("");
    const used = Object.entries(m.days_used)
      .map(([s, v]) => `${SOURCE_LABELS[s] || s} on ${Math.round(v)}`)
      .join(", ");
    return `
      <div class="card" data-key="measure">
        <div class="card-head"><div class="room-name">Measurement</div></div>
        <div class="reason">${esc(m.reason ? `Not measured yet: ${m.reason}.` : "Each source is measured from your own meters.")}</div>
        ${yields}
        ${this._row("Heating days", `<span>${esc(`${Math.round(m.days)} (${m.trusted_days} fully trusted)${used ? `; ${used}` : ""}`)}</span>`)}
      </div>`;
  }

  _render() {
    this._lastRender = Date.now();
    const content = this.shadowRoot.querySelector(".content");
    if (this._error || !this._data || !this._hass) {
      this._tuningBuilt = false;
      content.innerHTML = this._error
        ? `<div class="card"><div class="problem">${esc(this._error)}</div></div>`
        : `<div class="dim pad">Loading…</div>`;
      return;
    }
    if (!content.querySelector(".main")) {
      content.innerHTML = `<div class="costs"></div><div class="tuning"></div><div class="main"></div>`;
      this._tuningBuilt = false;
    }
    // Keep open "Setup" sections open across redraws.
    const open = new Set(
      [...content.querySelectorAll("details[open]")].map((el) => el.closest(".card")?.dataset.key),
    );
    const rooms = this._data.rooms;
    const costs = this._data.costs;
    content.querySelector(".costs").innerHTML = costs
      ? `
      <h2>Costs</h2>
      <div class="grid">
        ${this._priceCard(costs)}
        ${this._comingCard(costs)}
        ${this._measureCard(costs)}
        ${this._solarCard(costs)}
        ${this._daysCard(costs)}
      </div>`
      : "";
    // The preferences are built once and then left alone, so a redraw never
    // takes a slider from under a finger.
    if (!this._tuningBuilt && this._data.tuning) this._buildTuning(content.querySelector(".tuning"));
    content.querySelector(".main").innerHTML = `
      <h2>Rooms</h2>
      <div class="grid">
        ${rooms.map((r) => this._roomCard(r).replace('<div class="card">', `<div class="card" data-key="room-${esc(r.id)}">`)).join("")}
        ${rooms.length ? "" : '<div class="dim pad">No rooms yet.</div>'}
      </div>
      <h2>House</h2>
      <div class="grid">
        ${this._boilerCard().replace('<div class="card">', '<div class="card" data-key="boiler">')}
        ${this._groupsCard().replace('<div class="card">', '<div class="card" data-key="groups">')}
        <div class="card">
          <div class="card-head"><div class="room-name">Change the setup</div></div>
          <div class="reason">Rooms, outdoor units, prices and the boiler are set up in Home Assistant's own settings. How CozyNomics weighs cost against comfort is tuned above.</div>
          <div class="actions">
            <button class="action" data-nav="${INTEGRATION_PATH}">Open CozyNomics settings</button>
          </div>
        </div>
      </div>`;
    for (const key of open) {
      content.querySelector(`.card[data-key="${key}"] details`)?.setAttribute("open", "");
    }
  }

  // -- Preferences (tuning.py) with a what-if preview ---------------------------

  _buildTuning(host) {
    const t = this._data.tuning;
    this._tuningBuilt = true;
    this._saved = { house: { ...t.house }, rooms: structuredClone(t.room_values || {}) };
    this._proposed = structuredClone(this._saved);
    const slider = (s, value, attrs) => `
      <input type="range" min="${s.minimum}" max="${s.maximum}" step="${s.step}"
        value="${esc(value)}" ${attrs} aria-label="${esc(s.label)}">`;
    const settings = t.settings
      .map((s) => {
        const rooms = s.per_room && t.rooms.length
          ? `<details class="per-room"${Object.keys(this._saved.rooms).length ? " open" : ""}>
              <summary>Per room</summary>
              ${t.rooms
                .map(
                  (r) => `
                <div class="room-setting">
                  <div class="setting-head">
                    <label class="own"><input type="checkbox" data-own="${esc(r.id)}" data-key="${esc(s.key)}"> ${esc(r.name)}</label>
                    <span class="setting-value" data-room-value="${esc(r.id)}" data-key="${esc(s.key)}"></span>
                  </div>
                  ${slider(s, s.default, `data-room="${esc(r.id)}" data-key="${esc(s.key)}"`)}
                </div>`,
                )
                .join("")}
              <div class="dim">A room without its own value follows the house.</div>
            </details>`
          : "";
        return `
        <div class="setting">
          <div class="setting-head">
            <span class="setting-label">${esc(s.label)}${s.per_room ? " (house)" : ""}</span>
            <span class="setting-value" data-value="${esc(s.key)}"></span>
          </div>
          ${slider(s, t.house[s.key], `data-house="${esc(s.key)}"`)}
          <div class="dim">${esc(s.description)}</div>
          ${rooms}
        </div>`;
      })
      .join("");
    host.innerHTML = `
      <h2>Your preferences</h2>
      <div class="grid">
        <div class="card wide" data-key="tuning">
          <div class="tuning-grid">
            <div class="settings">
              ${settings}
              <div class="actions">
                <button class="action" data-tuning="save" disabled>Save</button>
                <button class="action quiet" data-tuning="undo" disabled>Undo</button>
                <button class="action quiet" data-tuning="reset">Defaults</button>
              </div>
            </div>
            <div class="preview"><div class="dim">Working out the coming day…</div></div>
          </div>
        </div>
      </div>`;
    const changed = (ev) => {
      const el = ev.target;
      const key = el?.dataset?.key || el?.dataset?.house;
      if (!key) return;
      if (el.dataset.house) {
        this._proposed.house[key] = Number(el.value);
      } else if (el.dataset.own) {
        const room = el.dataset.own;
        const own = (this._proposed.rooms[room] ||= {});
        if (el.checked) own[key] = this._proposed.house[key];
        else delete own[key];
      } else if (el.dataset.room) {
        (this._proposed.rooms[el.dataset.room] ||= {})[key] = Number(el.value);
      }
      this._syncTuning(host);
      clearTimeout(this._previewTimer);
      this._previewTimer = setTimeout(() => this._preview(host), 200);
    };
    host.addEventListener("input", changed);
    host.addEventListener("click", (ev) => {
      const action = ev.target?.dataset?.tuning;
      if (action) this._tuningAction(host, action);
    });
    this._syncTuning(host);
    this._preview(host);
  }

  _roomValue(state, room, key) {
    return state.rooms[room]?.[key];
  }

  _syncTuning(host) {
    const defs = Object.fromEntries(this._data.tuning.settings.map((s) => [s.key, s]));
    const fmt = (key, v) => `${v}${defs[key]?.unit || ""}`;
    for (const el of host.querySelectorAll("[data-value]")) {
      const key = el.dataset.value;
      const now = this._proposed.house[key];
      const was = this._saved.house[key];
      el.textContent = `${fmt(key, now)}${now !== was ? ` (was ${fmt(key, was)})` : ""}`;
    }
    for (const input of host.querySelectorAll("input[data-house]")) input.value = this._proposed.house[input.dataset.house];
    for (const box of host.querySelectorAll("input[data-own]")) {
      box.checked = this._roomValue(this._proposed, box.dataset.own, box.dataset.key) !== undefined;
    }
    for (const input of host.querySelectorAll("input[data-room]")) {
      const own = this._roomValue(this._proposed, input.dataset.room, input.dataset.key);
      input.disabled = own === undefined;
      input.value = own ?? this._proposed.house[input.dataset.key];
    }
    for (const el of host.querySelectorAll("[data-room-value]")) {
      const key = el.dataset.key;
      const own = this._roomValue(this._proposed, el.dataset.roomValue, key);
      el.textContent = own === undefined ? `as the house, ${fmt(key, this._proposed.house[key])}` : fmt(key, own);
    }
    const dirty = JSON.stringify(this._proposed) !== JSON.stringify(this._saved);
    host.querySelector('[data-tuning="save"]').disabled = !dirty;
    host.querySelector('[data-tuning="undo"]').disabled = !dirty;
  }

  // What to send: every room this page knows, its own value or null.
  _roomsPayload() {
    const out = {};
    const keys = this._data.tuning.settings.filter((s) => s.per_room).map((s) => s.key);
    for (const room of this._data.tuning.rooms) {
      out[room.id] = Object.fromEntries(keys.map((k) => [k, this._proposed.rooms[room.id]?.[k] ?? null]));
    }
    return out;
  }

  async _tuningAction(host, action) {
    if (action === "undo") {
      this._proposed = structuredClone(this._saved);
    } else {
      try {
        const result = await this._hass.callWS({
          type: "cozynomics/tuning/save",
          ...(action === "reset" ? { reset: true } : { values: this._proposed.house, rooms: this._roomsPayload() }),
        });
        this._saved = { house: { ...result.house }, rooms: structuredClone(result.rooms || {}) };
        this._proposed = structuredClone(this._saved);
      } catch (err) {
        host.querySelector(".preview").innerHTML = `<div class="problem">${esc(err?.message || "Couldn't save.")}</div>`;
        return;
      }
    }
    this._syncTuning(host);
    this._preview(host);
  }

  async _preview(host) {
    const target = host.querySelector(".preview");
    let result;
    try {
      result = await this._hass.callWS({
        type: "cozynomics/tuning/preview",
        values: this._proposed.house,
        rooms: this._roomsPayload(),
      });
    } catch (err) {
      target.innerHTML = `<div class="problem">${esc(err?.message || "No preview.")}</div>`;
      return;
    }
    this._lastPreview = result;
    target.innerHTML = this._previewHtml(result, target.clientWidth);
  }

  _previewHtml(r, width = 560) {
    if (!r.available) {
      return `<div class="reason">The preview needs ${esc(r.reason)}. Your preferences still apply as soon as you save them.</div>`;
    }
    const cur = this._data.costs?.currency;
    const now = r.current;
    const then = r.proposed;
    const names = Object.fromEntries(this._data.rooms.map((room) => [room.id, room.name]));
    const choice = (x) => {
      if (x.gas_first) return "rooms with both heat with gas";
      const open = Object.entries(x.radiator_bases).filter(([, b]) => b > 0);
      return open.length
        ? `radiator under the AC in ${open.map(([id, b]) => `${names[id] || id} ${Math.round(b)}%`).join(", ")}`
        : "the AC alone where it can";
    };
    const changed = JSON.stringify(now.cost) !== JSON.stringify(then.cost) || choice(now) !== choice(then);
    const series = [{ name: "Now", cls: "s1", data: now.cost, dash: false }];
    if (changed) series.push({ name: "With your change", cls: "s2", data: then.cost, dash: true });
    const delta = then.total - now.total;
    return `
      <div class="card-head"><div class="room-name">The coming day</div><span class="dim">${esc(r.basis)}, cumulative</span></div>
      <div class="totals">
        <div><div class="big">${esc(money(now.total, cur))}</div><div class="dim">now: ${esc(choice(now))}</div></div>
        ${changed ? `<div class="arrow">→</div><div><div class="big">${esc(money(then.total, cur))}</div><div class="dim">${esc(`${delta >= 0 ? "+" : ""}${money(delta, cur)}: ${choice(then)}`)}</div></div>` : ""}
      </div>
      ${this._lineChart(r.current.hours, series, cur, width)}
      <div class="legend">${series.map((s) => `<span><i class="key ${s.cls}${s.dash ? " dashed" : ""}"></i>${esc(s.name)}</span>`).join("")}</div>
      <div class="dim">A model: the heat the house needs follows the forecast, shared by room volume; a radiator at X% under the AC gives X% of that room's heat. ${esc(costComparison(now.ratio))} over the coming day.${now.solar_kwh ? ` The panels are expected to pay for ${esc(kwh(now.solar_kwh))} of the AC's electricity (${esc(money(now.ac_if_bought - now.ac, cur))}).` : ""}</div>`;
  }

  // Drawn at the width it is shown at, so its text stays readable on a phone.
  _lineChart(hours, series, currency, width = 560) {
    const W = Math.max(260, Math.round(width) || 560);
    const H = W < 420 ? 180 : 200, L = 52, R = 12, T = 10, B = 26;
    const max = Math.max(0.01, ...series.flatMap((s) => s.data));
    const x = (i) => L + (i / Math.max(1, hours.length - 1)) * (W - L - R);
    const y = (v) => T + (1 - v / max) * (H - T - B);
    const ticks = [0, max / 2, max];
    const grid = ticks
      .map((v) => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${L - 6}" y="${y(v) + 4}" class="axis" text-anchor="end">${esc(money(v, currency))}</text>`)
      .join("");
    const hourLabel = (iso) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    const xticks = (W < 420 ? [0, 12, hours.length - 1] : [0, 6, 12, 18, hours.length - 1])
      .filter((i) => i < hours.length)
      .map((i) => `<text x="${x(i)}" y="${H - 6}" class="axis" text-anchor="${i === 0 ? "start" : i === hours.length - 1 ? "end" : "middle"}">${esc(hourLabel(hours[i]))}</text>`)
      .join("");
    const lines = series
      .map((s) => `<polyline class="line ${s.cls}-stroke${s.dash ? " dashed" : ""}" points="${s.data.map((v, i) => `${x(i)},${y(v)}`).join(" ")}"/>`)
      .join("");
    const hits = hours
      .map((h, i) => {
        const tip = `${hourLabel(h)}: ${series.map((s) => `${s.name} ${money(s.data[i], currency)}`).join(", ")}`;
        const w = (W - L - R) / Math.max(1, hours.length - 1);
        return `<rect x="${x(i) - w / 2}" y="${T}" width="${w}" height="${H - T - B}" class="hit"><title>${esc(tip)}</title></rect>`;
      })
      .join("");
    return `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Cumulative cost over the coming day">${grid}${xticks}${lines}${hits}</svg>`;
  }
}

CozyNomicsPanel.styles = `
  :host {
    display: block;
    min-height: 100vh;
    background: var(--primary-background-color);
    color: var(--primary-text-color);
    font-family: var(--paper-font-body1_-_font-family, var(--ha-font-family-body, Roboto, sans-serif));
  }
  .toolbar {
    display: flex;
    align-items: center;
    gap: 4px;
    height: var(--header-height, 56px);
    padding: 0 12px 0 4px;
    background: var(--app-header-background-color, var(--primary-color));
    color: var(--app-header-text-color, var(--text-primary-color, #fff));
    position: sticky;
    top: 0;
    z-index: 1;
  }
  .title { flex: 1; font-size: 20px; margin-left: 12px; }
  .toolbar .link {
    background: none; border: none; color: inherit; font: inherit; cursor: pointer; padding: 8px;
  }
  .content { padding: 8px 16px 32px; max-width: 1200px; margin: 0 auto; }
  h2 { font-size: 15px; font-weight: 500; color: var(--secondary-text-color); margin: 20px 4px 8px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
  @media (max-width: 400px) { .grid { grid-template-columns: 1fr; } }
  .card {
    background: var(--ha-card-background, var(--card-background-color, #fff));
    border-radius: var(--ha-card-border-radius, 12px);
    border: 1px solid var(--ha-card-border-color, var(--divider-color, #e0e0e0));
    padding: 14px 16px;
    min-width: 0;
  }
  .card-head { display: flex; align-items: center; justify-content: space-between; gap: 4px 8px; flex-wrap: wrap; }
  .card-head > .dim { margin-left: auto; text-align: right; }
  .room-name {
    font-size: 17px; font-weight: 500; background: none; border: none; padding: 0;
    color: inherit; font-family: inherit; cursor: pointer; text-align: left;
  }
  div.room-name { cursor: default; }
  .mode { font-size: 12px; color: var(--secondary-text-color); }
  .temps { display: flex; align-items: center; gap: 12px; margin: 10px 0 6px; flex-wrap: wrap; }
  .big { font-size: 22px; }
  .arrow { color: var(--secondary-text-color); }
  .dim { color: var(--secondary-text-color); font-size: 12px; }
  .pad { padding: 12px 4px; }
  .status {
    margin-left: auto; font-size: 12px; padding: 4px 10px; border-radius: 12px;
    background: var(--secondary-background-color); white-space: nowrap;
  }
  .status.heat { background: rgba(255, 112, 67, 0.18); color: var(--state-climate-heat-color, #ff7043); }
  .status.cool { background: rgba(33, 150, 243, 0.18); color: var(--state-climate-cool-color, #2196f3); }
  .status.warn { background: rgba(255, 152, 0, 0.18); color: var(--warning-color, #ff9800); }
  .status.manual { background: rgba(156, 39, 176, 0.15); color: #9c27b0; }
  .reason { font-size: 14px; color: var(--secondary-text-color); margin: 6px 0; }
  .problem { font-size: 14px; color: var(--error-color, #db4437); margin: 6px 0; }
  details { margin-top: 8px; }
  summary { cursor: pointer; font-size: 13px; color: var(--primary-color); padding: 4px 0; }
  .row { display: flex; gap: 8px; padding: 5px 0; border-top: 1px solid var(--divider-color, #eee); font-size: 13px; }
  .row:first-of-type { border-top: none; }
  .label { flex: 0 0 96px; color: var(--secondary-text-color); padding-top: 3px; }
  .value { flex: 1; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; min-width: 0; }
  .chip {
    font: inherit; font-size: 12px; padding: 3px 8px; border-radius: 10px; cursor: pointer;
    border: 1px solid var(--divider-color, #ddd); background: var(--secondary-background-color);
    color: var(--primary-text-color); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .chip.plain { cursor: default; }
  .chip.missing { color: var(--error-color, #db4437); }
  .actions { margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap; }
  .action:disabled { opacity: 0.4; cursor: default; }
  .action.quiet { background: var(--secondary-background-color); color: var(--primary-text-color); }
  .tuning-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr); gap: 20px; }
  @media (max-width: 760px) { .tuning-grid { grid-template-columns: 1fr; } }
  .setting { display: block; margin-bottom: 14px; }
  .setting-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 14px; }
  .setting-label { font-weight: 500; }
  .setting-value { color: var(--secondary-text-color); white-space: nowrap; }
  .setting input[type="range"] { width: 100%; height: 28px; margin: 2px 0; accent-color: var(--primary-color); touch-action: pan-y; }
  .setting input[type="range"]:disabled { opacity: 0.35; }
  .per-room { margin-top: 8px; }
  .room-setting { margin: 6px 0 4px 4px; }
  .own { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; cursor: pointer; min-height: 32px; }
  .own input { width: 18px; height: 18px; margin: 0; }
  @media (max-width: 600px) {
    .content { padding: 4px 12px 24px; }
    h2 { margin: 16px 4px 6px; }
    .card { padding: 12px 14px; }
    .hero { font-size: 34px; }
    .big { font-size: 20px; }
    .label { flex-basis: 84px; }
    .action { padding: 10px 16px; }
    th, td { padding: 4px 3px; }
  }
  .totals { display: flex; align-items: center; gap: 12px; margin: 10px 0; flex-wrap: wrap; }
  .chart { width: 100%; height: auto; display: block; }
  .chart .grid { stroke: var(--divider-color, #e0e0e0); stroke-width: 1; }
  .chart .axis { fill: var(--secondary-text-color); font-size: 11px; }
  .chart .line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
  .chart .dashed { stroke-dasharray: 6 4; }
  .chart .hit { fill: transparent; }
  .chart .hit:hover { fill: rgba(127, 127, 127, 0.08); }
  .s1-stroke { stroke: #257de0; }
  .s2-stroke { stroke: #f47230; }
  .key.s2.dashed { background: repeating-linear-gradient(90deg, #f47230 0 4px, transparent 4px 6px); }
  .wide { grid-column: 1 / -1; }
  .hero { font-size: 40px; font-weight: 400; margin: 8px 0 2px; }
  .strong { font-weight: 600; }
  .s1 { background: #257de0; }
  .s2 { background: #f47230; }
  .s3 { background: #d9a300; }
  @media (prefers-color-scheme: dark) {
    .s1 { background: #338ced; }
    .s2 { background: #e76624; }
    .s3 { background: #e8b923; }
    .s1-stroke { stroke: #338ced; }
    .s2-stroke { stroke: #e76624; }
  }
  .legend { display: flex; gap: 14px; font-size: 12px; color: var(--secondary-text-color); margin: 8px 0; }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .key { display: inline-block; width: 10px; height: 10px; border-radius: 3px; }
  .bars { display: flex; align-items: flex-end; gap: 4px; height: 160px; padding-top: 8px; border-bottom: 1px solid var(--divider-color, #ddd); }
  .bar { flex: 1; min-width: 0; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; cursor: default; }
  .bar:hover .seg { filter: brightness(1.1); }
  .stack { flex: 1; display: flex; flex-direction: column-reverse; gap: 2px; justify-content: flex-start; }
  .seg { width: 100%; max-width: 40px; margin: 0 auto; }
  .stack .seg:last-child { border-radius: 4px 4px 0 0; }
  .tick { font-size: 10px; color: var(--secondary-text-color); text-align: center; white-space: nowrap; overflow: hidden; margin-top: 4px; height: 14px; }
  .scroll { overflow-x: auto; }
  td { white-space: nowrap; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 6px; }
  th, td { text-align: right; padding: 4px 6px; border-top: 1px solid var(--divider-color, #eee); }
  th:first-child, td:first-child { text-align: left; }
  .action {
    font: inherit; font-size: 14px; padding: 8px 14px; border-radius: 18px; border: none; cursor: pointer;
    background: var(--primary-color); color: var(--text-primary-color, #fff);
  }
`;

customElements.define("cozynomics-panel", CozyNomicsPanel);
