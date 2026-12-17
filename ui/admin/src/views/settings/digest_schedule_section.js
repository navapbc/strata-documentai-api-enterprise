import * as Toast from "../../components/toast.js";
import { h } from "../../utils/dom.js";

// US zones first (the deployments are US-based), then UTC. A saved zone outside this list is
// still shown, as its IANA name.
export const TIMEZONES = [
  { value: "America/New_York", label: "Eastern" },
  { value: "America/Chicago", label: "Central" },
  { value: "America/Denver", label: "Mountain" },
  { value: "America/Phoenix", label: "Arizona" },
  { value: "America/Los_Angeles", label: "Pacific" },
  { value: "America/Anchorage", label: "Alaska" },
  { value: "Pacific/Honolulu", label: "Hawaii" },
  { value: "UTC", label: "UTC" },
];

export function formatHour(hour) {
  const suffix = hour < 12 ? "AM" : "PM";
  const h12 = hour % 12 === 0 ? 12 : hour % 12;
  return `${h12} ${suffix}`;
}

function timezoneLabel(value) {
  return TIMEZONES.find((tz) => tz.value === value)?.label ?? value;
}

function setBadge(el, text, variant) {
  el.textContent = text;
  for (const v of ["success", "muted", "danger"]) {
    el.classList.toggle(`badge-${v}`, v === variant);
  }
}

/**
 * Creates the daily digest send time section controller.
 *
 * @param {object} opts
 * @param {() => Promise<{hour: number, timezone: string}>} opts.getSchedule
 * @param {(s: {hour: number, timezone: string}) => Promise<{hour: number, timezone: string}>} opts.putSchedule
 */
export function createDigestScheduleSection({ getSchedule, putSchedule }) {
  let _form, _hour, _timezone, _saveBtn, _status;

  function setEnabled(enabled) {
    _hour.disabled = !enabled;
    _timezone.disabled = !enabled;
    _saveBtn.disabled = !enabled;
  }

  function render(schedule) {
    if (!TIMEZONES.some((tz) => tz.value === schedule.timezone)) {
      _timezone.appendChild(h("option", { value: schedule.timezone }, schedule.timezone));
    }
    _hour.value = String(schedule.hour);
    _timezone.value = schedule.timezone;
    setBadge(
      _status,
      `${formatHour(schedule.hour)} ${timezoneLabel(schedule.timezone)}`,
      "success",
    );
  }

  async function load() {
    try {
      render(await getSchedule());
      setEnabled(true);
    } catch (_e) {
      setBadge(_status, "Unavailable", "danger");
      Toast.show("Failed to load digest send time", "error");
    }
  }

  async function handleSave(e) {
    e.preventDefault();
    const schedule = { hour: Number(_hour.value), timezone: _timezone.value };
    setEnabled(false);
    try {
      render(await putSchedule(schedule));
      Toast.show("Digest send time saved");
    } catch (_e) {
      Toast.show("Failed to save digest send time", "error");
    } finally {
      setEnabled(true);
    }
  }

  function mount(root) {
    _form = root.querySelector("#digest-schedule-form");
    _hour = root.querySelector("#digest-schedule-hour");
    _timezone = root.querySelector("#digest-schedule-timezone");
    _saveBtn = _form.querySelector("button[type=submit]");
    _status = root.querySelector("#digest-schedule-status");

    _hour.replaceChildren(
      ...Array.from({ length: 24 }, (_, hour) =>
        h("option", { value: String(hour) }, formatHour(hour)),
      ),
    );
    _timezone.replaceChildren(...TIMEZONES.map((tz) => h("option", { value: tz.value }, tz.label)));
    _form.addEventListener("submit", handleSave);
    load();
  }

  return { mount };
}
