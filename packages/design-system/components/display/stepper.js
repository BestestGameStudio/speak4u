class DisplayStepper extends HTMLElement {
    connectedCallback() {
        if (this.querySelector('button')) return;
        for (const direction of ['Increase', 'Decrease']) {
            const button = document.createElement('button');
            button.type = 'button';
            button.tabIndex = -1;
            button.setAttribute('aria-label', direction);
            button.addEventListener('mousedown', event => event.preventDefault());
            button.addEventListener('click', () => {
                const input = this.querySelector('input[type="number"]');
                if (!input || input.matches(':disabled, [readonly], [step="any" i]')) return;
                input.focus({ preventScroll: true });
                const previous = input.value;
                if (direction === 'Increase') input.stepUp();
                else input.stepDown();
                if (input.value === previous) return;
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
            });
            this.append(button);
        }
    }
}

customElements.define('ds-stepper', DisplayStepper);
