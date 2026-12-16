# Reactive UI

Three independent ES modules with no dependencies or build step. Import any
file directly in a browser module. The example assumes a button and an output
element already exist.

```js
import { signal } from './signal.js';
import { bind } from './bind.js';

const count = signal(0);

function mountCounter(button, output) {
    const detach = bind(output, 'textContent', count, n => `Clicks so far — ${n}`);
    const increment = () => count.set(count.get() + 1);
    button.addEventListener('click', increment);

    return () => {
        button.removeEventListener('click', increment);
        detach();
    };
}

const cleanup = mountCounter(document.querySelector('button'), document.querySelector('output'));
```

Call `cleanup()` when removing the counter. State can outlive the view.

- `signal(initial)` exposes `get()`, `set(value)` and `subscribe(callback)`.
  Subscribers receive the current value immediately, then synchronous updates
  when the value changes according to `Object.is`. Replace objects to signal changes.
  A nested write supersedes any pending delivery of the older value.
- `bind(target, property, source, format?)` writes to one property. It works with
  any source whose `subscribe` method returns a cleanup function. Use
  `textContent` for plain text.
- Both `subscribe` and `bind` return a function that stops that subscription.

Run `node --test` from this directory. The directory can be copied on its own.

## Reusable HTML templates

Define the markup once in the page.

```html
<template id="progress-bar">
    <div>
        <progress ref="bar" aria-label="Progress" max="100"></progress>
        <span ref="label"></span>
    </div>
</template>
```

Each call returns a detached element and a fresh set of named references.

```js
import { template } from './template.js';
import { bind } from './bind.js';
import { signal } from './signal.js';

function mountProgress(container, progress) {
    const { element, refs } = template('progress-bar');
    const stopBar = bind(refs.bar, 'value', progress);
    const stopLabel = bind(refs.label, 'textContent', progress, n => n + '%');
    container.append(element);
    return () => {
        stopBar();
        stopLabel();
        element.remove();
    };
}

const progress = signal(0);
const cleanup = mountProgress(document.body, progress);
progress.set(75);
```

Use a single root element. The root and its descendants may have unique,
nonempty `ref` names. Whitespace around names is trimmed. Avoid repeating
HTML IDs inside the template. Call cleanup before discarding a bound instance.

For the DOM tests, run `python3 -m http.server 8000 --bind 127.0.0.1` in this
directory and open [the browser test](http://127.0.0.1:8000/test/template.html).
