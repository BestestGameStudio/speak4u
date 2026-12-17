async function request(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
}

const post = (url, body) => request(url, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
});

export const catalogue = () => request('/api/training');
export const status = () => request('/api/job');
export const stop = () => post('/api/stop', {});
export const upload = (folder, file) => request('/api/recordings?' + new URLSearchParams({folder, name: file.name}), {
    method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file
});

export async function follow(job, update, {keepStopped = false} = {}) {
    const id = job.id;
    while (true) {
        if (job?.id !== id) throw new Error('Another job replaced this one. Check the workspace.');
        update(job);
        if (job.status === 'done' || (keepStopped && job.status === 'stopped')) return job;
        if (job.status === 'stopped') throw new DOMException('Job stopped.', 'AbortError');
        if (job.status === 'failed') throw new Error(job.log.at(-1) || 'Job failed. Check job details.');
        await new Promise(resolve => setTimeout(resolve, 600));
        job = await status();
    }
}

export function train(params) {
    return post('/api/jobs', {action: 'train', ...params});
}

export const inventory = () => request('/api/inventory');
export const speak = params => post('/api/jobs', {action: 'speak', ...params});

export function voiceModels(adapters) {
    const paths = new Set(adapters.map(item => item.path));
    return adapters.filter(item => !item.checkpoint &&
        !(item.path.endsWith('/adapters') && paths.has(item.path.replace(/\/adapters$/, '/final_adapter'))));
}

export const voiceOption = path => new Option(path.replace(/\/(final_adapter|adapters)$/, ''), path);
export const openBook = file => request('/api/book', {method: 'POST', body: file});
export const listen = params => post('/api/jobs', {action: 'listen', ...params});
export const stopJob = id => request('/api/stop', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'If-Match': id}, body: '{}', keepalive: true
});

export const saveReading = (id, count) => request('/api/reading/save?' + new URLSearchParams({id, count}), {method: 'POST'});
