/** Deterministic global/project memory. No LLM, no API keys. */
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
const MAX_GLOBAL = 80, MAX_PROJECT = 160;
const KINDS = new Set(['goal','constraint','style','preference','decision','reference','audit','note']);
const SECRET = /(cpk_|asp_|Bearer\s+[A-Za-z0-9._-]{20,}|api[_-]?key\s*[:=]\s*\S+)/i;
const norm = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 600);
const idOf = s => 'mem-' + createHash('sha256').update(s).digest('hex').slice(0, 12);
export class MemoryStore {
  constructor(root, projectDir) { this.root = root; this.projectDir = projectDir; }
  _global() { return join(this.root, 'data/memory/global.json'); }
  _project() { return join(this.projectDir, 'memory.json'); }
  async _read(p) { try { return JSON.parse(await readFile(p, 'utf8')); } catch { return { entries: [] }; } }
  async _write(p, d) { await mkdir(join(p, '..'), { recursive: true }); await writeFile(p, JSON.stringify(d, null, 1)); }
  async all() { return { global: (await this._read(this._global())).entries || [], project: (await this._read(this._project())).entries || [] }; }
  _clean(text, kind, source) {
    const t = norm(text);
    if (!t || SECRET.test(t)) throw new Error('memory text is empty or looks like a secret');
    return { id: idOf(kind + '|' + t), text: t, kind: KINDS.has(kind) ? kind : 'note', source: norm(source).slice(0, 80), created: new Date().toISOString(), pinned: false };
  }
  async remember({ scope = 'project', text, kind = 'note', source = 'user' }) {
    if (SECRET.test(String(text || ''))) throw new Error('refuse to store a secret in memory');
    const p = scope === 'global' ? this._global() : this._project();
    const d = await this._read(p); if (!d.entries) d.entries = [];
    const e = this._clean(text, kind, source);
    const same = d.entries.find(x => x.id === e.id);
    if (same) { same.created = e.created; }
    else { d.entries.push(e); }
    if (d.entries.length > (scope === 'global' ? MAX_GLOBAL : MAX_PROJECT)) d.entries = d.entries.filter(x => x.pinned).concat(d.entries.filter(x => !x.pinned)).slice(-(scope === 'global' ? MAX_GLOBAL : MAX_PROJECT));
    await this._write(p, d); return e;
  }
  async forget(scope, id) {
    const p = scope === 'global' ? this._global() : this._project(); const d = await this._read(p);
    d.entries = (d.entries || []).filter(x => x.id !== id); await this._write(p, d); return { removed: id };
  }
  async pin(scope, id, pinned = true) {
    const p = scope === 'global' ? this._global() : this._project(); const d = await this._read(p);
    const e = (d.entries || []).find(x => x.id === id); if (e) e.pinned = !!pinned; await this._write(p, d); return e || null;
  }
  async context(limit = 10) {
    const { global, project } = await this.all();
    const rank = e => (e.pinned ? 0 : 1) * 100 + ({constraint:0,style:1,goal:2,preference:3,reference:4,decision:5,audit:6,note:7}[e.kind] || 9);
    const all = project.map(e => ({...e, scope:'project'})).concat(global.map(e => ({...e, scope:'global'})));
    return all.sort((a,b) => rank(a)-rank(b) || String(b.created).localeCompare(String(a.created))).slice(0, limit);
  }
  async promptText(limit = 8) {
    const c = await this.context(limit * 2); return c.filter(e => ['goal','constraint','style','preference','reference'].includes(e.kind)).slice(0, limit).map(e => `[${e.scope}/${e.kind}] ${e.text}`).join('\n');
  }
  async contextText(limit = 10) {
    const c = await this.context(limit); return c.map(e => `[${e.scope}/${e.kind}] ${e.text}`).join('\n');
  }
  async export() { return { version: 1, exportedAt: new Date().toISOString(), ...(await this.all()) }; }
  async import(data) {
    const g = await this._read(this._global()), p = await this._read(this._project());
    for (const e of (data.global || [])) { const x = this._clean(e.text, e.kind, 'import'); if (!g.entries.some(y => y.id === x.id)) g.entries.push(x); }
    for (const e of (data.project || [])) { const x = this._clean(e.text, e.kind, 'import'); if (!p.entries.some(y => y.id === x.id)) p.entries.push(x); }
    await this._write(this._global(), g); await this._write(this._project(), p); return this.all();
  }
}
