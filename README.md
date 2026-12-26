# Woffu for Home Assistant

<p align="center">
  <img src="custom_components/woffu/brand/icon.png" alt="Woffu icon" width="128">
</p>

Custom Home Assistant integration to check and manage your [Woffu](https://woffu.com/) clock-in status from your smart home.

> This project is not affiliated with, endorsed by, or supported by Woffu. Use at your own risk.

## Features

- Clock in and out from Home Assistant.
- See whether you are currently clocked in.
- Track the time worked during the current day.
- Review today's clocking intervals and accumulated breaks.
- Track the accumulated worked time from Monday through today.
- See expected work hours for today and the full current week.
- See whether today is a workday, holiday, weekend, event or has no scheduled hours.
- Configure several Woffu accounts, each as a separate integration entry.
- Full setup from the user interface, with English, Spanish and Catalan translations.

## Requirements

- Home Assistant 2026.2 or newer.
- A Woffu account that can log in at `gtd.woffu.com`.
- Outbound internet access from your Home Assistant instance.

## Installation

### HACS (custom repository)

1. In HACS, open the three-dot menu and choose **Custom repositories**.
2. Add `https://github.com/jaaviercr/ha-woffu` as an **Integration**.
3. Install **Woffu** and restart Home Assistant.

### Manual

1. Copy the `woffu` folder into `custom_components` inside your Home Assistant configuration directory.
2. Restart Home Assistant.

## Configuration

1. Go to **Settings > Devices & Services > Add Integration** and search for **Woffu**.
2. Enter your Woffu username and password.

To add another account, repeat the process with different credentials. Each account creates its own device and entities.

Use **Configure** on the integration to change the polling interval in minutes. The default and minimum are 1 minute.
The weekly sensors refresh diary history and expected schedules every 6 hours by default. Use **Configure** to change that interval; the minimum is 1 hour. Worked time today continues to follow the regular polling interval.

If your password changes, Home Assistant asks you to re-authenticate. You can also use **Reconfigure** to update the credentials yourself.

## Entities

Each account creates one device with the following entities:

| Entity | Type | Description |
| --- | --- | --- |
| Clock in | `switch` | Turn on to clock in, turn off to clock out. |
| Worked time today | `sensor` | Hours worked during the current day, as a decimal value. Includes `work_intervals` and `sign_count` attributes. |
| Break time today | `sensor` | Completed breaks between clock-out and the next clock-in, in decimal hours. |
| Worked time this week | `sensor` | Worked hours from Monday through today, with a `daily_worked_hours` breakdown. |
| Expected work time today | `sensor` | Hours Woffu expects you to work today. Includes the original schedule hours and day flags as attributes. |
| Expected work time this week | `sensor` | Sum of expected hours for the complete Monday–Sunday week, with daily expected and scheduled hours, and a `daily_day_types` attribute with each day's classification (same values as *Day type today*). |
| Day type today | `sensor` | One of `laborable`, `festivo`, `fin de semana`, `evento` or `sin jornada`; includes Woffu's diary name and flags. |

Duration sensors report hours, not minutes. For example, `4.5` means four hours and thirty minutes. An unfinished interval appears with a `null` exit. Break time includes completed pauses only; a current, unfinished pause is not counted.
The weekly sensor is unavailable until all closed days have been retrieved successfully. If a later refresh fails, it retains the last complete total and marks its `history_stale` attribute as `true`.
Expected schedule sensors retain their last complete weekly data if a refresh fails and mark `schedule_stale` as `true`. Weekly expected hours use Woffu's `HoursToWork` value for all seven days; `schedule_hours` attributes show the underlying `ScheduleHours`, which can differ on holidays.

The calculation preserves the seconds returned by Woffu for each sign. Home Assistant stores that precision, but its standard duration display commonly shows only hours and minutes.

The integration rejects malformed API responses instead of treating them as an empty workday. Clocking operations are also serialized so that simultaneous commands cannot both make a decision from the same remote state.

## Dashboard cards

Two example cards are provided. Replace the example entity IDs with your own.

### Today's progress chip

This example shows today's worked time with a daily progress background and a thin weekly progress bar. Each turns green when its expected hours are reached.

**Requirements:**

- [Mushroom cards](https://github.com/piitaya/lovelace-mushroom)
- [card-mod](https://github.com/thomasloven/lovelace-card-mod)

Both are frontend resources that can be installed through [HACS](https://hacs.xyz/).

![Chip card showing in progress, clocked in, and goal reached states](docs/images/chip-card.png)

The image shows three states: in progress, clocked in (orange icon) and goal reached (green).

The card is visible from 07:00 to 19:00 when the day type is `laborable`, or whenever you are clocked in. If the day-type sensor is unavailable, the card is only visible while clocked in. If an expected-hours sensor is unavailable or reports zero, its progress calculation falls back to 8.5 hours for the day or 40 hours for the week.

The conditional chip has no conditions of its own; card visibility is controlled below. This structure may allow Mushroom's visual editor to open while retaining the nested card-mod styles. Edit those styles in YAML and verify the result with your versions of Mushroom and card-mod.

```yaml
type: custom:mushroom-chips-card
chips:
  - type: conditional
    conditions: []
    chip:
      type: template
      entity: sensor.woffu_user_worked_time_today
      icon: mdi:briefcase
      tap_action:
        action: more-info
        entity: switch.woffu_user_clock_in
      content: |-
        {% set minutes = (states(entity) | float(0) * 60) | round(0) | int %}
        {{ '%02d:%02d' | format(minutes // 60, minutes % 60) }}
      card_mod:
        style: |
          ha-card {
            {% set today = states(config.entity) | float(0) %}
            {% set week = states('sensor.woffu_user_worked_time_this_week') | float(0) %}
            {% set today_target = states('sensor.woffu_user_expected_work_time_today') | float(0) %}
            {% set week_target = states('sensor.woffu_user_expected_work_time_this_week') | float(0) %}

            {% set today_target = 8.5 if today_target <= 0 else today_target %}
            {% set week_target = 40 if week_target <= 0 else week_target %}

            {% set today_progress = [[today / today_target * 100, 0] | max, 100] | min %}
            {% set week_progress = [[week / week_target * 100, 0] | max, 100] | min %}
            {% set today_color = '76, 175, 80' if today >= today_target else '75, 163, 255' %}
            {% set week_color = '#4CAF50' if week >= week_target else '#FFB74D' %}
            {% set clocked_in = is_state('switch.woffu_user_clock_in', 'on') %}

            position: relative;
            overflow: hidden;
            border: none !important;
            box-shadow: none !important;
            --color: {{ 'orange' if clocked_in else 'var(--primary-text-color)' }} !important;

            background:
              linear-gradient(
                to right,
                {{ week_color }} {{ week_progress }}%,
                rgba(128, 128, 128, 0.3) {{ week_progress }}%
              ) bottom / 100% 4px no-repeat,
              linear-gradient(
                to right,
                rgba({{ today_color }}, 0.35) {{ today_progress }}%,
                var(--ha-card-background, var(--card-background-color)) {{ today_progress }}%
              ) !important;
          }

          ha-card::after {
            content: "Woffu";
            position: absolute;
            top: 2px;
            right: 17px;
            font-size: 10px;
            opacity: 0.7;
            pointer-events: none;
            z-index: 2;
          }

          .content {
            margin-top: 8px;
            margin-right: 5px;
            font-size: 39px;
            position: relative;
            z-index: 2;
          }

          mushroom-chip-icon {
            position: relative;
            z-index: 2;
          }

visibility:
  - condition: or
    conditions:
      - condition: and
        conditions:
          - condition: time
            after: "07:00:00"
            before: "19:00:00"
          - condition: state
            entity: sensor.woffu_user_day_type_today
            state: laborable
      - condition: state
        entity: switch.woffu_user_clock_in
        state: "on"
```

### Weekly summary card

This card shows the week's total against the expected hours and one progress bar per day, with today's accumulated break time right below today's bar. Each day is marked as completed (✅), in progress (🔄), behind (⚠️), upcoming (⏳) or without data (❓). Holidays, weekends and events are dimmed, labelled with their day type instead of a bar, and their day name is shown in red. It uses the `daily_worked_hours` attribute of the weekly worked-time sensor and the `daily_expected_hours` and `daily_day_types` attributes of the weekly expected-time sensor. The break time is optional: if its sensor is unavailable or the break is 00:00, it is simply hidden. On a day without scheduled hours, the card shows a dash instead of the worked time; if you are clocked in today (clock-in switch on), it shows the worked time instead, even when it is 00:00.

**Requirements:**

- [button-card](https://github.com/custom-cards/button-card), installed as a frontend resource (for example through [HACS](https://hacs.xyz/)).

![Weekly summary card with a progress bar per day](docs/images/weekly-card.png)

The card can only be edited in YAML. The card text is in Spanish; edit the `names`, `months` and `icons` constants and the literal strings in the template to translate it. If a required sensor is unavailable, the card shows a warning instead of the bars.

```yaml
type: custom:button-card
entity: sensor.woffu_user_worked_time_this_week
triggers_update:
  - sensor.woffu_user_expected_work_time_this_week
  - sensor.woffu_user_break_time_today
  - switch.woffu_user_clock_in
show_icon: false
show_name: false
show_state: false
tap_action:
  action: more-info
variables:
  worked: sensor.woffu_user_worked_time_this_week
  expected: sensor.woffu_user_expected_work_time_this_week
  rest: sensor.woffu_user_break_time_today
  clock: switch.woffu_user_clock_in
  green: "#4CAF50"
  blue: "#4BA3FF"
  orange: "#FFB74D"
  red: "#FF5252"
custom_fields:
  week: |
    [[[
      const W = states[variables.worked];
      const E = states[variables.expected];
      const bad = (s) => !s || ['unknown', 'unavailable'].includes(s.state);
      if (bad(W) || bad(E)) {
        return '<div style="padding:8px;opacity:.7">⚠️ Sensores de Woffu no disponibles. Revisa los IDs en <b>variables</b>.</div>';
      }

      const daily = W.attributes.daily_worked_hours || {};
      const planned = E.attributes.daily_expected_hours || {};
      const types = E.attributes.daily_day_types || {};
      const icons = {'laborable': '💼', 'festivo': '🎉', 'fin de semana': '🛌', 'evento': '📌', 'sin jornada': '💤'};
      const names = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
      const months = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
      const pad = (n) => String(n).padStart(2, '0');
      const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      const hm = (h) => { const m = Math.round(h * 60); return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`; };
      const fill = (pct, color) => `<div style="height:8px;border-radius:4px;background:rgba(128,128,128,.25);overflow:hidden"><div style="width:${pct}%;height:100%;border-radius:4px;background:${color}"></div></div>`;

      const now = new Date();
      const todayKey = iso(now);
      const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - ((now.getDay() + 6) % 7));
      const sunday = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 6);

      const weekWorked = Number(W.state);
      const weekExpected = Number(E.state);
      const R = states[variables.rest];
      const rest = bad(R) ? null : Number(R.state);
      const clockedIn = states[variables.clock]?.state === 'on';
      const ratio = weekExpected > 0 ? weekWorked / weekExpected : 0;
      const weekColor = ratio >= 1 ? variables.green : variables.blue;
      const remaining = Math.max(weekExpected - weekWorked, 0);
      const range = monday.getMonth() === sunday.getMonth()
        ? `${monday.getDate()} – ${sunday.getDate()} ${months[sunday.getMonth()]}`
        : `${monday.getDate()} ${months[monday.getMonth()]} – ${sunday.getDate()} ${months[sunday.getMonth()]}`;

      let out = `<div style="display:flex;justify-content:space-between;align-items:baseline">
        <div style="font-size:16px;font-weight:700">📅 Semana ${range}</div>
        <div style="font-size:20px;font-weight:700">${hm(weekWorked)} <span style="font-size:13px;font-weight:500;opacity:.7">/ ${hm(weekExpected)}</span></div>
      </div>
      <div style="height:14px;margin:10px 0 4px;border-radius:7px;background:rgba(128,128,128,.25);overflow:hidden">
        <div style="width:${Math.min(ratio * 100, 100)}%;height:100%;border-radius:7px;background:${weekColor}"></div>
      </div>
      <div style="display:flex;justify-content:space-between;font-size:12px;opacity:.75;margin-bottom:12px">
        <span>${Math.round(ratio * 100)} %</span><span>${remaining > 0 ? 'Faltan ' + hm(remaining) : '✔ Semana completada'}</span>
      </div>`;

      if (W.attributes.history_stale) {
        out += '<div style="font-size:12px;opacity:.75;margin-bottom:8px">⚠️ Histórico sin actualizar: algunos días pueden estar desfasados.</div>';
      }

      for (let i = 0; i < 7; i++) {
        const d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
        const key = iso(d);
        const type = types[key] || 'laborable';
        const offDay = type !== 'laborable';
        const exp = planned[key] || 0;
        const w = daily[key];
        const hasWork = w !== undefined && w !== null;
        const isToday = key === todayKey;
        const isFuture = key > todayKey;
        const done = hasWork && exp > 0 && Math.round(w * 60) >= Math.round(exp * 60);
        const idle = exp <= 0 && !(hasWork && w > 0);
        const live = idle && isToday && clockedIn;

        let status = '';
        let color = variables.blue;
        if (live) {
          status = '🔄';
        } else if (idle) {
          status = '';
        } else if (isFuture) {
          status = '⏳';
        } else if (done) {
          status = '✅'; color = variables.green;
        } else if (isToday) {
          status = '🔄';
        } else if (!hasWork) {
          status = '❓'; color = variables.orange;
        } else {
          status = '⚠️'; color = variables.orange;
        }

        const pct = hasWork ? (exp > 0 ? Math.min(w / exp * 100, 100) : 100) : 0;
        const middle = idle
          ? `<span style="font-size:13px;opacity:.7;white-space:nowrap">${icons[type] || '❔'} ${type.charAt(0).toUpperCase() + type.slice(1)}</span>`
          : fill(pct, color);
        const columns = 'grid-template-columns:78px minmax(0,1fr) 96px 22px;gap:10px';
        const restRow = isToday && rest !== null && Math.round(rest * 60) > 0
          ? `<div style="display:grid;${columns};margin-top:2px;font-size:11px;font-weight:400;opacity:.75">
              <div></div><div style="display:flex;justify-content:center;white-space:nowrap">☕ Descanso ${hm(rest)}</div>
            </div>`
          : '';
        const right = live ? hm(hasWork ? w : 0) : idle ? '—' : hasWork
          ? hm(w) + (exp > 0 ? ` <span style="opacity:.6">/ ${hm(exp)}</span>` : '')
          : (exp > 0 ? `— <span style="opacity:.6">/ ${hm(exp)}</span>` : '—');
        const rowStyle = [
          'padding:6px 8px', 'border-radius:10px', 'font-size:14px',
          isToday ? 'background:rgba(75,163,255,.15);font-weight:700' : '',
        ].join(';');
        const dim = idle ? 'opacity:.6;' : '';
        const dimRight = idle && !live ? 'opacity:.6;' : '';

        out += `<div style="${rowStyle}">
          <div style="display:grid;${columns};align-items:center">
            <div${offDay ? ` style="color:${variables.red}"` : ''}>${names[i]} <span style="opacity:.6;font-weight:400;font-size:12px">${pad(d.getDate())}/${pad(d.getMonth() + 1)}</span></div>
            <div style="${dim}">${middle}</div>
            <div style="${dimRight}text-align:right;font-variant-numeric:tabular-nums">${right}</div>
            <div>${status}</div>
          </div>${restRow}
        </div>`;
      }
      return out;
    ]]]
styles:
  grid:
    - grid-template-areas: '"week"'
    - grid-template-columns: 1fr
  card:
    - padding: 16px
    - border-radius: 16px
  custom_fields:
    week:
      - width: 100%
      - text-align: left
```

## How clocking works

Woffu decides whether a new sign is an entry or an exit based on the signs already recorded for the day. The API does not accept an explicit direction.

To avoid registering the opposite of what you asked for, the integration always reads your current status from Woffu immediately before sending a sign, and it sends nothing when you are already in the requested state. This makes the switch slightly slower, but it prevents an accidental clock-in when you meant to clock out.

## Services

The integration provides these entity services for its clock-in switch entities:

| Service | Description |
| --- | --- |
| `woffu.clock_in` | Clock in the selected Woffu accounts. |
| `woffu.clock_out` | Clock out the selected Woffu accounts. |
| `woffu.toggle` | Toggle clock state for the selected Woffu accounts. |

Select one or more Woffu clock-in switches as targets. For example:

```yaml
action: woffu.clock_out
target:
  entity_id: switch.woffu_user_clock_in
```

## Known limitations

- Changes made outside Home Assistant, such as clocking out from the Woffu app, appear after the next update, so up to the configured scan interval.
- Weekly history uses Woffu's date-ranged diary endpoint for closed days; these endpoints may change without notice.
- Woffu's private diary endpoint supplies the schedule and basic day flags. Specific absence-request details are not separately resolved.
- Worked time is calculated from the day's signs. An unusual or manually corrected sign sequence may produce an unexpected value.
- The integration talks to `gtd.woffu.com`. Other Woffu domains are not supported.

## Troubleshooting

Enable debug logging by adding this to `configuration.yaml` and restarting:

```yaml
logger:
  default: warning
  logs:
    custom_components.woffu: debug
```

When reporting a problem, include the Home Assistant version, the integration version and the relevant log lines. Remove your username, password, tokens and user id before sharing anything.

## Credits

Developed by JaavierCR, based on the Woffu API and the Home Assistant custom integration framework.

## License

Released under the [Apache License 2.0](LICENSE).

## Trademarks and disclaimer

Woffu is a trademark of its respective owner. This project is an independent, community-built integration and is not affiliated with, endorsed by, sponsored by, or supported by Woffu. The name is used only to describe what the integration connects to.

## Trademark Legal Notices

All product names, trademarks and registered trademarks in the images in this repository are property of their respective owners. All images in this repository are used by the Home Assistant project for identification purposes only.

The use of these names, trademarks and brands appearing in these image files does not imply endorsement.

The integration relies on the private endpoints used by the Woffu web application. Those endpoints are not a published, stable API and may change or stop working at any time. Using this integration may be subject to your agreement with Woffu and with your employer, and you are responsible for checking that. Clocking entries created through Home Assistant affect your real attendance records, so review them in Woffu. The software is provided without warranty of any kind.
