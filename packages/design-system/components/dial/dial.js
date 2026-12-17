// The native select owns the value, keyboard interaction and form submission.
class DeviceDial extends HTMLElement {
    #select;
    #plate;
    #events;
    #observer = new MutationObserver(() => this.#refresh());
    #options = [];
    #drag;
    #wheel = 0;
    #lastWheel = -Infinity;

    connectedCallback() {
        this.#observer.observe(this, {
            childList: true, subtree: true, attributes: true,
            attributeFilter: ['disabled', 'selected']
        });
        this.#refresh();
    }

    disconnectedCallback() {
        this.#observer.disconnect();
        this.#detach();
    }

    #detach() {
        this.#events?.abort();
        this.#plate?.remove();
        this.#plate = this.#select = this.#drag = null;
        this.#options = [];
    }

    #refresh() {
        const select = this.querySelector(':scope > select');
        if (select !== this.#select) {
            this.#detach();
            if (!select) return;
            this.#select = select;
            this.#events = new AbortController();
            const { signal } = this.#events;
            const plate = this.#plate = document.createElement('div');
            plate.className = 'ds-dial-plate';
            plate.setAttribute('aria-hidden', 'true');
            plate.innerHTML = '<div class="ds-dial-scale"></div><div class="ds-dial-knob"><div class="ds-dial-pointer"></div></div>';
            this.append(plate);
            select.addEventListener('input', () => this.#paint(), { signal });
            select.addEventListener('change', () => this.#paint(), { signal });
            select.addEventListener('keydown', e => {
                if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
                const index = this.#index();
                const keys = new Map([
                    ['ArrowLeft', index - 1], ['ArrowRight', index + 1],
                    ['ArrowUp', index - 1], ['ArrowDown', index + 1],
                    ['Home', 0], ['End', this.#options.length - 1]
                ]);
                if (!keys.has(e.key)) return;
                e.preventDefault();
                this.#choose(keys.get(e.key));
            }, { signal });
            select.form?.addEventListener('reset', () => queueMicrotask(() => this.#paint()), { signal });
            plate.addEventListener('pointerdown', e => this.#start(e), { signal });
            plate.addEventListener('pointermove', e => this.#move(e), { signal });
            plate.addEventListener('pointerup', e => this.#end(e), { signal });
            plate.addEventListener('lostpointercapture', () => { this.#drag = null; }, { signal });
            plate.addEventListener('wheel', e => this.#scroll(e), { signal, passive: false });
        }
        if (!select) return;
        const options = [...select.options].filter(option => !option.disabled && !option.closest('optgroup[disabled]'));
        if (options.length !== this.#options.length || options.some((o, i) => o !== this.#options[i])) {
            this.#options = options;
            const marks = options.map((_, i) => {
                const mark = document.createElement('i');
                mark.style.transform = `rotate(${this.#angle(i)}deg)`;
                return mark;
            });
            this.#plate.firstElementChild.replaceChildren(...marks);
        }
        this.#paint();
    }

    #angle(index) {
        return this.#options.length < 2 ? 0 : -135 + 270 * index / (this.#options.length - 1);
    }

    #index() {
        return this.#options.indexOf(this.#select.selectedOptions[0]);
    }

    #paint() {
        if (!this.#select) return;
        const index = this.#index();
        this.#plate.style.setProperty('--angle', this.#angle(Math.max(0, index)) + 'deg');
        this.#plate.classList.toggle('is-empty', index < 0);
        const marks = this.#plate.firstElementChild.children;
        for (let i = 0; i < marks.length; i++) marks[i].classList.toggle('lit', i === index);
    }

    #choose(index) {
        if (!this.#select || this.#select.matches(':disabled')) return;
        const option = this.#options[Math.max(0, Math.min(index, this.#options.length - 1))];
        if (!option || option.selected) return;
        const select = this.#select;
        select.selectedIndex = option.index;
        select.dispatchEvent(new Event('input', { bubbles: true }));
        select.dispatchEvent(new Event('change', { bubbles: true }));
    }

    #start(e) {
        if (e.button !== 0 || !e.isPrimary || this.#select.matches(':disabled')) return;
        e.preventDefault();
        this.#select.focus({ preventScroll: true });
        const rect = this.#plate.getBoundingClientRect();
        const x = rect.left + rect.width / 2;
        const y = rect.top + rect.height / 2;
        this.#drag = {
            id: e.pointerId, x, y, startX: e.clientX, startY: e.clientY,
            vertical: Math.hypot(e.clientX - x, e.clientY - y) < rect.width * 0.2,
            size: rect.width, index: Math.max(0, this.#index())
        };
        this.#plate.setPointerCapture(e.pointerId);
    }

    #move(e) {
        const d = this.#drag;
        if (!d || d.id !== e.pointerId) return;
        if (!d.moved && Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < 4) return;
        d.moved = true;
        if (d.vertical) {
            const step = Math.max(12, d.size / Math.max(1, this.#options.length - 1));
            this.#choose(d.index + Math.round((d.startY - e.clientY) / step));
        } else {
            this.#point(e);
        }
    }

    #point(e) {
        const d = this.#drag;
        const dx = e.clientX - d.x;
        const dy = e.clientY - d.y;
        if (Math.hypot(dx, dy) < d.size * 0.1) return;
        const angle = Math.atan2(dx, -dy) * 180 / Math.PI;
        if (Math.abs(angle) > 150) return;
        this.#choose(Math.round((angle + 135) / 270 * (this.#options.length - 1)));
    }

    #end(e) {
        const d = this.#drag;
        if (!d || d.id !== e.pointerId) return;
        if (!d.moved && !d.vertical) this.#point(e);
        this.#drag = null;
    }

    #scroll(e) {
        if (e.ctrlKey || !e.deltaY || this.#select.matches(':disabled') || this.#options.length < 2) return;
        e.preventDefault();
        if (e.timeStamp - this.#lastWheel > 180 || Math.sign(e.deltaY) !== Math.sign(this.#wheel)) {
            this.#wheel = 0;
        }
        this.#lastWheel = e.timeStamp;
        this.#wheel += e.deltaMode ? Math.sign(e.deltaY) * 50 : e.deltaY;
        if (Math.abs(this.#wheel) >= 50) {
            this.#choose(this.#index() + Math.sign(this.#wheel));
            this.#wheel = 0;
        }
    }
}

customElements.define('ds-dial', DeviceDial);
