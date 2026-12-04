/** Minimal schema shim for Typert wire descriptors. No external dependency. */
const schema = (check) => ({ parse: (v) => { if (check && !check(v)) throw new Error('invalid value'); return v; } });
export const z = { string: () => schema(v => typeof v === 'string'), unknown: () => schema(null), any: () => schema(null) };
