/** Host half: generic, user-owned Stimulus Control service. No hard-coded research project. */
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { mkdtemp, readFile, writeFile, mkdir, readdir, stat, rm, realpath } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve, dirname, basename, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol';
import { defineTool } from '@deepseek-ai/dsh-tools';
import { MemoryStore } from './src/memory.js';
import { manifest, REMOTE_METHODS } from './src/remote.js';
const exec = promisify(execFile);
const HERE = dirname(fileURLToPath(import.meta.url));
const CANDIDATES = [process.env.STIMULUS_ROOT, join(HERE, '../..'), join(HERE, '../../../p7studio')].filter(Boolean);
const ROOT = CANDIDATES.find(p => existsSync(join(p, 'data/projects'))) || CANDIDATES[0];
const PROJECTS = join(ROOT, 'data/projects');
const sha = b => createHash('sha256').update(b).digest('hex');
const slugify = s => String(s || 'project').toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '-').replace(/^-|-$/g, '').slice(0, 48) || 'project';
const dshUrl = p => `dsh-resource://file${p}`;
const normalizePng = async (p, tw = 1024, th = 1024) => {
  const code = [
    'from PIL import Image',
    'import sys',
    'p, w, h = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])',
    'im = Image.open(p).convert("RGB")',
    'if im.size != (w, h):',
    '    r = min(w / im.width, h / im.height)',
    '    nw, nh = max(1, int(round(im.width * r))), max(1, int(round(im.height * r)))',
    '    im2 = im.resize((nw, nh), Image.LANCZOS)',
    '    c = Image.new("RGB", (w, h), (255, 255, 255))',
    '    c.paste(im2, ((w - nw) // 2, (h - nh) // 2))',
    '    im = c',
    'im.save(p, "PNG")'
  ].join('\n');
  try { await exec('python3', ['-c', code, p, String(tw), String(th)], { timeout: 60000 }); }
  catch (e) { console.error('[stimulus] PNG normalize failed', String(e.message || e)); }
};
const uniqueSlug = async (base) => { let s=slugify(base), i=2; while (existsSync(join(PROJECTS,s))) s=slugify(base)+'-'+i++; return s; };
class StimulusService extends TypertRemoteService {
  _providers = new Map(); _uploads = new Map(); _memories = new Map();
  constructor(ctx) { super(ctx, 'stimulus'); this.ctx = ctx; }
  async _json(p, d) { try { return JSON.parse(await readFile(p, 'utf8')); } catch { return d; } }
  async checkEnv() {
    const out = { python: { ok: false, version: '', note: '' }, mods: {}, checkedAt: new Date().toISOString() };
    const code = "import sys,json\nr={'python':sys.version.split()[0],'mods':{}}\nfor m in ['PIL','numpy','openpyxl']:\n    try:\n        mod=__import__(m); r['mods'][m]=getattr(mod,'__version__','ok')\n    except Exception:\n        r['mods'][m]=None\nprint(json.dumps(r))";
    try { const { stdout } = await exec('python3', ['-c', code], { timeout: 20000 });
      const j = JSON.parse(String(stdout).trim()); out.python = { ok: true, version: j.python || '' }; out.mods = j.mods || {};
    } catch (e) { const msg = String((e && (e.stderr || e.message)) || e);
      out.python = { ok: false, version: '', note: /ENOENT/i.test(msg) ? '找不到 python3' : msg.slice(0, 140) }; }
    return out;
  }
  async _py(args, timeout = 60000) {
    try { return await exec('python3', args, { timeout }); }
    catch (e) {
      const msg = String((e && (e.stderr || e.message)) || e);
      if (/ModuleNotFoundError|No module named/i.test(msg)) throw new Error('本机 python3 缺依赖（需要 Pillow / numpy / openpyxl）：先 pip install -r requirements.txt，或用 scripts/ 下的 CLI 在外部跑。原始信息：' + msg.slice(0, 160));
      if (/ENOENT/i.test(msg)) throw new Error('找不到 python3。审计与 Excel 解析需要本机 Python 3；也可用 scripts/ 下的 CLI 在外部运行。');
      throw e;
    }
  }
  _dir(project) {
    const s = String(project || '');
    if (!s || s === '.' || s.includes('/') || s.includes('\\') || s.includes('..')) throw new Error('非法的项目名：' + s);
    const full = resolve(PROJECTS, s);
    if (!full.startsWith(resolve(PROJECTS) + sep)) throw new Error('拒绝访问项目目录之外的路径：' + s);
    return full;
  }
  _mem(project) { if (!this._memories.has(project)) this._memories.set(project, new MemoryStore(ROOT, this._dir(project))); return this._memories.get(project); }
  _images(project, meta) { const p = (meta || {}).image_dir; if (p) return p.startsWith('/') ? p : join(ROOT, p); return join(this._dir(project), 'outputs'); }
  async _meta(project) { return this._json(join(this._dir(project), 'project.json'), null); }

  async exportManifest(sessionId, project) {
    const d = this._dir(project); const spec = await this._json(join(d, 'spec.json'), { images: [] }); const reviews = await this._json(join(d, 'reviews.json'), {}); const meta = await this._meta(project) || {};
    const imageDir = this._images(project, meta); const rows = [];
    for (const it of (spec.images || [])) {
      const r = reviews[it.id] || {}; let f = join(this._dir(project), 'outputs', `${it.id}.png`); if (!existsSync(f)) f = join(imageDir, `${it.id}.png`);
      const has = existsSync(f);
      rows.push({ ...it, decision: r.decision || 'pending', reason: r.reason || '', attempts: (r.attempts || []).length, file: has ? f : '', sha256: has ? sha(await readFile(f)) : '' });
    }
    return { project, name: meta.name || project, brief: meta.brief || '', appendix: (meta.variables && meta.variables._appendix) || '', exportedAt: new Date().toISOString(), images: rows, memory: await this._mem(project).all() };
  }
  async getMemory(sessionId, project) {
    const m = this._mem(project); const all = await m.all(); const ctx = await m.context(12);
    return { project, global: all.global || [], projectEntries: all.project || [], context: ctx, counts: { global: (all.global || []).length, project: (all.project || []).length } };
  }
  async remember(sessionId, project, scope = 'project', text, kind = 'note') { const e = await this._mem(project).remember({ scope, text, kind, source: 'user' }); return { entry: e, memory: await this.getMemory(sessionId, project) }; }
  async forget(sessionId, project, scope, id) { await this._mem(project).forget(scope, id); return this.getMemory(sessionId, project); }
  async pinMemory(sessionId, project, scope, id, pinned) { await this._mem(project).pin(scope, id, pinned); return this.getMemory(sessionId, project); }
  async exportMemory(sessionId, project) { return this._mem(project).export(); }
  async importMemory(sessionId, project, data) { await this._mem(project).import(data || {}); return this.getMemory(sessionId, project); }
  async listProjects() {
    let names = []; try { names = await readdir(PROJECTS); } catch {}
    const out = [];
    for (const n of names) { const m = await this._meta(n); if (m) { const sp = await this._json(join(PROJECTS, n, 'spec.json'), { images: [] }); out.push({ slug: n, name: m.name || n, brief: m.brief || '', total: (sp.images || []).length, pilot_approved: !!m.pilot_approved, sample: !!m.sample }); } }
    return out;
  }
  async deleteProject(sessionId, project) {
    const slug = String(project || '');
    if (!slug || slug.includes('/') || slug.includes('\\') || slug.includes('..') || slug === '.') throw new Error('非法的项目名：' + slug);
    const dir = this._dir(slug);
    if (!existsSync(dir)) throw new Error('项目不存在：' + slug);
    const meta = await this._meta(slug) || {};
    const real = await realpath(dir); const root = await realpath(PROJECTS);
    if (!real.startsWith(root + sep)) throw new Error('拒绝删除项目目录之外的路径');
    const files = await readdir(dir).catch(() => []);
    await rm(dir, { recursive: true, force: true });
    this._memories.delete(slug);
    return { removed: slug, name: meta.name || slug, files: files.length, dir: real };
  }
  async getState(sessionId, project) {
    const d = this._dir(project); const spec = await this._json(join(d, 'spec.json'), { images: [] }); const reviews = await this._json(join(d, 'reviews.json'), {}); const meta = await this._meta(project) || {}; const imageDir = this._images(project, meta);
    const rows = [];
    for (const it of spec.images || []) {
      const id = String(it.id); const r = reviews[id] || {}; let p = join(d, 'outputs', `${id}.png`); if (!existsSync(p)) p = join(imageDir, `${id}.png`); const exists = existsSync(p);
      rows.push({ id, spec: it, decision: r.decision || 'pending', reason: r.reason || '', audit: r.audit || null, attempts: (r.attempts || []).length, image_url: exists ? dshUrl(p) : null });
    }
    const count = dec => rows.filter(r => r.decision === dec).length;
    return { project, name: meta.name || project, brief: meta.brief || '', dir: imageDir, total: rows.length, accepted: count('accepted'), pending: count('pending'), review: count('review'), rejected: count('rejected'), assets: new Set(spec.images.map(i => i.role === 'person' && i.name ? `person:${i.name}` : `${i.role}:${(i.desc || '').slice(0, 120)}`)).size, pilot_approved: !!meta.pilot_approved, variables: meta.variables || {}, jobs: rows };
  }
  async createProject(sessionId, name, brief, count = 4, roles = ['person', 'scene', 'object'], style = '黑白铅笔线稿', shotList = '') {
    brief = String(brief || '').trim(); if (!brief) throw new Error('请先填写“目标说明”，这是必填项');
    const slug = await uniqueSlug(name || brief); const d = this._dir(slug); await mkdir(d, { recursive: true });
    const n = Math.max(1, Math.min(500, Number(count) || 4));
    const shots = String(shotList || '').split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    const imgs = Array.from({ length: n }, (_, i) => ({ id: `S${i + 1}`, role: roles[i % Math.max(1, roles.length)] || 'object', name: '', desc: shots[i] || `${brief}（第 ${i + 1} 张，${roles[i % Math.max(1, roles.length)] || 'object'}）`, tags: [roles[i % Math.max(1, roles.length)] || 'object'] }));
    await writeFile(join(d, 'spec.json'), JSON.stringify({ project: name || 'untitled', brief, images: imgs }, null, 1));
    await writeFile(join(d, 'reviews.json'), JSON.stringify(Object.fromEntries(imgs.map(x => [x.id, { decision: 'pending', reason: '', attempts: [] }])), null, 1));
    await writeFile(join(d, 'project.json'), JSON.stringify({ name: name || '未命名项目', brief, created: new Date().toISOString(), spec_count: n, pilot_approved: false, variables: { style, roles }, sample: false }, null, 1));
    await this._mem(slug).remember({ scope: 'project', text: '目标：' + brief, kind: 'goal', source: 'goal' });
    await this._mem(slug).remember({ scope: 'global', text: '风格偏好：' + String(style || ''), kind: 'style', source: 'project' }).catch(() => {});
    return this.getState(sessionId, slug);
  }
  async createProjectFromExcel(sessionId, name, brief, uploadId, mapping = {}, sheet = '') {
    brief = String(brief || '').trim(); if (!brief) throw new Error('请先填写“目标说明”，这是必填项');
    const src = this._uploads.get(uploadId); if (!src) throw new Error('Excel 上传已过期，请重新上传');
    const slug = await uniqueSlug(name || 'excel-project'); const d = this._dir(slug); await mkdir(d, { recursive: true });
    const td = await mkdtemp(join(tmpdir(), 'stimulus-map-')); const mapPath = join(td, 'mapping.json'); const specPath = join(td, 'spec.json');
    await writeFile(mapPath, JSON.stringify(mapping || {}));
    const { stdout } = await this._py([join(HERE, 'scripts/excel_to_spec.py'), '--file', src, '--sheet', String(sheet || ''), '--mapping', mapPath, '--brief', brief, '--name', name || 'imported', '--out', specPath], 60000);
    const j = JSON.parse(stdout); if (!j.ok) throw new Error(j.error || 'mapping failed');
    const spec = await this._json(specPath, { images: [] });
    await writeFile(join(d, 'spec.json'), JSON.stringify(spec, null, 1));
    await writeFile(join(d, 'reviews.json'), JSON.stringify(Object.fromEntries(spec.images.map(x => [x.id, { decision: 'pending', reason: '', attempts: [] }])), null, 1));
    await writeFile(join(d, 'project.json'), JSON.stringify({ name: name || 'Excel 项目', brief, created: new Date().toISOString(), spec_count: spec.images.length, pilot_approved: false, variables: {}, sample: false, source: 'excel' }, null, 1));
    await this._mem(slug).remember({ scope: 'project', text: '目标：' + brief, kind: 'goal', source: 'excel' }).catch(() => {});
    await this._mem(slug).remember({ scope: 'project', text: 'Excel 列映射：' + JSON.stringify(mapping || {}), kind: 'reference', source: 'excel' }).catch(() => {});
    return this.getState(sessionId, slug);
  }
  async saveVariables(sessionId, project, variables = {}) { const m = await this._meta(project); if (!m) throw new Error('project not found'); m.variables = { ...(m.variables || {}), ...(variables || {}) }; await writeFile(join(this._dir(project), 'project.json'), JSON.stringify(m, null, 1)); return this.getState(sessionId, project); }
  async approvePilot(sessionId, project) { const m = await this._meta(project); if (!m) throw new Error('project not found'); { const st = await this.getState(sessionId, project); if (!st.jobs.some(j => j.image_url)) throw new Error('还没有任何图片：先生成 4 张 pilot，再点通过'); } m.pilot_approved = true; await writeFile(join(this._dir(project), 'project.json'), JSON.stringify(m, null, 1)); return this.getState(sessionId, project); }
  async decide(sessionId, project, id, decision, reason = '') { if (!['accepted', 'rejected', 'pending'].includes(decision)) throw new Error('未知的决策：' + decision); const d = this._dir(project); const r = await this._json(join(d, 'reviews.json'), {}); r[id] = { ...(r[id] || {}), decision, reason }; await writeFile(join(d, 'reviews.json'), JSON.stringify(r, null, 1)); if (decision === 'rejected' && reason) await this._mem(project).remember({ scope: 'project', text: `退回 ${id}：${reason}`, kind: 'decision', source: 'review' }).catch(() => {}); return this.getState(sessionId, project); }
  async importExcel(sessionId, filename, base64) { if (!base64) throw new Error('empty Excel'); const dir = await mkdtemp(join(tmpdir(), 'stimulus-')); const p = join(dir, filename || 'upload.xlsx'); await writeFile(p, Buffer.from(base64.replace(/^data:.*,/, ''), 'base64')); const { stdout } = await this._py([join(HERE, 'scripts/excel_preview.py'), p], 30000); const preview = JSON.parse(stdout); preview.file = filename; preview.uploadId = sha(await readFile(p)); this._uploads.set(preview.uploadId, p); return preview; }
  async audit(sessionId, project) {
    const d = this._dir(project); const meta = await this._meta(project) || {}; const spec = join(d, 'spec.json'); const imageDir = this._images(project, meta); const out = join(d, 'audit');
    // If a project has no image dir, audit its outputs as images (copy references not needed; read outputs directly)
    const src = imageDir;
    const args = [join(HERE, 'scripts/audit.py'), '--spec', spec, '--images', src, '--out', out];
    const refDir = join(d, 'reference'); const refs = await readdir(refDir).catch(() => []); for (const f of refs.filter(x => /\.(png|jpg|jpeg)$/i.test(x))) args.push('--reference', join(refDir, f));
    const { stdout } = await this._py(args, 60000); const j = await this._json(join(out, 'audit.json'), { counts: {}, rows: [] });
    const r = await this._json(join(d, 'reviews.json'), {}); for (const row of j.rows || []) { if (r[row.id]) r[row.id].audit = { status: row.status, mean: row.mean, contrast: row.contrast, findings: row.findings }; } await writeFile(join(d, 'reviews.json'), JSON.stringify(r, null, 1));
    const warns = (j.rows || []).filter(x => x.status !== 'PASS').map(x => x.id + ':' + x.findings).slice(0, 8);
    if (warns.length) await this._mem(project).remember({ scope: 'project', text: '审计 WARN：' + warns.join('; '), kind: 'audit', source: 'audit' }).catch(() => {});
    return { counts: j.counts || {}, rows: j.rows || [], stdout };
  }
  async useBuiltinReference(sessionId, project) {
    const src = join(HERE, 'assets/exemplars'); const dir = join(this._dir(project), 'reference'); await mkdir(dir, { recursive: true });
    const files = [];
    for (const f of await readdir(src)) {
      if (!/\.(png|jpg|jpeg)$/i.test(f)) continue;
      const target = f.replace(/\.(png|jpg|jpeg)$/i, '_builtin.png');
      await writeFile(join(dir, target), await readFile(join(src, f))); files.push(target);
    }
    await this._mem(project).remember({ scope: 'project', text: '使用内置模范图：' + files.join(', '), kind: 'reference', source: 'builtin' }).catch(() => {}); return { files, source: 'builtin' };
  }
  async setReference(sessionId, project, filename, base64) { if (!base64) throw new Error('empty reference'); const dir = join(this._dir(project), 'reference'); await mkdir(dir, { recursive: true }); const safe = String(filename || 'reference.png').replace(/[^A-Za-z0-9_.-]/g, '_'); await writeFile(join(dir, safe), Buffer.from(base64.replace(/^data:.*,/, ''), 'base64')); return { saved: safe, files: (await readdir(dir)).filter(f => /\.(png|jpg|jpeg)$/i.test(f)) }; }
  async getImage(sessionId, project, id) { const meta = await this._meta(project) || {}; let p = join(this._dir(project), 'outputs', `${id}.png`); if (!existsSync(p)) p = join(this._images(project, meta), `${id}.png`); if (!existsSync(p)) throw new Error(`no image: ${id}`); return `data:image/png;base64,${(await readFile(p)).toString('base64')}`; }

  async generateReference(sessionId, project, role = 'global', prompt = '', count = 1) {
    const prov = this._providers.get(sessionId);
    if (!prov) throw new Error('请先在 API 通道填写 base_url / model / 你自己的 key');
    const dir = join(this._dir(project), 'reference'); await mkdir(dir, { recursive: true });
    const n = Math.max(1, Math.min(3, Number(count) || 1));
    const prefix = ['person','scene','object'].includes(role) ? role : 'global';
    const style = String(prompt || '').trim() || '黑白铅笔线稿，清新治愈，纯白背景，平静表情，无文字无水印';
    const results = [];
    for (let i = 1; i <= n; i++) {
      const p = `${prefix}_auto_${i}.png`;
      try {
        const res = await fetch(prov.baseUrl.replace(/\/$/, '') + '/images/generations', { method: 'POST', headers: { Authorization: `Bearer ${prov.apiKey}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ model: prov.model, prompt: style, size: '1024x1024', n: 1 }) });
        if (!res.ok) throw new Error(`HTTP ${res.status}: ${(await res.text()).slice(0,160)}`);
        const j = await res.json(); const url = j?.data?.[0]?.url; if (!url) throw new Error('no image url');
        const buf = Buffer.from(await (await fetch(url)).arrayBuffer()); await writeFile(join(dir, p), buf); await normalizePng(join(dir, p)); results.push({ file: p, ok: true, sha256: sha(await readFile(join(dir, p))) });
      } catch (e) { results.push({ file: p, ok: false, error: String(e.message || e) }); }
    }
    return { results, files: (await readdir(dir)).filter(f => /\.(png|jpg|jpeg)$/i.test(f)) };
  }
  async getReferenceImage(sessionId, project, filename) {
    const p = join(this._dir(project), 'reference', String(filename || '').replace(/[^A-Za-z0-9_.-]/g, '_'));
    if (!existsSync(p)) throw new Error('reference not found');
    return `data:image/png;base64,${(await readFile(p)).toString('base64')}`;
  }
  _normalizeBase(baseUrl) {
    let b = String(baseUrl || '').trim();
    if (!b) throw new Error('请填写 API Base URL（例如 https://host/v1）');
    b = b.replace(/\/+$/, '');
    if (/\/images\/generations$/i.test(b)) b = b.replace(/\/images\/generations$/i, '');
    if (!/^https?:\/\//i.test(b)) throw new Error('API URL 必须是 http:// 或 https:// 开头');
    return b;
  }
  async testProvider(sessionId, baseUrl, model, apiKey) {
    const b = this._normalizeBase(baseUrl);
    if (!apiKey || String(apiKey).length < 8) throw new Error('请填写 API key');
    const endpoint = b + '/images/generations';
    let reachable = false, note = 'URL 格式有效；未生成图片';
    try {
      const ctrl = new AbortController(); const timer = setTimeout(() => ctrl.abort(), 5000);
      const r = await fetch(b, { method: 'GET', signal: ctrl.signal, headers: { Authorization: `Bearer ${apiKey}` } }); clearTimeout(timer); reachable = true; note = `URL 可达（HTTP ${r.status}）；未生成图片`;
    } catch (e) { note = 'URL 格式有效，但当前无法连通；仍可保存后重试：' + String(e.message || e).slice(0, 100); }
    return { ok: true, baseUrl: b, endpoint, model: model || '未填', reachable, note };
  }
  async setProvider(sessionId, baseUrl, model, apiKey) {
    const b = this._normalizeBase(baseUrl); if (!apiKey || String(apiKey).length < 8) throw new Error('请填写你自己的 API key'); this._providers.set(sessionId, { baseUrl: b, model: model || 'Doubao-Seedream-5.0-Pro', apiKey }); return { configured: true, baseUrl: b, endpoint: b + '/images/generations', model: model || 'Doubao-Seedream-5.0-Pro' }; }
  _sizeFor(meta) {
    const v = (meta && meta.variables) || {}; const en = v._enabled || {};
    const a = (en.aspect !== false && v.aspect) ? String(v.aspect) : '1:1';
    return a === '4:3' ? '1152x864' : a === '16:9' ? '1280x720' : '1024x1024';
  }
  _varDirective(meta) {
    const v = (meta && meta.variables) || {}; const en = v._enabled || {};
    const on = k => v[k] != null && v[k] !== '' && en[k] !== false;
    const bits = [];
    bits.push('风格：' + (on('style') ? v.style : '黑白铅笔线稿'));
    bits.push('背景：' + (on('background') ? v.background : '纯白'));
    const map = { aspect: '画幅', badge: '名牌位置', contrast: '对比度', expression: '表情', object: '物品占比', scene: '场景强度', clothing: '服装', hair: '发型', glasses: '眼镜', age: '年龄' };
    for (const k of Object.keys(map)) if (on(k)) bits.push(map[k] + '：' + v[k]);
    return '，' + bits.join('；');
  }

  async generate(sessionId, project, ids) {
    const prov = this._providers.get(sessionId); if (!prov) throw new Error('请先在 API 通道填写 base_url / model / 你自己的 key');
    const spec = await this._json(join(this._dir(project), 'spec.json'), { images: [] }); const by = Object.fromEntries(spec.images.map(i => [String(i.id), i]));
    const state = await this.getState(sessionId, project); const list = ids && ids.length ? ids : state.jobs.filter(j => !j.image_url).slice(0, 4).map(j => j.id);
    if (!state.pilot_approved && list.length > 4) throw new Error('pilot 未通过，最多先生成 4 张');
    const out = join(this._dir(project), 'outputs'); await mkdir(out, { recursive: true });
    const memory = await this._mem(project).promptText(6).catch(() => '');
    const meta = await this._meta(project) || {}; const directive = this._varDirective(meta); const size = this._sizeFor(meta);
    const one = async (id) => {
      const it = by[id]; if (!it) return { id, ok: false, error: 'unknown id' };
      const prompt = (memory ? memory + '\n' : '') + String(it.desc || '') + directive + '，无水印。';
      const ph = sha(prompt).slice(0, 12);
      try { const res = await fetch(prov.baseUrl.replace(/\/$/, '') + '/images/generations', { method: 'POST', headers: { Authorization: `Bearer ${prov.apiKey}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ model: prov.model, prompt, size, n: 1 }) }); if (!res.ok) throw new Error(`HTTP ${res.status}: ${(await res.text()).slice(0, 160)}`); const j = await res.json(); const url = j?.data?.[0]?.url; if (!url) throw new Error('no image url'); const buf = Buffer.from(await (await fetch(url)).arrayBuffer()); await writeFile(join(out, `${id}.png`), buf); const [tw, th] = String(size).split('x').map(Number); await normalizePng(join(out, `${id}.png`), tw || 1024, th || 1024); return { id, ok: true, size, sha256: sha(await readFile(join(out, `${id}.png`))), file: join(out, `${id}.png`), promptHash: ph }; } catch (e) { return { id, ok: false, error: String(e.message || e), promptHash: ph }; }
    };
    const results = await Promise.all(list.slice(0, 8).map(one));
    { const rv = await this._json(join(this._dir(project), 'reviews.json'), {}); let touched = false;
      for (const r of results) { const e = rv[r.id] || (rv[r.id] = { decision: 'pending', reason: '', attempts: [] });
        e.attempts = [...(e.attempts || []), { at: new Date().toISOString(), ok: !!r.ok, model: prov.model, size, promptHash: r.promptHash || '', error: r.ok ? '' : String(r.error || '').slice(0, 120) }].slice(-10); touched = true; }
      if (touched) await writeFile(join(this._dir(project), 'reviews.json'), JSON.stringify(rv, null, 1)); }
    if (results.some(r => r.ok)) await this._mem(project).remember({ scope: 'project', text: `生成 ${results.filter(r => r.ok).length} 张，模型 ${prov.model}，变量${directive}`, kind: 'note', source: 'generate' }).catch(() => {});
    return { results, state: await this.getState(sessionId, project), dir: out };
  }
}
Object.defineProperty(StimulusService.prototype, '@deepseek-ai/dsh-typert-protocol/remote-methods', { configurable: true, value: Object.freeze({ version: 1, methods: Object.keys(REMOTE_METHODS).map(method => ({ method, invocation: { kind: 'direct' } })) }) });
export const inject = ['typert', 'fs', 'tools', 'systemPrompt'];
export function apply(ctx) {
  const svc = new StimulusService(ctx);
  ctx.effect(() => { let n = 0, d; const go = () => { try { d = ctx.typert.register(manifest); console.info('[stimulus] typert registered:', manifest.invocations.length, 'methods'); } catch (e) { if (n++ < 20) setTimeout(go, 100); else console.error('[stimulus] typert register failed', e); } }; go(); return () => { try { d?.(); } catch {} }; }, 'stimulus: typert');
  try {
    ctx.tools.register(defineTool({ name: 'stimulus_memory_get', description: 'Read the durable global/project memory for a Stimulus Control project before generating or reviewing images.', parameters: { project: { type: 'string', required: true, description: 'Project slug.' } }, output: { schema: { type: 'object', additionalProperties: true, properties: {} }, render: (_a, v) => [{ type: 'text', text: JSON.stringify(v, null, 2) }] }, async execute(args, exec) { return svc.getMemory(exec.agent.session.id, args.project); } }));
    ctx.tools.register(defineTool({ name: 'stimulus_remember', description: 'Store a durable constraint, style, preference, decision, or note in project/global memory. Never store API keys.', parameters: { project: { type: 'string', required: true }, text: { type: 'string', required: true }, kind: { type: 'string', enum: ['goal','constraint','style','preference','decision','reference','audit','note'] }, scope: { type: 'string', enum: ['project','global'] } }, output: { schema: { type: 'object', additionalProperties: true, properties: {} }, render: (_a, v) => [{ type: 'text', text: 'remembered: ' + JSON.stringify(v.entry) }] }, async execute(args, exec) { return svc.remember(exec.agent.session.id, args.project, args.scope || 'project', args.text, args.kind || 'note'); } }));
  } catch (e) { console.error('[stimulus] tools registration failed', e); }
  try { ctx.systemPrompt.section({ name: 'tool:stimulus-memory', order: 900, text: 'For image-stimulus projects, call stimulus_memory_get before generating or reviewing, and stimulus_remember for durable constraints/preferences/decisions. Never put API keys in memory.' }); } catch {}
  return svc;
}
export { StimulusService };
