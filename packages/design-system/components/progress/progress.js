// Keep the native progress element as the source of value, max and accessibility.
class SegmentedProgress extends HTMLElement {
    #observer = new MutationObserver(() => this.#render());
    #strip = document.createElement('span');

    connectedCallback() {
        this.#strip.setAttribute('aria-hidden', 'true');
        this.#strip.className = 'ds-progress-strip';
        this.append(this.#strip);
        this.#observer.observe(this, {
            childList: true, subtree: true, attributes: true,
            attributeFilter: ['value', 'max', 'segments']
        });
        this.#render();
    }

    disconnectedCallback() {
        this.#observer.disconnect();
    }

    #render() {
        const progress = this.querySelector(':scope > progress');
        if (!progress || progress.position < 0) return;

        const requested = Number(this.getAttribute('segments'));
        const count = Number.isInteger(requested) && requested > 0 && requested <= 100 ? requested : 32;
        const bars = this.#strip.children;
        if (bars.length !== count) {
            this.#strip.replaceChildren(...Array.from({ length: count }, () => document.createElement('i')));
        }

        // Compare against each threshold so only completion lights the last bar.
        for (let i = 0; i < count; i++) {
            bars[i].classList.toggle('lit', progress.position >= (i + 1) / count);
        }
    }
}

customElements.define('ds-progress', SegmentedProgress);
