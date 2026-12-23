const KEYS = ["state", "eta_home", "last_drive", "last_seen", "usual_leave", "car_battery", "offload", "at_home", "arriving", "needs_attention", "location"];
const ALERTS = {hot: "The comma is overheating", battery: "The car battery is low", storage: "The comma is almost full"};

class StarPilotCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._drawn = null;
  }

  getCardSize() {
    return 3;
  }

  getGridOptions() {
    return {columns: 12, min_columns: 6};
  }

  static getStubConfig() {
    return {};
  }

  set hass(hass) {
    this._hass = hass;
    const cars = {};
    for (const entry of Object.values(hass.entities || {})) {
      if (entry.platform === "starpilot" && KEYS.includes(entry.translation_key)) (cars[entry.device_id] ??= {})[entry.translation_key] = entry.entity_id;
    }
    const device = this._config.device || Object.keys(cars)[0];
    const ids = cars[device] || {};
    const states = Object.fromEntries(Object.entries(ids).map(([key, id]) => [key, hass.states[id]]));
    const stamp = JSON.stringify([device, Math.floor(Date.now() / 60000), Object.values(states).map((state) => [state?.state, state?.last_updated])]);
    if (stamp === this._drawn) return;
    this._drawn = stamp;
    this._draw(states, ids, hass.devices?.[device]);
  }

  _ago(value) {
    const seconds = (new Date(value) - Date.now()) / 1000;
    if (!Number.isFinite(seconds)) return "";
    const format = new Intl.RelativeTimeFormat(this._hass.locale?.language, {numeric: "auto"});
    const [size, unit] = Math.abs(seconds) < 3600 ? [60, "minute"] : Math.abs(seconds) < 86400 ? [3600, "hour"] : [86400, "day"];
    return format.format(Math.round(seconds / size), unit);
  }

  _element(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  _headline(states) {
    const eta = Number.parseInt(states.eta_home?.state, 10);
    if (states.arriving?.state === "on") return Number.isFinite(eta) ? `Home in ${Math.max(1, eta)} min` : "Almost home";
    if (states.state?.state === "driving") return "Driving";
    if (states.at_home?.state === "on") return "At home";
    if (states.at_home?.state === "off") return "Parked away from home";
    return "Waiting for the car";
  }

  _drive(card) {
    const metric = this._hass.config.unit_system.length === "km";
    const distance = metric ? card.distance_km : card.distance_km / 1.609344;
    const parts = [`${distance.toFixed(1)} ${metric ? "km" : "mi"}`, `${card.minutes} min`, `${card.assisted_percent}% assisted`];
    if (card.takeovers != null) parts.push(card.takeovers === 1 ? "1 takeover" : `${card.takeovers} takeovers`);
    if (card.energy != null) parts.push(`about ${card.energy} ${card.energy_unit}`);
    return parts.join(" · ");
  }

  _row(icon, title, detail, entity) {
    const row = this._element("button", "row");
    const image = document.createElement("ha-icon");
    image.setAttribute("icon", icon);
    const text = this._element("span", "text");
    text.append(this._element("span", "title", title), this._element("span", "detail", detail));
    row.append(image, text);
    row.addEventListener("click", () => {
      if (entity) this.dispatchEvent(new CustomEvent("hass-more-info", {detail: {entityId: entity}, bubbles: true, composed: true}));
    });
    return row;
  }

  _draw(states, ids, device) {
    if (!this.shadowRoot) this.attachShadow({mode: "open"});
    const style = this._element("style", "", `
      ha-card{padding:16px}
      h2{margin:0;font-size:1.4em;font-weight:600;color:var(--primary-text-color)}
      .name{color:var(--secondary-text-color);font-size:.9em;margin-bottom:2px}
      .row{display:flex;align-items:center;gap:14px;width:100%;padding:10px 0 0;border:0;background:none;color:inherit;font:inherit;text-align:start;cursor:pointer}
      .row:focus-visible{outline:2px solid var(--primary-color);border-radius:8px}
      .text{display:flex;flex-direction:column;min-width:0}
      .detail{color:var(--secondary-text-color);font-size:.9em}
      ha-icon{color:var(--primary-color);flex:none}
      .alert ha-icon{color:var(--error-color)}`);
    const card = document.createElement("ha-card");
    card.append(this._element("div", "name", device?.name_by_user || device?.name || "StarPilot"), this._element("h2", "", this._headline(states)));
    if (!states.state) {
      card.append(this._element("div", "detail", "Add the StarPilot integration to see your car here."));
    } else {
      for (const alert of states.needs_attention?.attributes.alerts || []) {
        const row = this._row("mdi:alert", ALERTS[alert] || alert, "Tap for details", ids.needs_attention);
        row.classList.add("alert");
        card.append(row);
      }
      if (states.location?.attributes.latitude != null) {
        card.append(this._row("mdi:map-marker", states.state.state === "driving" ? "On the road" : "Parked here",
          `Seen ${this._ago(states.location.attributes.located_at)}`, ids.location));
      }
      const drive = states.last_drive?.attributes;
      if (drive?.distance_km != null) {
        card.append(this._row("mdi:road-variant", `Last drive ${this._ago(drive.end * 1000)}`, this._drive(drive), ids.last_drive));
      }
      if (states.offload?.state === "copying") card.append(this._row("mdi:tray-arrow-down", "Copying drive logs", states.offload.attributes.detail || "", ids.offload));
    }
    this.shadowRoot.replaceChildren(style, card);
  }
}

if (!customElements.get("starpilot-card")) {
  customElements.define("starpilot-card", StarPilotCard);
  window.customCards = window.customCards || [];
  window.customCards.push({type: "starpilot-card", name: "StarPilot", description: "Where the car is, its last drive and anything that needs attention."});
}
