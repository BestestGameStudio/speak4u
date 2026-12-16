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
  Headings use D-DIN Bold and labels use D-DIN Condensed Bold. Body text and
  numeric readouts use system fonts.
- **Spacing** — Each scale step is 0.25rem. Prefer named panel and control
  variables for consistent gaps and padding.

## Bundled fonts

Keep `fonts/` alongside `styles/` when copying the package. The two WOFF2 files
are from [Datto’s D-DIN family](https://github.com/amcchord/datto-d-din).
Include the [copyright notices and SIL Open Font License](fonts/OFL-1.1.txt)
and [font log](fonts/FONTLOG.txt) when redistributing them.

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
- For a running task, use `disabled` to block activation and `aria-busy="true"`
  to signal progress. Update the label and announce the result in an adjacent
  `<output>`. Restore the label and clear the busy state in a `finally` block.
  The LED stays steady when the user prefers reduced motion.

The button requires no JavaScript for styling. With Reactive UI, bind a busy
signal to the native button properties and detach the bindings on cleanup.

```js
const stopDisabled = bind(button, 'disabled', busy);
const stopBusy = bind(button, 'ariaBusy', busy, String);
const stopLabel = bind(button, 'textContent', busy, active => active ? 'Testing…' : 'Run test');
```
