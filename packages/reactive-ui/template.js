/** Clone one HTML template and collect references scoped to this instance. */
export function template(id) {
    const source = document.getElementById(id);
    if (!(source instanceof HTMLTemplateElement)) {
        throw new Error(`Expected a <template> with id "${id}"`);
    }

    const content = source.content;
    if (content.childElementCount !== 1 ||
        [...content.childNodes].some(node => node.nodeType === Node.TEXT_NODE && node.data.trim())) {
        throw new Error(`Template "${id}" requires a single root element`);
    }

    const element = document.importNode(content.firstElementChild, true);
    const refs = Object.create(null);
    function register(node) {
        const name = node.getAttribute('ref').trim();
        if (!name) throw new Error(`Empty ref in template "${id}"`);
        if (name in refs) throw new Error(`Duplicate ref "${name}" in template "${id}"`);
        refs[name] = node;
    }

    if (element.hasAttribute('ref')) register(element);
    element.querySelectorAll('[ref]').forEach(register);
    return { element, refs };
}
