/* 轻量类 Excel 表格组件：录入表格与录入记录共用。
 * 支持：方向键/Enter/Tab 导航、Shift 扩展选区、Ctrl+A/C/V/X/Z/Y、
 * Delete 清空/删行、表头筛选、排序、右键菜单、整块粘贴、自动扩展行。
 * 纯前端实现，无外部依赖，适合内网部署。
 */
class GridTable {
  constructor(cfg) {
    this.mount = typeof cfg.mount === 'string' ? document.getElementById(cfg.mount) : cfg.mount;
    this.columns = cfg.columns || [];
    this.rows = cfg.rows || [];
    this.editable = cfg.editable !== false;
    this.keyField = cfg.keyField || null;
    this.onChange = cfg.onChange || (() => {});
    this.onRender = cfg.onRender || null;  // 渲染后回调，用于联动合计栏
    this.onCellChange = cfg.onCellChange || null;
    this.onSave = cfg.onSave || null;       // Ctrl+S 快捷保存回调
    this.onAction = cfg.onAction || null;   // 操作列按钮回调：(action, id, rowIndex) => void
    this.onDelete = cfg.onDelete || null;
    this.rowClipboard = null;   // 整行复制/粘贴缓冲区（2026-12-11）
    this.msgEl = cfg.msgEl ? (typeof cfg.msgEl === 'string' ? document.getElementById(cfg.msgEl) : cfg.msgEl) : null;
    this.toolbar = cfg.toolbar || null;
    this.filters = {};
    this.errors = cfg.errors || {};
    this.sort = null;
    this.sel = { ar: 0, ac: 0, r: 0, c: 0 };
    this.history = [];
    this.future = [];
    this.filterCol = null;
    this.menu = null;
    this._bindGlobal();
    this.render();
  }

  /* ---------- 数据 ---------- */
  snapshot() {
    this.history.push(JSON.stringify(this.rows));
    if (this.history.length > 60) this.history.shift();
    this.future = [];
  }
  undo() {
    if (!this.history.length) return this.tip('没有可撤销的操作');
    this.future.push(JSON.stringify(this.rows));
    this.rows = JSON.parse(this.history.pop());
    this.render(); this.onChange(this.rows, 'undo');
  }
  redo() {
    if (!this.future.length) return this.tip('没有可重做的操作');
    this.history.push(JSON.stringify(this.rows));
    this.rows = JSON.parse(this.future.pop());
    this.render(); this.onChange(this.rows, 'redo');
  }
  value(r, c) {
    const col = this.columns[c];
    if (!col || !this.rows[r]) return '';
    const v = this.rows[r][col.key];
    return v == null ? '' : String(v);
  }
  setValue(r, c, v) {
    if (!this.editable || !this.columns[c] || !this.rows[r]) return;
    this.snapshot();
    this.rows[r][this.columns[c].key] = v;
    this.onChange(this.rows, 'edit');
  }
  visibleRows() {
    let list = this.rows.map((data, idx) => ({ idx, data }));
    Object.keys(this.filters).forEach(key => {
      const set = this.filters[key];
      if (set && set.size) list = list.filter(x => set.has(String(x.data[key] == null ? '' : x.data[key])));
    });
    if (this.sort) {
      const { key, dir } = this.sort;
      list.sort((a, b) => {
        const av = String(a.data[key] == null ? '' : a.data[key]);
        const bv = String(b.data[key] == null ? '' : b.data[key]);
        const na = Number(av), nb = Number(bv);
        const cmp = (av !== '' && bv !== '' && !isNaN(na) && !isNaN(nb)) ? na - nb : av.localeCompare(bv, 'zh-CN');
        return dir === 'asc' ? cmp : -cmp;
      });
    }
    return list;
  }

  /* ---------- 渲染 ---------- */
  /** 表头单元格（含排序、筛选按钮）。 */
  thCell(c, ci, rowspan) {
    const mark = this.sort && this.sort.key === c.key ? (this.sort.dir === 'asc' ? '▲' : '▼') : '';
    const rs = rowspan ? ' rowspan="2"' : '';
    return `<th data-c="${ci}" data-ci="${ci}" data-k="${this.esc(c.key || '')}"${rs} style="width:${this._colW[ci]}px;max-width:${this.colMaxWidth(c)}px" class="${this.filters[c.key] ? 'gt-filtered' : ''}" title="${this.esc(c.cn)}">` +
      `<span class="gt-sort">${this.esc(c.cn)}${mark ? ' <i>' + mark + '</i>' : ''}</span>` +
      `<button class="gt-fn" data-filter="${ci}" title="筛选">▾</button></th>`;
  }

  /** 表头：列定义带 group 时渲染两行（分组标题 + 字段名）。 */
  buildHead() {
    const hasGroup = this.columns.some(c => c.group);
    if (!hasGroup) {
      return `<tr><th class="gt-no" title="行号">#</th>` +
        this.columns.map((c, ci) => this.thCell(c, ci, false)).join('') + `</tr>`;
    }
    const top = [`<th class="gt-no" rowspan="2" title="行号">#</th>`];
    let i = 0;
    while (i < this.columns.length) {
      const g = this.columns[i].group || '';
      if (!g) { top.push(this.thCell(this.columns[i], i, true)); i += 1; continue; }
      let j = i;
      while (j < this.columns.length && (this.columns[j].group || '') === g) j += 1;
      top.push(`<th colspan="${j - i}" class="gt-group" title="${this.esc(g)}">${this.esc(g)}</th>`);
      i = j;
    }
    // 第二行只放分组下的子列（跨两行的单元格自动占位）
    const sub = this.columns
      .map((c, ci) => (c.group ? this.thCell(c, ci, false) : ''))
      .join('');
    return `<tr>${top.join('')}</tr><tr>${sub}</tr>`;
  }

  render() {
    if (!this.mount) return;
    this.closeMenu(); this.closeFilter(); this.closeSuggest();
    const vis = this.visibleRows();
    this._colW = this.columns.map((c, ci) => this.colWidth(c, vis, ci));
    const head = this.buildHead();
    const grouped = this.columns.some(c => c.group) ? ' gt-has-group' : '';
    const body = vis.map((x, vr) => {
      const r = x.idx;
      const selected = this.inSelection(r, this.sel.ac);
      return `<tr class="${selected ? 'gt-selrow' : ''}"><td class="gt-no" data-r="${r}">${r + 1}</td>` +
        this.columns.map((c, ci) => `<td class="gt-cell${this.isSel(r, ci) ? ' gt-sel' : ''}${this.errors[r] ? ' gt-error' : ''}${this.editable && vr > 0 ? ' gt-blank' : ''}" data-r="${r}" data-c="${ci}" data-k="${this.esc(c.key || '')}" style="max-width:${this.colMaxWidth(c)}px" title="${this.esc(this.errors[r] ? this.errors[r].join('；') : this.value(r, ci))}">` +
          this.cellInput(r, ci, c, this.value(r, ci), vr === 0) + `</td>`).join('') + `</tr>`;
    }).join('');
    const empty = vis.length ? '' : `<tr><td class="gt-empty" colspan="${this.columns.length + 1}">没有符合条件的行</td></tr>`;
    // colgroup 按算好的列宽显式声明：两行分组表头下 th 的 width 会被浏览器重新分配，
    // 只有固定布局 + colgroup 才能让列宽真正按字段宽度生效。
    const colgroup = `<colgroup><col style="width:42px">` +
      this._colW.map(w => `<col style="width:${w}px">`).join('') + `</colgroup>`;
    this.mount.innerHTML = `<div class="gt-wrap"><table class="gt-table${grouped}">${colgroup}<thead>${head}</thead><tbody>${body}${empty}</tbody></table></div>`;
    this.bindEvents();
    this.fitTableWidth();
    if (!this._winBound) {
      this._winBound = true;
      window.addEventListener('resize', () => {
        if (this._winTimer) return;
        this._winTimer = setTimeout(() => { this._winTimer = null; this.fitTableWidth(); }, 200);
      });
    }
    if (typeof this.onRender === 'function') this.onRender(vis.map(x => x.data), this);
  }

  /** 列宽 = 该字段当前内容的实际宽度；有基准宽做下限，长文本列上限为基准宽的 2 倍。 */
  colWidth(c, vis, ci) {
    const base = this.colBase(c);
    const cap = this.colMaxWidth(c);
    const rows = vis || this.visibleRows();
    const idx = (ci == null) ? this.columns.indexOf(c) : ci;
    let widest = 0;
    for (const x of rows) {
      const px = this.textPx(this.value(x.idx, idx));
      if (px > widest) widest = px;
    }
    if (!widest) return base;                       // 没内容：就按列字段基准宽
    return Math.min(Math.max(base, Math.round(widest) + 18), cap);
  }

  /** 字段基准宽：类型经验宽与表头文字宽度取大，保证表头不被挤成两行。 */
  colBase(c) {
    const byType = this.baseWidth(c);
    const cn = String((c && c.cn) || '').replace(/\s*\*$/, '').trim();
    const byHead = cn ? Math.round(this.textPx(cn)) + 24 : 0;
    return Math.max(byType, byHead);
  }

  /** 列字段基准宽（无内容时的宽度）。 */
  baseWidth(c) {
    if (c && c.w) return c.w;
    const k = String((c && c.key) || '');
    const cn = String((c && c.cn) || '');
    const t = String((c && c.type) || '');
    // 短字段固定窄列，避免把整张表撑宽
    if (/^(direction|dept_category|biz_line|is_new_client)$/.test(k)) return 96;
    if (/^(date|received_month|contract_year)$/.test(k)) return 100;
    if (/^(amount|money|total_amount|cost_total)$/.test(k)) return 108;
    if (/日期|时间|year|month|date/i.test(k + cn + t)) return 104;
    if (/金额|价款|余额|收入|支出|amount|money|price/i.test(k + cn + t)) return 112;
    if (/备注|说明|摘要|memo|remark|note|summary/i.test(k + cn)) return 136;   // 10 个汉字宽（10×12 文本 + 16 内边距）
    if (/项目|客户|名称|公司|账户|科目|单位|name|project|account|counterparty/i.test(k + cn)) return 148;
    if (c && (c.suggest || c.options)) return 128;
    if (/数量|比例|率|数|号|码/i.test(k + cn)) return 88;
    return 116;
  }

  /** 列宽上限：备注/摘要固定为字段宽（10 个汉字）不再长大；其他列按内容自然增长。 */
  colMaxWidth(c) {
    if (c && c.maxW) return c.maxW;
    const k = String((c && c.key) || '');
    const cn = String((c && c.cn) || '');
    const base = this.baseWidth(c);
    if (/备注|说明|摘要|memo|remark|note/i.test(k + cn)) return base;
    return Math.max(base * 2, 240);
  }

  /** 估算字符串渲染宽度：中文按 12px、其他按 6.6px。 */
  textPx(text) {
    let w = 0;
    for (const ch of String(text == null ? '' : text)) {
      w += /[\u2e80-\u9fff\uff00-\uffef]/.test(ch) ? 12 : 6.6;
    }
    return w;
  }

  /** 输入后按内容重算列宽（不重渲染，避免丢焦点）。 */
  resizeColumns() {
    if (!this.mount) return;
    const vis = this.visibleRows();
    this._colW = this.columns.map((c, ci) => this.colWidth(c, vis, ci));
    this.fitTableWidth();
  }

  /** 输入时防抖重算列宽，避免每个按键都触发布局计算。 */
  scheduleResize() {
    if (this._resizeTimer) return;
    this._resizeTimer = setTimeout(() => { this._resizeTimer = null; this.resizeColumns(); }, 300);
  }

  /** 备注/摘要类列：定宽不参与拉伸（10 个汉字宽）。 */
  isFixedCol(c) {
    const k = String((c && c.key) || '');
    const cn = String((c && c.cn) || '');
    return /备注|说明|摘要|memo|remark|note|summary/i.test(k + cn);
  }

  applyWidths(ws) {
    if (!this.mount) return;
    this.mount.querySelectorAll('th[data-ci]').forEach(th => {
      const i = +th.dataset.ci;
      if (ws[i] != null) th.style.width = ws[i] + 'px';
    });
    // 固定布局下真正决定列宽的是 colgroup，必须同步
    const colsEls = this.mount.querySelectorAll('colgroup col');
    ws.forEach((w, i) => {
      const col = colsEls[i + 1];   // 第 0 个是行号列
      if (col && w != null) col.style.width = w + 'px';
    });
  }

  /** 放得下：多余空间分给可变列（备注/摘要保持定宽）；放不下：按内容宽并横向滚动。 */
  fitTableWidth() {
    if (!this.mount || !this._colW || !this._colW.length) return;
    const wrap = this.mount.querySelector('.gt-wrap');
    const tbl = this.mount.querySelector('table.gt-table');
    if (!wrap || !tbl) return;
    const avail = wrap.clientWidth - 2;
    if (!avail) return;
    const base = this._colW;
    const sum = 42 + base.reduce((a, b) => a + b, 0);
    if (sum <= avail) {
      const extra = avail - sum;
      const flex = this.columns.map((c, i) => (this.isFixedCol(c) ? 0 : base[i]));
      const flexSum = flex.reduce((a, b) => a + b, 0) || 1;
      this.applyWidths(base.map((w, i) => w + (flex[i] ? Math.round(extra * flex[i] / flexSum) : 0)));
      tbl.style.width = '100%';
      tbl.classList.remove('gt-compact');
    } else {
      this.applyWidths(base);
      // 固定布局 + width:auto 时浏览器仍会按容器压缩列宽，这里显式给出总宽
      tbl.style.width = sum + 'px';
      tbl.classList.add('gt-compact');
    }
  }
  cellInput(r, ci, c, v, showPlaceholder = true) {
    const attr = `data-cell="1" data-r="${r}" data-c="${ci}" tabindex="-1"`;
    if (typeof c.actions === 'function') {
      return c.actions(this.rows[r], r).map(a =>
        `<button type="button" class="gt-op" data-op="${this.escAttr(a.key)}" data-r="${r}" data-id="${this.escAttr(a.id || '')}" title="${this.escAttr(a.title || '')}">${this.esc(a.label)}</button>`).join(' ');
    }
    if (!this.editable) return `<span class="gt-read" title="${this.escAttr(v)}">${this.esc(v)}</span>`;
    // 占位提示优先用短提示 ph（长说明塞进窄列会被截断），完整说明走悬停 title
    const ph = showPlaceholder ? (c.ph || c.desc || '') : '';
    const fullTip = c.desc || '';
    const options = typeof c.options === 'function' ? c.options(r, this.rows[r]) : c.options;
    if (c.suggest && options) {
      const hit = options.find(o => (typeof o === 'string' ? o : (o.value || o.name || '')) === v);
      const label = hit ? (typeof hit === 'string' ? hit : (hit.label || hit.value || hit.name || '')) : v;
      const tip = (hit && typeof hit === 'object' && hit.title) ? hit.title : (label || fullTip);
      return `<input type="text" class="gt-ac" data-ac="1" ${attr} autocomplete="off" title="${this.escAttr(tip)}" value="${this.escAttr(label)}" placeholder="${this.escAttr(ph || '输入关键字')}">`;
    }
    if (options) {
      const selLabel = (() => {
        const it = options.map(o => (typeof o === 'string' ? { val: o, label: o } : { val: o.value || o.name || '', label: o.label || o.value || '' }))
          .find(x => x.val === v);
        return it ? it.label : v;
      })();
      return `<select ${attr} title="${this.escAttr(selLabel || fullTip)}">${this.optionsHtml(options, v)}</select>`;
    }
    return `<input type="text" ${attr} title="${this.escAttr(v || fullTip)}" value="${this.escAttr(v)}" placeholder="${this.escAttr(ph)}">`;
  }
  optionsHtml(options, selected) {
    const items = options.map(o => {
      const val = typeof o === 'string' ? o : (o.value || o.name || '');
      const label = typeof o === 'string' ? o : (o.label || val);
      return { val, label };
    });
    if (selected && !items.some(x => x.val === selected)) items.unshift({ val: selected, label: selected });
    return `<option value="">—</option>` + items.map(x =>
      `<option value="${this.escAttr(x.val)}"${x.val === selected ? ' selected' : ''}>${this.esc(x.label)}</option>`).join('');
  }
  esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[m])); }
  escAttr(s) { return this.esc(s).replace(/'/g, '&#39;'); }

  /* ---------- 选区 ---------- */
  norm(sel) {
    return { r1: Math.min(sel.ar, sel.r), r2: Math.max(sel.ar, sel.r),
             c1: Math.min(sel.ac, sel.c), c2: Math.max(sel.ac, sel.c) };
  }
  isSel(r, c) { const s = this.norm(this.sel); return r >= s.r1 && r <= s.r2 && c >= s.c1 && c <= s.c2; }
  inSelection(r, c) { return this.isSel(r, c); }
  focus(r, c, extend) {
    if (!this.rows.length) return;
    // 离开联想输入框前先把模糊输入解析为标准值，避免移动光标后丢失（2026-12-11）
    const active = document.activeElement;
    if (active && active.classList && active.classList.contains('gt-ac') &&
        active.dataset && active.dataset.r !== undefined &&
        (+active.dataset.r !== r || +active.dataset.c !== c)) {
      this.resolveSuggest(active);
    }
    r = Math.max(0, Math.min(this.rows.length - 1, r));
    c = Math.max(0, Math.min(this.columns.length - 1, c));
    if (!extend) { this.sel.ar = r; this.sel.ac = c; }
    this.sel.r = r; this.sel.c = c;
    const el = this.mount.querySelector(`[data-cell="1"][data-r="${r}"][data-c="${c}"]`);
    if (el) { el.focus(); if (el.select && el.tagName === 'INPUT') el.select(); this.scrollIntoView(el); }
    this.paintSelection();
  }
  paintSelection() {
    this.mount.querySelectorAll('td.gt-cell').forEach(td => {
      td.classList.toggle('gt-sel', this.isSel(+td.dataset.r, +td.dataset.c));
    });
    this.mount.querySelectorAll('tr').forEach((tr, i) => {
      const first = tr.querySelector('td.gt-cell');
      if (first) tr.classList.toggle('gt-selrow', this.inSelection(+first.dataset.r, this.sel.ac));
    });
  }
  scrollIntoView(el) {
    const box = this.mount.querySelector('.gt-wrap');
    if (!box) return;
    const t = el.getBoundingClientRect(), b = box.getBoundingClientRect();
    if (t.top < b.top) box.scrollTop -= (b.top - t.top) + 8;
    if (t.bottom > b.bottom) box.scrollTop += (t.bottom - b.bottom) + 8;
    if (t.left < b.left) box.scrollLeft -= (b.left - t.left) + 8;
    if (t.right > b.right) box.scrollLeft += (t.right - b.right) + 8;
  }
  selectAll() {
    if (!this.rows.length) return;
    this.sel.ar = 0; this.sel.ac = 0;
    this.sel.r = this.rows.length - 1; this.sel.c = this.columns.length - 1;
    this.paintSelection();
  }
  move(dr, dc, extend) {
    this.focus(this.sel.r + dr, this.sel.c + dc, extend);
  }

  /* ---------- 编辑 / 行列操作 ---------- */
  addRow(where) {
    if (!this.editable) return;
    this.snapshot();
    const row = {};
    this.columns.forEach(c => { row[c.key] = ''; });
    const at = where === 'before' ? this.sel.r : this.sel.r + 1;
    this.rows.splice(Math.max(0, Math.min(at, this.rows.length)), 0, row);
    this.render();
    this.focus(Math.max(0, Math.min(at, this.rows.length - 1)), 0);
    this.onChange(this.rows, 'add');
  }
  /* 整行复制/粘贴：复制当前行所有字段，粘贴覆盖目标行（可连续粘贴多行） */
  copyRow() {
    if (!this.rows.length || this.sel.r < 0) return;
    this.rowClipboard = Object.assign({}, this.rows[this.sel.r]);
    this.tip('已复制整行，可在目标行右键「粘贴整行」');
  }
  pasteRow() {
    if (!this.editable || !this.rowClipboard) { this.tip('请先在某行右键「复制整行」'); return; }
    const s = this.norm(this.sel);
    const src = this.rowClipboard;
    this.snapshot();
    for (let r = s.r1; r <= s.r2; r++) {
      if (!this.rows[r]) continue;
      const row = {};
      this.columns.forEach(c => { row[c.key] = src[c.key] == null ? '' : src[c.key]; });
      // 保留目标行的主键/操作列，避免复制后误改身份
      if (this.keyField && this.rows[r][this.keyField]) row[this.keyField] = this.rows[r][this.keyField];
      this.rows[r] = row;
    }
    this.render();
    this.onChange(this.rows, 'paste-row');
    this.tip('已粘贴整行' + (s.r2 > s.r1 ? `（${s.r2 - s.r1 + 1} 行）` : ''));
  }
  deleteRows() {
    if (!this.editable && !this.onDelete) return;
    const s = this.norm(this.sel);
    const targets = [];
    for (let r = s.r1; r <= s.r2; r++) targets.push(r);
    const remove = async () => {
      if (this.editable) {
        this.snapshot();
        this.rows = this.rows.filter((_, i) => !targets.includes(i));
        if (!this.rows.length) { const row = {}; this.columns.forEach(c => row[c.key] = ''); this.rows.push(row); }
        this.render(); this.focus(Math.min(s.r1, this.rows.length - 1), 0);
        this.onChange(this.rows, 'delete');
      } else if (this.onDelete) {
        for (const r of targets.slice().reverse()) {
          const row = this.rows[r];
          const id = row && this.keyField ? row[this.keyField] : null;
          if (id) await this.onDelete(String(id), row);
        }
      }
    };
    if (!this.editable && targets.length > 1 && !confirm(`删除选中的 ${targets.length} 条记录？`)) return;
    remove();
  }
  clearSelection() {
    if (!this.editable) return;
    this.snapshot();
    const s = this.norm(this.sel);
    for (let r = s.r1; r <= s.r2; r++) for (let c = s.c1; c <= s.c2; c++) {
      if (this.rows[r]) this.rows[r][this.columns[c].key] = '';
    }
    this.render(); this.paintSelection(); this.onChange(this.rows, 'clear');
  }

  /* ---------- 复制 / 粘贴 ---------- */
  copy(cut) {
    const s = this.norm(this.sel);
    const lines = [];
    for (let r = s.r1; r <= s.r2; r++) {
      lines.push(this.columns.slice(s.c1, s.c2 + 1).map((_, k) => this.value(r, s.c1 + k)).join('\t'));
    }
    const text = lines.join('\n');
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.left = '-9999px';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (_) {}
    document.body.removeChild(ta);
    if (cut) this.clearSelection();
    this.tip(cut ? '已剪切' : `已复制 ${lines.length} 行`);
  }
  pasteText(text) {
    if (!this.editable || !text) return;
    const grid = text.replace(/\r\n/g, '\n').split('\n').filter((_, i, arr) => !(i === arr.length - 1 && _ === ''));
    const rows = grid.map(line => line.split('\t'));
    const s = this.sel;
    this.snapshot();
    rows.forEach((cells, ri) => {
      const r = s.r + ri;
      while (this.rows.length <= r) { const row = {}; this.columns.forEach(c => row[c.key] = ''); this.rows.push(row); }
      cells.forEach((v, ci) => {
        const c = s.c + ci;
        if (c < this.columns.length) this.rows[r][this.columns[c].key] = v.trim();
      });
    });
    this.render(); this.paintSelection(); this.onChange(this.rows, 'paste');
    this.tip(`已粘贴 ${rows.length} 行`);
  }

  /* ---------- 筛选 / 排序 ----------
   * 类 Excel 筛选：搜索框实时过滤选项、按年/月/日层级展开、选项带计数、
   * 日期列额外提供「日/月/年/自定义期间」快捷筛选。
   */
  _isDateKey(key) { return /date|日期|时间|created|month/i.test(String(key || '')); }
  _filterOptions(key) {
    const map = new Map();
    this.rows.forEach(r => {
      const v = String(r[key] == null ? '' : r[key]);
      map.set(v, (map.get(v) || 0) + 1);
    });
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0], 'zh-CN'));
  }
  toggleFilter(ci) {
    const c = this.columns[ci];
    if (this.filterCol === ci) { this.closeFilter(); return; }
    this.closeFilter(); this.closeMenu();
    this.filterCol = ci;
    const opts = this._filterOptions(c.key);
    const checked = this.filters[c.key];
    const dateMode = this._isDateKey(c.key);
    const tabs = dateMode
      ? `<div class="gt-ftabs"><button class="gt-ftab active" data-ftab="values">值筛选</button>` +
        `<button class="gt-ftab" data-ftab="date">日期筛选（日/月/年）</button></div>`
      : '';
    const html = `<div class="gt-filter-panel"><div class="gt-filter-title">筛选：${this.esc(c.cn)}</div>` +
      tabs +
      `<div class="gt-fpane" data-fpane="values">` +
      `<input class="gt-fsearch" type="text" placeholder="输入关键字搜索（空格分隔）…">` +
      `<div class="gt-fquick">` +
      `<button class="btn sm" data-fall>全选</button><button class="btn sm" data-fnone>清空</button>` +
      `<button class="btn sm" data-finvert>反选</button></div>` +
      `<div class="gt-fhint">共 ${opts.length} 个选项</div>` +
      `<div class="gt-flist">` + opts.map(([v, n]) =>
        `<label data-fv="${this.escAttr(v)}"><input type="checkbox" value="${this.escAttr(v)}" ${!checked || checked.has(v) ? 'checked' : ''}> ` +
        `<span class="gt-fval">${this.esc(v || '（空）')}</span><span class="gt-fcnt">${n}</span></label>`).join('') + `</div>` +
      `</div>` +
      (dateMode ? `<div class="gt-fpane" data-fpane="date" style="display:none">` +
        `<div class="gt-fhint">按层级勾选，支持任意期间</div><div class="gt-fdate" data-fdate></div>` +
        `<div class="gt-fdatepick"><label>起 <input type="date" class="gt-dstart"></label>` +
        `<label>止 <input type="date" class="gt-dend"></label>` +
        `<button class="btn sm" data-frange>按期间选</button></div></div>` : '') +
      `<div class="gt-fbtns"><button class="btn sm" data-fcancel>取消</button><button class="btn sm primary" data-fok>应用</button></div></div>`;
    const box = document.createElement('div');
    box.innerHTML = html;
    document.body.appendChild(box);
    const th = this.mount.querySelector(`th[data-c="${ci}"]`);
    const rect = th.getBoundingClientRect();
    box.style.cssText = `position:fixed;z-index:9999;left:${Math.min(rect.left, window.innerWidth - 320)}px;top:${Math.min(rect.bottom + 4, window.innerHeight - 420)}px;width:300px;`;
    this.filterBox = box;

    const search = box.querySelector('.gt-fsearch');
    const applySearch = () => {
      const kw = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      box.querySelectorAll('.gt-flist label').forEach(l => {
        l.style.display = (!kw.length || kw.every(k => l.dataset.fv.toLowerCase().includes(k))) ? '' : 'none';
      });
    };
    search.oninput = applySearch;
    box.querySelector('[data-fall]').onclick = () => box.querySelectorAll('.gt-flist input').forEach(x => x.checked = true);
    box.querySelector('[data-fnone]').onclick = () => box.querySelectorAll('.gt-flist input').forEach(x => x.checked = false);
    box.querySelector('[data-finvert]').onclick = () => box.querySelectorAll('.gt-flist input').forEach(x => x.checked = !x.checked);
    box.querySelectorAll('.gt-ftab').forEach(btn => btn.onclick = () => {
      box.querySelectorAll('.gt-ftab').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const isDate = btn.dataset.ftab === 'date';
      box.querySelector('[data-fpane="values"]').style.display = isDate ? 'none' : '';
      const dp = box.querySelector('[data-fpane="date"]');
      if (dp) dp.style.display = isDate ? '' : 'none';
      if (isDate) this._renderDateTree(box, opts);
    });
    if (dateMode) this._renderDateTree(box, opts);
    const rangeBtn = box.querySelector('[data-frange]');
    if (rangeBtn) rangeBtn.onclick = () => {
      const s = box.querySelector('.gt-dstart').value, e = box.querySelector('.gt-dend').value;
      if (!s && !e) return this.tip('请填写开始或结束日期');
      box.querySelectorAll('.gt-flist input').forEach(x => {
        const v = x.value.slice(0, 10);
        x.checked = (!s || v >= s) && (!e || v <= e);
      });
      applySearch();
    };
    box.querySelector('[data-fcancel]').onclick = () => this.closeFilter();
    box.querySelector('[data-fok]').onclick = () => {
      const chosen = Array.from(box.querySelectorAll('.gt-flist input:checked')).map(x => x.value);
      if (chosen.length === opts.length) delete this.filters[c.key];
      else this.filters[c.key] = new Set(chosen);
      this.closeFilter(); this.render();
    };
  }
  _renderDateTree(box, opts) {
    const root = box.querySelector('[data-fdate]');
    if (!root) return;
    const tree = {};
    opts.forEach(([v, n]) => {
      const day = v.slice(0, 10), y = day.slice(0, 4), m = day.slice(0, 7);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
      (tree[y] = tree[y] || {})[m] = tree[y][m] || {};
      tree[y][m][day] = (tree[y][m][day] || 0) + n;
    });
    const html = Object.keys(tree).sort().map(y => {
      const months = Object.keys(tree[y]).sort();
      const yCount = months.reduce((a, m) => a + Object.values(tree[y][m]).reduce((b, n) => b + n, 0), 0);
      return `<div class="gt-dty"><label><input type="checkbox" data-dparent="${this.escAttr(y)}" checked> <b>${y}</b> <span class="gt-fcnt">${yCount}</span></label>` +
        `<div class="gt-dtm">` + months.map(m => {
          const days = Object.keys(tree[y][m]).sort();
          const mCount = Object.values(tree[y][m]).reduce((a, n) => a + n, 0);
          return `<div><label><input type="checkbox" data-dparent="${this.escAttr(m)}" data-dyear="${this.escAttr(y)}" checked> ${m.slice(5)}月 <span class="gt-fcnt">${mCount}</span></label>` +
            `<div class="gt-dtd">` + days.map(d =>
              `<label><input type="checkbox" class="gt-dday" value="${this.escAttr(d)}" data-ym="${this.escAttr(m)}" data-y="${this.escAttr(y)}" checked> ${d.slice(8)}日 <span class="gt-fcnt">${tree[y][m][d]}</span></label>`).join('') + `</div></div>`;
        }).join('') + `</div></div>`;
    }).join('');
    root.innerHTML = html || '<div class="gt-fhint">无日期数据</div>';
    root.querySelectorAll('[data-dparent]').forEach(cb => cb.onchange = () => {
      const p = cb.dataset.dparent;
      if (p.length === 4) {
        root.querySelectorAll(`.gt-dday[data-y="${p}"]`).forEach(x => x.checked = cb.checked);
        root.querySelectorAll(`input[data-dyear="${p}"]`).forEach(x => x.checked = cb.checked);
      } else {
        root.querySelectorAll(`.gt-dday[data-ym="${p}"]`).forEach(x => x.checked = cb.checked);
      }
    });
    root.querySelectorAll('.gt-dday').forEach(cb => cb.onchange = () => {
      const list = Array.from(root.querySelectorAll(`.gt-dday[data-ym="${cb.dataset.ym}"]`));
      const month = root.querySelector(`input[data-dyear="${cb.dataset.y}"][data-dparent="${cb.dataset.ym}"]`);
      if (month) month.checked = list.every(x => x.checked);
      const year = root.querySelector(`input[data-dparent="${cb.dataset.y}"]`);
      if (year) year.checked = Array.from(root.querySelectorAll(`.gt-dday[data-y="${cb.dataset.y}"]`)).every(x => x.checked);
    });
    // 日期树勾选同步到值列表
    root.onchange = () => {
      const checked = new Set(Array.from(root.querySelectorAll('.gt-dday:checked')).map(x => x.value));
      box.querySelectorAll('.gt-flist input').forEach(x => x.checked = checked.has(x.value.slice(0, 10)));
    };
  }
  closeFilter() { if (this.filterBox) { this.filterBox.remove(); this.filterBox = null; } this.filterCol = null; }
  sortBy(ci) {
    const key = this.columns[ci].key;
    if (!this.sort || this.sort.key !== key) this.sort = { key, dir: 'asc' };
    else if (this.sort.dir === 'asc') this.sort = { key, dir: 'desc' };
    else this.sort = null;
    this.render();
  }
  exportCSV(filename) {
    const head = this.columns.map(c => c.cn).join(',');
    const body = this.visibleRows().map(x => this.columns.map(c => {
      const v = String(x.data[c.key] == null ? '' : x.data[c.key]);
      return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
    }).join(',')).join('\n');
    const blob = new Blob(['\ufeff' + head + '\n' + body], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
    a.download = filename || '表格导出.csv'; a.click(); URL.revokeObjectURL(a.href);
  }

  /* ---------- 右键菜单 ---------- */
  showMenu(x, y) {
    this.closeMenu();
    const items = this.editable
      ? [['insert-above', '上方插入行'], ['insert-below', '下方插入行'], ['delete', '删除选中行'],
         ['copy-row', '复制整行'], ['paste-row', '粘贴整行'],
         ['copy', '复制单元格'], ['cut', '剪切'], ['paste', '粘贴'], ['clear', '清空单元格']]
      : [['copy', '复制'], ['copy-row', '复制整行'], ['delete', '删除选中记录'], ['filter', '按此列筛选']];
    const box = document.createElement('div');
    box.className = 'gt-menu';
    box.innerHTML = items.map(([k, label]) => `<div data-act="${k}">${label}</div>`).join('');
    box.style.cssText = `position:fixed;z-index:10000;left:${Math.min(x, window.innerWidth - 160)}px;top:${Math.min(y, window.innerHeight - 260)}px;`;
    document.body.appendChild(box);
    box.onclick = e => {
      const act = e.target.dataset.act; if (!act) return;
      this.closeMenu();
      if (act === 'insert-above') this.addRow('before');
      else if (act === 'insert-below') this.addRow('after');
      else if (act === 'delete') this.deleteRows();
      else if (act === 'copy-row') this.copyRow();
      else if (act === 'paste-row') this.pasteRow();
      else if (act === 'copy') this.copy(false);
      else if (act === 'cut') this.copy(true);
      else if (act === 'paste') this.tip('请用 Ctrl+V 粘贴');
      else if (act === 'clear') this.clearSelection();
      else if (act === 'filter') this.toggleFilter(this.sel.c);
    };
    this.menu = box;
  }
  closeMenu() { if (this.menu) { this.menu.remove(); this.menu = null; } }

  /* ---------- 事件 ---------- */
  _bindGlobal() {
    this._onDocDown = e => {
      if (this.filterBox && !this.filterBox.contains(e.target)) this.closeFilter();
      if (this.menu && !this.menu.contains(e.target)) this.closeMenu();
      if (this.suggestBox && !this.suggestBox.contains(e.target)) this.closeSuggest();
    };
    document.addEventListener('mousedown', this._onDocDown);
  }
  bindEvents() {
    const m = this.mount;
    m.onclick = e => {
      const btn = e.target.closest('button.gt-op');
      if (!btn || !this.onAction) return;
      e.stopPropagation();
      this.onAction(btn.dataset.op, btn.dataset.id, +btn.dataset.r);
    };
    m.onmousedown = e => {
      if (e.target.closest('button.gt-op')) { e.stopPropagation(); return; }
      const td = e.target.closest('td.gt-cell');
      if (td) {
        const r = +td.dataset.r, c = +td.dataset.c;
        this.focus(r, c, e.shiftKey);
        if (e.target.tagName !== 'INPUT' && e.target.tagName !== 'SELECT') e.preventDefault();
        return;
      }
      const no = e.target.closest('td.gt-no[data-r]');
      if (no) { this.sel.ar = +no.dataset.r; this.sel.ac = 0; this.sel.r = this.sel.ar; this.sel.c = this.columns.length - 1; this.paintSelection(); e.preventDefault(); }
    };
    m.oninput = e => {
      const el = e.target.closest('[data-cell="1"]'); if (!el) return;
      const r = +el.dataset.r, c = +el.dataset.c, key = this.columns[c].key;
      if (el.classList.contains('gt-ac')) { this.showSuggest(el); this.tip(''); return; }
      this.rows[r][key] = el.value;
      el.title = el.value;     // 悬停显示完整内容（列宽固定时也能看全文）
      this.tip('');
      if (this.onCellChange) this.onCellChange(r, c, key, el.value);
      this.onChange(this.rows, 'input');
      this.scheduleResize();   // 按输入内容扩列（备注/摘要固定不扩）
    };
    m.onchange = e => {
      const el = e.target.closest('[data-cell="1"]'); if (!el) return;
      const r = +el.dataset.r, c = +el.dataset.c, key = this.columns[c].key;
      if (el.classList.contains('gt-ac')) { this.resolveSuggest(el); return; }
      if (el.tagName !== 'SELECT') return;
      this.rows[r][key] = el.value;
      if (this.onCellChange) this.onCellChange(r, c, key, el.value);
      this.focus(r, c);
    };
    m.onkeydown = e => this.onKeydown(e);
    m.onpaste = e => {
      const el = e.target.closest('[data-cell="1"]'); if (!el) return;
      const text = (e.clipboardData || window.clipboardData).getData('text/plain');
      if (text && (text.includes('\t') || text.includes('\n'))) { e.preventDefault(); this.pasteText(text); }
    };
    m.oncontextmenu = e => {
      const td = e.target.closest('td.gt-cell');
      if (!td) return;
      e.preventDefault();
      this.focus(+td.dataset.r, +td.dataset.c, e.shiftKey);
      this.showMenu(e.clientX, e.clientY);
    };
    m.querySelectorAll('.gt-fn').forEach(btn => btn.onclick = e => { e.stopPropagation(); this.toggleFilter(+btn.dataset.filter); });
    m.querySelectorAll('th[data-c] .gt-sort').forEach(sp => sp.onclick = e => { e.stopPropagation(); this.sortBy(+sp.parentElement.dataset.c); });
  }
  onKeydown(e) {
    const ctrl = e.ctrlKey || e.metaKey;
    const k = e.key.toLowerCase();
    if (ctrl && k === 's') { e.preventDefault(); if (this.onSave) this.onSave(); return; }
    if (ctrl && k === 'a') { e.preventDefault(); this.selectAll(); return; }
    if (ctrl && k === 'c') { e.preventDefault(); this.copy(false); return; }
    if (ctrl && k === 'x') { e.preventDefault(); this.copy(true); return; }
    if (ctrl && k === 'z') { e.preventDefault(); e.shiftKey ? this.redo() : this.undo(); return; }
    if (ctrl && k === 'y') { e.preventDefault(); this.redo(); return; }
    // Ctrl+; 快速填当天日期（Excel 习惯）：只作用于日期类型列
    if (ctrl && e.key === ';') {
      const sel = this.norm(this.sel);
      const today = new Date();
      const y = today.getFullYear();
      const mo = String(today.getMonth() + 1).padStart(2, '0');
      const da = String(today.getDate()).padStart(2, '0');
      const val = `${y}-${mo}-${da}`;
      let filled = 0;
      for (let r = sel.r1; r <= sel.r2; r++) {
        for (let c = sel.c1; c <= sel.c2; c++) {
          const col = this.columns[c];
          if (!col || col.type !== '日期' || !this.editable) continue;
          this.rows[r][col.key] = val;
          filled++;
          if (this.onCellChange) this.onCellChange(r, c, col.key, val);
        }
      }
      if (filled) { e.preventDefault(); this.render(); this.onChange(this.rows, 'ctrl-semicolon'); }
      return;
    }
    if (e.altKey && k === 'arrowdown') {
      const el = this.mount.querySelector(`[data-cell="1"][data-r="${this.sel.r}"][data-c="${this.sel.c}"]`);
      if (el && el.tagName === 'SELECT') { el.showPicker ? el.showPicker() : el.focus(); e.preventDefault(); }
      return;
    }
    // 联想框打开时：↑↓ 在候选间移动、Enter 取当前项（Excel 手感，2026-12-14）
    if (this.suggestBox) {
      if (e.key === 'ArrowDown' && this.navigateSuggest(1)) { e.preventDefault(); return; }
      if (e.key === 'ArrowUp' && this.navigateSuggest(-1)) { e.preventDefault(); return; }
      if (e.key === 'Enter' && this.suggestPick) {
        const on = this.suggestBox.querySelector('.gt-suggest-item.on');
        if (on) { e.preventDefault(); this.suggestPick(on); return; }
      }
    }
    switch (e.key) {
      case 'ArrowUp': e.preventDefault(); this.move(-1, 0, e.shiftKey); break;
      case 'ArrowDown': e.preventDefault(); this.move(1, 0, e.shiftKey); break;
      case 'ArrowLeft': e.preventDefault(); this.move(0, -1, e.shiftKey); break;
      case 'ArrowRight': e.preventDefault(); this.move(0, 1, e.shiftKey); break;
      case 'Enter': e.preventDefault(); this.move(e.shiftKey ? -1 : 1, 0); break;
      case 'Tab': e.preventDefault(); this.move(0, e.shiftKey ? -1 : 1); break;
      case 'Home': e.preventDefault(); ctrl ? this.focus(0, 0) : this.focus(this.sel.r, 0, e.shiftKey); break;
      case 'End': e.preventDefault(); ctrl ? this.focus(this.rows.length - 1, this.columns.length - 1) : this.focus(this.sel.r, this.columns.length - 1, e.shiftKey); break;
      case 'Delete': case 'Backspace':
        if (!this.editable && this.onDelete) { e.preventDefault(); this.deleteRows(); }
        else if (this.editable && e.key === 'Delete') { e.preventDefault(); this.clearSelection(); }
        break;
      case 'Escape': this.closeMenu(); this.closeFilter(); break;
    }
  }
  /* ---------- 关键字联想输入（账户名称等） ---------- */
  /* 联想模式：
       suggest=true             严格候选（账户/科目/公司）——失焦时按候选解析，选不中则清空
       suggestMode='memory'     自由文本记忆（收付款单位/摘要）——只做提示，绝不替换用户输入
     2026-12-14 出纳需求：输入「传媒」列出所有历史输入过、包含「传媒」的单位。 */
  isMemoryCol(col) { return !!(col && col.suggest && col.suggestMode === 'memory'); }
  suggestOptions(r, c) {
    const col = this.columns[c];
    if (!col) return [];
    const list = typeof col.options === 'function' ? col.options(r, this.rows[r]) : (col.options || []);
    return (list || []).map(o => {
      const val = typeof o === 'string' ? o : (o.value || o.name || '');
      const label = typeof o === 'string' ? o : (o.label || val);
      const count = (o && typeof o === 'object') ? (o.count || 0) : 0;
      return { val, label, count };
    });
  }
  showSuggest(el) {
    const r = +el.dataset.r, c = +el.dataset.c, col = this.columns[c];
    if (!col) return;
    const memory = this.isMemoryCol(col);
    const kw = el.value.trim().toLowerCase();
    this.closeSuggest();
    if (!kw) return;
    // 记忆模式支持空格分隔的多关键字（AND），例如「北京 传媒」
    const words = memory ? kw.split(/\s+/).filter(Boolean) : [kw];
    const limit = memory ? (col.suggestLimit || 60) : 8;
    const matches = this.suggestOptions(r, c)
      .filter(x => {
        const hay = `${x.label} ${x.val}`.toLowerCase();
        return words.every(w => hay.includes(w));
      })
      .slice(0, limit);
    if (!matches.length) return;
    const box = document.createElement('div');
    box.className = 'gt-suggest' + (memory ? ' gt-suggest-memory' : '');
    box.innerHTML = matches.map((m, i) =>
      `<div class="gt-suggest-item${i === 0 ? ' on' : ''}" data-i="${i}" data-val="${this.escAttr(m.val)}" data-label="${this.escAttr(m.label)}">` +
      `${this.esc(m.label)}${memory && m.count ? `<span class="gt-suggest-cnt">${m.count}</span>` : ''}</div>`).join('');
    document.body.appendChild(box);
    const rect = el.getBoundingClientRect();
    box.style.cssText = `position:fixed;z-index:10001;left:${Math.min(rect.left, window.innerWidth - 300)}px;top:${Math.min(rect.bottom + 2, window.innerHeight - 200)}px;min-width:${Math.max(rect.width, 280)}px;`;
    const pick = item => {
      if (!item) return;
      this.rows[r][col.key] = item.dataset.val;
      el.value = item.dataset.label;
      this.closeSuggest();
      if (this.onCellChange) this.onCellChange(r, c, col.key, item.dataset.val);
      this.onChange(this.rows, 'suggest');
      this.focus(r, c);
      // 记忆列选完之后接着输入更长的文本是很常见的，把光标留在格子里
      const again = this.mount.querySelector(`[data-cell="1"][data-r="${r}"][data-c="${c}"]`);
      if (again && again.tagName === 'INPUT') { again.focus(); again.setSelectionRange(again.value.length, again.value.length); }
    };
    box.onmousedown = e => {
      const item = e.target.closest('.gt-suggest-item');
      if (!item) return;
      e.preventDefault();
      pick(item);
    };
    this.suggestBox = box;
    this.suggestIdx = 0;
    this.suggestPick = pick;
  }
  closeSuggest() {
    if (this.suggestBox) { this.suggestBox.remove(); this.suggestBox = null; }
    this.suggestIdx = -1;
    this.suggestPick = null;
  }
  /* 联想框打开时用上下键选择、Enter 确认（Excel 手感） */
  navigateSuggest(step) {
    if (!this.suggestBox) return false;
    const items = Array.from(this.suggestBox.querySelectorAll('.gt-suggest-item'));
    if (!items.length) return false;
    let i = (this.suggestIdx || 0) + step;
    if (i < 0) i = items.length - 1;
    if (i >= items.length) i = 0;
    this.suggestIdx = i;
    items.forEach((x, n) => x.classList.toggle('on', n === i));
    items[i].scrollIntoView({ block: 'nearest' });
    return true;
  }
  resolveSuggest(el) {
    const r = +el.dataset.r, c = +el.dataset.c, key = this.columns[c].key;
    const typed = el.value.trim();
    // 记忆列（收付款单位/摘要）：只做提示，用户输什么就存什么，绝不替换成候选里的第一条
    if (this.isMemoryCol(this.columns[c])) {
      this.rows[r][key] = typed;
      el.value = typed;
      this.closeSuggest();
      if (this.onCellChange) this.onCellChange(r, c, key, typed);
      this.onChange(this.rows, 'suggest-resolve');
      return;
    }
    // 空输入必须直接清空：否则下面的 includes('') 恒为真，空格子会被填成首选项，
    // 导致空白行被当成有数据的行提交（合同大表 28 列会一次性补出一整行脏数据）。
    if (!typed) {
      this.rows[r][key] = '';
      el.value = '';
      this.closeSuggest();
      if (this.onCellChange) this.onCellChange(r, c, key, '');
      this.onChange(this.rows, 'suggest-resolve');
      return;
    }
    const opts = this.suggestOptions(r, c);
    const hit = opts.find(o => o.val === typed || o.label === typed) ||
                opts.find(o => o.label.includes(typed) || o.val.includes(typed));
    const strict = this.columns[c] && this.columns[c].strict;
    if (hit) { this.rows[r][key] = hit.val; el.value = hit.label; }
    else if (strict) { this.rows[r][key] = ''; el.value = ''; }   // 严格列：不允许下拉菜单外的值
    else this.rows[r][key] = typed;
    this.closeSuggest();
    if (this.onCellChange) this.onCellChange(r, c, key, this.rows[r][key]);
    this.onChange(this.rows, 'suggest-resolve');
  }
  tip(text) {
    if (!this.msgEl) return;
    this.msgEl.textContent = text;
    this.msgEl.className = 'gt-msg' + (text ? (text.startsWith('已') ? ' ok' : '') : '');
  }
}
window.GridTable = GridTable;
