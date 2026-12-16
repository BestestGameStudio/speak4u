/** Bind one writable property to a subscribable value. Returns its cleanup function. */
export function bind(target, property, source, format = value => value) {
    return source.subscribe(value => {
        target[property] = format(value);
    });
}
