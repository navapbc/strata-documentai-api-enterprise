/**
 * Date range picker component.
 *
 * Usage:
 *   const picker = mount(root, { placeholder, defaultPreset, requireRange });
 *   // requireRange: true removes the empty placeholder option (a range is always selected)
 *   picker.getRange();         // { dateFrom, dateTo } as YYYY-MM-DD strings or null
 *   picker.onChange(cb);       // cb called with { dateFrom, dateTo } on change
 *   picker.reset();            // resets to default preset, hides custom inputs
 *   picker.unmount();
 */

function fmt(d) {
  return d.toISOString().slice(0, 10);
}

export function mount(
  root,
  { placeholder = "Any date", defaultPreset = "", requireRange = false } = {},
) {
  root.innerHTML = `
<select class="drp-preset" aria-label="Date range preset">
  <option value=""></option>
  <option value="0">Today</option>
  <option value="1">Yesterday</option>
  <option value="7">Last 7 days</option>
  <option value="30">Last 30 days</option>
  <option value="90">Last 90 days</option>
  <option value="custom">Custom</option>
</select>
<div class="drp-custom hidden" style="margin-top:0.5rem">
  <div class="filter-field">
    <label class="filter-field-label" for="drp-from">From</label>
    <input type="date" class="drp-from" id="drp-from" />
  </div>
  <div class="filter-field" style="margin-top:0.5rem">
    <label class="filter-field-label" for="drp-to">To</label>
    <input type="date" class="drp-to" id="drp-to" />
  </div>
</div>
`;
  const placeholderOpt = root.querySelector(".drp-preset option[value='']");
  if (requireRange) {
    // A required range has no valid "empty" choice, so don't offer one.
    placeholderOpt.remove();
    defaultPreset = defaultPreset || "30";
  } else {
    placeholderOpt.textContent = placeholder;
  }

  const preset = root.querySelector(".drp-preset");
  const customEl = root.querySelector(".drp-custom");
  const fromInput = root.querySelector(".drp-from");
  const toInput = root.querySelector(".drp-to");

  if (defaultPreset) {
    preset.value = defaultPreset;
    customEl.classList.toggle("hidden", defaultPreset !== "custom");
  }

  const today = fmt(new Date());
  fromInput.max = today;
  toInput.max = today;

  const listeners = [];

  function getRange() {
    const val = preset.value;
    if (!val) {
      return { dateFrom: null, dateTo: null };
    }
    if (val === "custom") {
      return { dateFrom: fromInput.value || null, dateTo: toInput.value || null };
    }
    const end = new Date();
    const start = new Date();
    if (val === "0") {
      return { dateFrom: fmt(new Date()), dateTo: fmt(new Date()) };
    }
    if (val === "1") {
      start.setDate(start.getDate() - 1);
      end.setDate(end.getDate() - 1);
    } else {
      start.setDate(start.getDate() - parseInt(val));
    }
    return { dateFrom: fmt(start), dateTo: fmt(end) };
  }

  function notify() {
    const range = getRange();
    listeners.forEach((cb) => cb(range));
  }

  preset.addEventListener("change", () => {
    customEl.classList.toggle("hidden", preset.value !== "custom");
    if (preset.value !== "custom") {
      notify();
    }
  });

  fromInput.addEventListener("change", notify);
  toInput.addEventListener("change", notify);

  function onChange(cb) {
    listeners.push(cb);
    return () => listeners.splice(listeners.indexOf(cb), 1);
  }

  function reset() {
    preset.value = requireRange ? defaultPreset : "";
    fromInput.value = "";
    toInput.value = "";
    customEl.classList.add("hidden");
  }

  function unmount() {
    root.innerHTML = "";
    listeners.length = 0;
  }

  return { getRange, onChange, reset, unmount };
}
