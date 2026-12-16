/** A synchronous value with independent subscriptions and immediate delivery. */
export function signal(initialValue) {
    let value = initialValue;
    let revision = 0;
    const listeners = new Set();

    function set(next) {
        if (Object.is(value, next)) return;
        value = next;
        const current = ++revision;
        for (const listener of [...listeners]) {
            // A nested set already delivered the newer value.
            if (revision !== current) break;
            if (listeners.has(listener)) listener(next);
        }
    }

    function subscribe(callback) {
        const listener = next => callback(next);
        listeners.add(listener);
        try {
            listener(value);
        } catch (error) {
            listeners.delete(listener);
            throw error;
        }
        return () => listeners.delete(listener);
    }

    return { get: () => value, set, subscribe };
}
