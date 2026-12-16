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
