/* 轻量 SVG 图表：零依赖、内网可用。函数返回 SVG 字符串，直接塞进 innerHTML。 */
const CHART_COLORS = ['#1f5fa8', '#137a6a', '#a86b12', '#b03737', '#6b4fbb', '#0d7a9c', '#c2557a', '#4a7c3f'];

function chartEsc(v){ const d=document.createElement('div'); d.textContent=(v==null?'':String(v)); return d.innerHTML; }
function chartFmt(n){ const v=Number(n)||0; return v>=1e8?(v/1e8).toFixed(2)+'亿':v>=1e4?(v/1e4).toFixed(1)+'万':v.toFixed(0); }
function pctFmt(n){ return (Number(n)||0).toFixed(0)+'%'; }
/* 节点数值标签：具体金额（千分位、带￥），负数前置负号 */
function chartMoneyLabel(n){ const v=Math.round(Number(n)||0); return (v<0?'-¥':'¥')+Math.abs(v).toLocaleString('zh-CN'); }

/* 折线图：series=[{name,data:[{x,y}],color}] */
function lineChart(series, opts={}){
  const W=opts.width||720, H=opts.height||260;
  const P={t:opts.showValues?30:20,r:20,b:36,l:56};
  const iw=W-P.l-P.r, ih=H-P.t-P.b;
  const xs=[...new Set(series.flatMap(s=>s.data.map(d=>d.x)))].sort();
  if(!xs.length) return '<div class="muted">暂无数据</div>';
  const all=series.flatMap(s=>s.data.map(d=>Number(d.y)||0));
  let ymax=Math.max(...all,1), ymin=Math.min(...all,0);
  if(ymin>0) ymin=0;
  const pad=(ymax-ymin)*0.1||1; ymax+=pad;
  const px=i=>P.l+(xs.length===1?iw/2:i*iw/(xs.length-1));
  const py=v=>P.t+ih-((Number(v)-ymin)/(ymax-ymin||1))*ih;
  const yfmt=opts.fmt||chartFmt;
  const grid=[0,.25,.5,.75,1].map(f=>{
    const y=P.t+ih*f, val=ymax-(ymax-ymin)*f;
    return `<line x1="${P.l}" y1="${y}" x2="${W-P.r}" y2="${y}" stroke="#eef2f7"/><text x="${P.l-8}" y="${y+4}" text-anchor="end" font-size="10" fill="#8a95a5">${yfmt(val)}</text>`;
  }).join('');
  const xlab=xs.map((x,i)=>`<text x="${px(i)}" y="${H-10}" text-anchor="middle" font-size="10" fill="#8a95a5">${chartEsc(x)}</text>`).join('');
  const showVal=opts.showValues&&xs.length<=14;
  const valFmt=opts.valueFmt||yfmt;
  const lines=series.map((s,si)=>{
    const color=s.color||CHART_COLORS[si%CHART_COLORS.length];
    const pts=s.data.map(d=>`${px(xs.indexOf(d.x))},${py(d.y)}`).join(' ');
    const area=opts.area&&si===0?`<polygon points="${P.l},${P.t+ih} ${pts} ${px(s.data.length-1)},${P.t+ih}" fill="${color}" opacity=".08"/>`:'';
    const dots=s.data.map(d=>{
      const cx=px(xs.indexOf(d.x)), cy=py(d.y);
      const dot=`<circle cx="${cx}" cy="${cy}" r="3" fill="#fff" stroke="${color}" stroke-width="2"><title>${chartEsc(d.x)}：${yfmt(d.y)}${d.tip?' '+chartEsc(d.tip):''}</title></circle>`;
      if(!showVal) return dot;
      // 多线时第一条标在节点上方、第二条标在下方，避免数值接近时文字重叠
      const above=(si%2===0);
      const ty=Math.max(P.t+2,Math.min(P.t+ih+12,cy+(above?-9:14)));
      return dot+`<text x="${cx}" y="${ty}" text-anchor="middle" font-size="9" fill="${color}" stroke="#fff" stroke-width="2.5" paint-order="stroke" font-weight="600">${chartEsc(valFmt(d.y))}</text>`;
    }).join('');
    return area+`<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`+dots;
  }).join('');
  const legend=series.map((s,i)=>`<span class="chart-legend"><i style="background:${s.color||CHART_COLORS[i%CHART_COLORS.length]}"></i>${chartEsc(s.name)}</span>`).join('');
  return `<div class="chart-wrap"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${grid}${xlab}${lines}</svg></div><div class="chart-legend-row">${legend}</div>`;
}

/* 柱状图：items=[{name,value}] */
function barChart(items, opts={}){
  items=(items||[]).slice(0,opts.limit||10);
  if(!items.length) return '<div class="muted">暂无数据</div>';
  const W=opts.width||720, H=opts.height||300, P={t:20,r:20,b:64,l:56};
  const iw=W-P.l-P.r, ih=H-P.t-P.b;
  const max=Math.max(...items.map(d=>Number(d.value)||0),1);
  const bw=Math.min(46, iw/items.length*0.62);
  const color=opts.color||CHART_COLORS[0];
  const grid=[0,.5,1].map(f=>{
    const y=P.t+ih*f, val=max*(1-f);
    return `<line x1="${P.l}" y1="${y}" x2="${W-P.r}" y2="${y}" stroke="#eef2f7"/><text x="${P.l-8}" y="${y+4}" text-anchor="end" font-size="10" fill="#8a95a5">${chartFmt(val)}</text>`;
  }).join('');
  const valLabel=opts.showValues?(opts.valueFmt||chartFmt):chartFmt;
  const bars=items.map((d,i)=>{
    const x=P.l+(i+0.5)*iw/items.length-bw/2;
    const h=Math.max(2,(Number(d.value)||0)/max*ih);
    const y=P.t+ih-h;
    const label=chartEsc(d.name).slice(0,8);
    const tip=(d.tip||chartFmt(d.value));
    return `<rect x="${x}" y="${y}" width="${bw}" height="${h}" rx="4" fill="${color}" opacity=".85"><title>${chartEsc(d.name)}：${chartEsc(tip)}</title></rect>`+
      `<text x="${P.l+(i+0.5)*iw/items.length}" y="${H-44}" text-anchor="middle" font-size="10" fill="#5b6675" transform="rotate(-32 ${P.l+(i+0.5)*iw/items.length} ${H-44})">${label}</text>`+
      `<text x="${P.l+(i+0.5)*iw/items.length}" y="${y-5}" text-anchor="middle" font-size="${opts.showValues?8:10}" fill="#5b6675" stroke="#fff" stroke-width="${opts.showValues?2:0}" paint-order="stroke" font-weight="${opts.showValues?600:400}">${chartEsc(valLabel(d.value))}</text>`;
  }).join('');
  return `<div class="chart-wrap"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${grid}${bars}</svg></div>`;
}

/* 环形图：items=[{name,value}] */
function donutChart(items, opts={}){
  items=(items||[]).slice(0,opts.limit||8);
  if(!items.length) return '<div class="muted">暂无数据</div>';
  const total=items.reduce((s,d)=>s+(Number(d.value)||0),0)||1;
  const cx=110,cy=110,r=78,ir=48;
  let angle=-Math.PI/2;
  const arcs=items.map((d,i)=>{
    const sweep=(Number(d.value)||0)/total*Math.PI*2;
    const a1=angle, a2=angle+sweep; angle=a2;
    const large=sweep>Math.PI?1:0;
    const p=(a,rad)=>`${cx+rad*Math.cos(a)},${cy+rad*Math.sin(a)}`;
    const path=`M ${p(a1,r)} A ${r},${r} 0 ${large} 1 ${p(a2,r)} L ${p(a2,ir)} A ${ir},${ir} 0 ${large} 0 ${p(a1,ir)} Z`;
    return `<path d="${path}" fill="${CHART_COLORS[i%CHART_COLORS.length]}" opacity=".9"><title>${chartEsc(d.name)}：${d.value}（${(d.value/total*100).toFixed(1)}%）</title></path>`;
  }).join('');
  const legend=items.map((d,i)=>`<div class="donut-legend-item"><i style="background:${CHART_COLORS[i%CHART_COLORS.length]}"></i><span>${chartEsc(d.name)}</span><b>${d.value}</b></div>`).join('');
  return `<div class="donut-wrap"><svg viewBox="0 0 220 220" width="200" height="200">${arcs}<text x="110" y="106" text-anchor="middle" font-size="12" fill="#8a95a5">合计</text><text x="110" y="128" text-anchor="middle" font-size="18" font-weight="600" fill="#1b2430">${total}</text></svg><div class="donut-legend">${legend}</div></div>`;
}

/* 进度条列表：items=[{name,value,max,label}] */
function progressList(items){
  return (items||[]).map(d=>{
    const max=Number(d.max)||100, val=Number(d.value)||0;
    const pct=Math.min(100,val/max*100);
    return `<div class="prog-item"><div class="prog-head"><span>${chartEsc(d.name)}</span><b>${chartEsc(d.label||val+'/'+max)}</b></div><div class="bar"><i style="width:${pct}%;background:${d.color||CHART_COLORS[0]}"></i></div></div>`;
  }).join('');
}
