# Design system

Load `styles/index.css` for all three stylesheets, or link individual files.
No JavaScript, build step, external font requests, or Reactive UI dependency is required.

```html
<link rel="stylesheet" href="./styles/index.css">
<style>
    .panel {
        background: var(--ds-panel);
        color: var(--ds-text);
        box-shadow: var(--ds-bevel);
        padding: var(--ds-panel-padding);
    }
</style>
<section class="panel">
    <span class="ds-label">Input level</span>
    <output class="ds-readout">−12.4 dB</output>
</section>
```

- **Colors** — Use `--ds-panel` with `background`, and `--ds-bevel`, `--ds-inset`, or
  `--ds-glow` with `box-shadow`. Pair a lit indicator with a visible status label.
- **Typography** — Apply `.ds-heading`, `.ds-label`, `.ds-body`, or `.ds-readout`
  explicitly. Labels display uppercase. Keep case-sensitive units in readouts.
  Headings use D-DIN Bold and labels use D-DIN Condensed Bold. Readouts use
  VT323 and body text uses system fonts.
- **Spacing** — Each scale step is 0.25rem. Prefer named panel and control
  variables for consistent gaps and padding.

## Bundled fonts

Keep `fonts/` alongside `styles/` when copying the package. The two D-DIN files
are from [Datto’s D-DIN family](https://github.com/amcchord/datto-d-din).
Include the [copyright notices and SIL Open Font License](fonts/OFL-1.1.txt)
and [font log](fonts/FONTLOG.txt) when redistributing them.

LED displays use the bundled [VT323 Latin 400](https://fontsource.org/fonts/vt323)
from Fontsource 5.3.1. Include [its SIL Open Font License](fonts/VT323-OFL.txt)
alongside the font when redistributing the package.

## Buttons

Open [the interactive preview](components/button/preview.html) directly in a browser.
Load the button stylesheet after the base styles.

```html
<link rel="stylesheet" href="./components/button/button.css">
<button class="ds-button" type="button">Run test</button>
<button class="ds-button" type="button" disabled>Run test</button>
<button class="ds-button" type="button" disabled aria-busy="true">Testing…</button>
<button class="ds-button" type="button" aria-pressed="true">Monitor</button>
```

Hover, keyboard focus and a momentary press use native browser states. The
preview uses `data-preview` only to hold those states for comparison.

- For a toggle, set `aria-pressed` to `true` or `false` and keep the label stable.
  Only toggles have an LED. It lights up when pressed.
- For a running task, use `disabled` to block activation and `aria-busy="true"`
  to signal progress. Update the label and announce the result in an adjacent
  `<output>`. Restore the label and clear the busy state in a `finally` block.

The button requires no JavaScript for styling. With Reactive UI, bind a busy
signal to the native button properties and detach the bindings on cleanup.

```js
const stopDisabled = bind(button, 'disabled', busy);
const stopBusy = bind(button, 'ariaBusy', busy, String);
const stopLabel = bind(button, 'textContent', busy, active => active ? 'Testing…' : 'Run test');
```

### Cassette keys

Use a separate `ds-key-bank` with `ds-key` buttons for a flush left-edge
selector. The inner span
moves while the button’s hit area stays fixed. The host sets `aria-pressed`
to keep the active choice recessed after release.

```html
<div class="ds-key-bank" role="group" aria-label="Input">
    <button type="button" class="ds-key" aria-pressed="true"><span>Line</span></button>
    <button type="button" class="ds-key" aria-pressed="false"><span>Microphone</span></button>
</div>
```

## LED display

Open the [interactive display preview](components/display/preview.html).
After the base styles, load the display stylesheet and use the same class
on an output, a single-select dropdown or a single-line input.

```html
<link rel="stylesheet" href="./components/display/display.css">
<label for="duration">Duration</label>
<output class="ds-display" id="duration">8.00 s</output>
<label for="beats">Loop length</label>
<select class="ds-display ds-display--notch" id="beats">
    <option>8 beats</option>
    <option>16 beats</option>
</select>
<label for="tempo">Tempo (BPM)</label>
<input class="ds-display" id="tempo" type="number" value="120">
```

Add `ds-display--notch` to a select for a centered indicator. It brightens
on hover and points up while open in browsers supporting `:open`. Omit
the class for an uninterrupted display, as in the dial.

Each element uses its native `value` property. To connect a readout to Reactive
UI, use `bind(output, 'value', seconds, n => n.toFixed(2) + ' s')`. Listen for
`input` on editable controls to send changes back to the application.

### Numeric stepper

Load the display styles and add the optional stepper script once. Wrap a
number input to add the stacked controls on its right edge.

```html
<script defer src="./components/display/stepper.js"></script>
<label for="gain">Gain (dB)</label>
<ds-stepper>
    <input class="ds-display" id="gain" type="number" min="-12" max="12" step="0.5" value="0">
</ds-stepper>
```

The buttons use the input’s native step and limits. Each button press that
changes the value emits bubbling `input` and `change` events. Disabled,
read-only and `step="any"` inputs omit the buttons.

## Rotary selector

Open the [dial preview](components/dial/preview.html) in a browser. Load the
base styles, then add the dial assets once per page. The dial stylesheet
imports the display stylesheet.

```html
<link rel="stylesheet" href="./components/dial/dial.css">
<script defer src="./components/dial/dial.js"></script>
<label for="mode">Mode</label>
<ds-dial>
    <select class="ds-display" id="mode">
        <option>Input</option>
        <option selected>Mix</option>
        <option>Output</option>
    </select>
</ds-dial>
```

The readout is a native single-select dropdown. Listen for its bubbling
`change` event to switch views or apply a setting. For programmatic updates,
set the select's value and dispatch an `input` event to sync the pointer.
Without JavaScript the select remains usable.

- Drag the rim, click a tick, drag vertically from the center or scroll over
  the knob. The ends stop at the first and last enabled options.
- Use the keyboard or open the readout to pick an option directly.
- Set `--ds-dial-width` for the whole control and `--ds-dial-size` for the
  knob with its scale. Best for short lists with concise option labels.

## Segmented progress

Open the [progress preview](components/progress/preview.html) to see plain and labeled bars
through a simulated task. Load the base styles before the component.

```html
<link rel="stylesheet" href="./components/progress/progress.css">
<script defer src="./components/progress/progress.js"></script>
<ds-progress>
    <progress aria-label="Overall progress" max="100" value="50"></progress>
</ds-progress>
<ds-progress>
    <label class="ds-display" for="stage">Training</label>
    <progress id="stage" max="100" value="50"></progress>
</ds-progress>
```

The optional LED label attaches to the upper left of the bar. Use the native
label’s `for` attribute to identify its progress element and update its text
when the stage changes. The progress stylesheet imports the display styles.
Update the native progress element’s `value` directly or use Reactive UI’s
`bind(meter, 'value', percent)`. Each segment lights when its full share of
`max` is reached. Set `segments` from 1 to 100 (default 32) and adjust the
bar height with `--ds-progress-height`. Omit `value` for indeterminate tasks.
The native progress bar remains available without JavaScript, in forced colors
and when the task has no known percentage.

## Clip player

Load the base styles, player stylesheet and deferred script. The player
adds transport keys, a seek bar, elapsed and total time, mute and volume
to a native audio or video element. The optional select shares the same LED panel.
Use `<video controls playsinline>` for video. Click the picture to play or pause.
The fullscreen key keeps the transport controls visible where supported.

```html
<link rel="stylesheet" href="./components/player/player.css">
<script defer src="./components/player/player.js"></script>
<ds-player>
    <select class="ds-display ds-display--notch" aria-label="Clip">
        <option>Take 01</option>
        <option>Take 02</option>
    </select>
    <audio controls preload="metadata" src="take-01.wav"></audio>
</ds-player>
```

The host owns clip selection. On change, set the audio element’s `src` to
the selected recording and release any previous object URL. Keep native
`controls` in the markup as a fallback. The component hides them on setup.

Set `skip-seconds="10"` on `ds-player` to label the skip keys and jump ten
seconds. Without it the keys jump five seconds. For a streamed timeline, assign
an EventTarget to the player's `media` property with the usual media time,
duration, volume, mute, play/pause properties and events. An optional `stop()`
method handles the Stop key.
