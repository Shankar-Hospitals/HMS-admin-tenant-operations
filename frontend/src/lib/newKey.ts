/** A random key for one submission. `crypto.randomUUID` is missing when HMS is opened over plain http; this is not. */
export const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('')
