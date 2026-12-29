/* 财务经营系统前端：账号登录 + 按角色权限渲染 + 驾驶舱 + 成本预估 + 月度报表 */
let me = null, currentTab = null;
let reportState = {meta:null, name:null, period:null, view:'auto'};
const TYPE_LABEL = {sales_contract:'销售合同',media_contract:'媒介合同',media_payment:'媒介付款',expense:'个人报销',invoice:'开票'};
/* 草稿表格列名：英文字段名 → 中文。展示层统一用汉字，底层 key 不变。 */
const COL_LABEL = {
  crm_id:'CRM编号', approval_type:'审批类型', applicant:'申请人', customer_name:'客户名称',
  project_name:'项目名称', amount:'金额', paid_amount:'已付金额', due_date:'到期日',
  status:'状态', approved_at:'批准时间', draft_status:'核对状态', source_ref:'数据来源',
  id:'合同编号', project_status:'项目状态', accounting_type:'核算类型', company:'公司',
  contract_type:'合同类型', is_new_client:'是否新客户', region:'区域', sales:'销售',
  media:'媒介', payee:'收款方', total_amount:'合同总额', receivable:'应收',
  receivable_due:'应收到期', received:'已回款', received_month:'回款月份',
  cost_vendor:'成本供应商', cost_total:'成本总额', cost_paid:'已付成本', cost_due:'成本到期',
  unsettled:'未结算', gross_profit:'毛利', overdue_flag:'逾期标记',
  period:'期间', bank_account:'银行账户', counterparty:'交易对方', summary:'摘要',
  subject:'科目', form:'表单', dept_category:'部门分类', income:'收入', expense:'支出',
  invoice_type:'发票类型', content:'内容', contract_id:'合同编号', voucher_no:'凭证号'
};
function colLabel(c){ return COL_LABEL[c] || c; }
/* 草稿核对状态标签：英文 → 中文 */
const DRAFT_STATUS_CN = {pending:'待核对', confirmed:'已确认', rejected:'已退回'};
/* 钉钉差异字段中文名 */
const DT_FIELD_CN = {
  name:'姓名', dept:'部门', emp_no:'工号', dingtalk_userid:'钉钉用户ID',
  attendance_days:'应出勤天数', person_required_days:'个人排班应出勤(参考)', actual_days:'实际出勤天数',
  overtime_weekend:'休息日加班(小时)', overtime_workday:'工作日加班(小时)',
  overtime_holiday:'节假日加班(小时)', late_times:'迟到次数', late_minutes:'迟到时长(分钟)',
  severe_late_times:'严重迟到次数', early_leave_times:'早退次数', missing_morning:'上班缺卡次数',
  missing_evening:'下班缺卡次数', absent_days:'旷工天数', personal_leave:'事假(天)',
  sick_leave:'病假(天)', annual_leave:'年假(天)', bereavement_leave:'丧假(换休,不扣薪)',
  leave_warning:'请假异常', api_error:'接口异常', quality:'数据质量'
};
function dtFieldCN(f){ return DT_FIELD_CN[f] || f; }
/* 差异核对结论存本地浏览器，按期间+姓名+字段区分，刷新后不丢 */
let dtCurrentPeriod = '';
function diffKey(period,name,field){ return 'dtcheck:'+period+':'+name+':'+field; }
function getDiffCheck(period,name,field){ try{ return localStorage.getItem(diffKey(period,name,field))||''; }catch(e){ return ''; } }
function setDiffCheck(period,name,field,val){
  try{ if(val) localStorage.setItem(diffKey(period,name,field),val); else localStorage.removeItem(diffKey(period,name,field)); }catch(e){}
  const p=document.getElementById('dt-check-progress');
  if(p) p.textContent=diffProgressText();
}
function diffDecision(o,x){
  if(x && x.type && x.type!=='差异') return x.decision || '需人工核对';
  const local=getDiffCheck(o.period,x.name,x.field);
  if(local) return local;
  const s=(o.signedMap||{})[x.name+'|'+x.field] || (x.decision||'');
  if(!s) return '待核对';
  if(s.indexOf('签字版')>=0) return '采用签字版';
  if(s.indexOf('API')>=0) return '采用钉钉API';
  if(s.indexOf('异议')>=0) return '有异议';
  return s;
}
function diffProgressText(){
  const o=window._dtDiffs||{period:'',diffs:[],signedMap:{}};
  const done=(o.diffs||[]).filter(x=>diffDecision(o,x)!=='待核对').length;
  return '已核对 '+done+' / '+(o.diffs||[]).length+' 条';
}
function exportDiffCSV(){
  const o=window._dtDiffs||{period:'',items:[],diffs:[],signedMap:{}};
  const items=(o.items&&o.items.length?o.items:o.diffs)||[];
  const head=['序号','类型','姓名','字段','签字版','钉钉API/值','差值','说明','核对结论','在职状态'];
  const lines=[head.join(',')];
  items.forEach((x,i)=>{
    lines.push([i+1,x.type||'差异',x.name,dtFieldCN(x.field),
      (x.signed_value===''||x.signed_value==null?'（空）':x.signed_value),
      (x.api_value===''||x.api_value==null?'—':x.api_value),
      x.delta,x.note||'',diffDecision(o,x),x.employee_status==='last_month'?'离职':'在职']
      .map(v=>'"'+String(v==null?'':v).replace(/"/g,'""')+'"').join(','));
  });
  const blob=new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob);
  a.download='钉钉考勤差异核对_'+(o.period||'')+'.csv';
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
}
function onDingtalkPeriodChange(period){
  if(!period) return;
  dtCurrentPeriod=period;
  render();
}

function api(path, opts={}){
  const headers = Object.assign({}, opts.headers||{});
  const token = sessionStorage.getItem('finance_token');
  if(token) headers['Authorization'] = 'Bearer ' + token;
  return fetch(path, Object.assign({}, opts, {headers})).then(r => r.json());
}
function esc(v){ const d=document.createElement('div'); d.textContent=(v==null?'':String(v)); return d.innerHTML; }
function ae(v){ return String(v==null?'':v).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;'); }
function fmt(n){ const v=Number(n)||0; return v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}); }

async function init(){
  const pub = await api('/api/public');
  document.getElementById('loginVersion').textContent = pub.rules_version;
  const token = sessionStorage.getItem('finance_token');
  if(token){
    try{
      const found = await api('/api/me');
      if(found && found.username){ enterApp(found); return; }
    }catch(e){ /* 会话失效则回到登录页 */ }
    sessionStorage.removeItem('finance_token');
  }
  showLogin();
}
function showLogin(){
  document.getElementById('app').classList.add('hidden');
  document.getElementById('login').classList.remove('hidden');
}
async function doLogin(e){
  e.preventDefault();
  const err = document.getElementById('loginError');
  err.textContent = '';
  const r = await api('/api/login', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({username:document.getElementById('loginUser').value.trim(),
                          password:document.getElementById('loginPass').value})});
  if(r.token){
    sessionStorage.setItem('finance_token', r.token);
    sessionStorage.setItem('finance_user', JSON.stringify(r.user));
    enterApp(r.user);
  }else{
    err.textContent = r.error || '登录失败';
    document.getElementById('loginPass').value = '';
  }
}
function enterApp(user){
  me = user;
  contractBannerCache = null;
  currentTab = (user.tabs && user.tabs[0]) || 'overview';
  document.getElementById('login').classList.add('hidden');
  document.getElementById('pwdDialog').classList.add('hidden');
  document.getElementById('app').classList.remove('hidden');
  document.getElementById('who').textContent = `${user.display_name} · ${user.role_name}`;
  renderTabs(); render();
}
async function logout(){
  await api('/api/logout', {method:'POST'});
  sessionStorage.removeItem('finance_token');
  sessionStorage.removeItem('finance_user');
  me = null; currentTab = null;
  contractBannerCache = null;
  showLogin();
}
function renderTabs(){
  document.getElementById('tabs').innerHTML = (me.tabs||[]).map(t =>
    `<button class="tab ${t===currentTab?'active':''}" onclick="switchTab('${t}')">${tabName(t)}</button>`).join('');
}
function tabName(t){
  if(t==='overview') return VIEW_ROLES.includes(me&&me.role)?'经营驾驶舱':'工作台总览';
  return {approval:'审批草稿',contract:'合同草稿',ledger:'流水草稿',
    invoice:'发票草稿',expense:'报销草稿',forecast:'年度成本预估',reports:'月度报表',
    payroll:'人员工资',period:'关账管理',audit:'审计日志',dingtalk:'钉钉同步',
    employeeLedger:'人员在职台账',contractExpiry:'合同到期提醒',
    users:'用户管理',roleperm:'角色权限设置',
    entry:'数据录入',myapprovals:'待我审批'}[t] || t;
}
function switchTab(t){
  if(me && Array.isArray(me.tabs) && !me.tabs.includes(t)) return;
  currentTab=t; renderTabs(); render();
}
/* 从「合同草稿」台账跳到入账单据：切页 + 命中「合同大表」+ 直接查出草稿列表 */
async function gotoContractEntry(){
  switchTab('entry');
  // 数据录入页是异步渲染的，等 #grid-kind 出现再切换类型
  for(let i=0;i<40 && !document.getElementById('grid-kind');i++){
    await new Promise(r=>setTimeout(r,50));
  }
  const sel=document.getElementById('grid-kind');
  if(!sel) return;
  const hit=[...sel.options].find(o=>o.textContent.trim()==='合同大表');
  if(hit){
    sel.value=hit.value;
    onGridKindChange();   // 内部会清空日期条件并重新查询
  }
}
/* 全员可见的合同到期提醒条：60天内/已过期才显示，数据未录入时不打扰 */
let contractBannerCache = null;
async function renderContractBanner(){
  const box = document.getElementById('contractBanner');
  if(!box) return;
  // 只对角色权限里勾选了「合同到期提醒」的角色显示；出纳默认未勾选，故不显示
  if(!me || !(me.tabs||[]).includes('contractExpiry')){
    box.innerHTML=''; return;
  }
  try{
    const d = contractBannerCache || (contractBannerCache = await api('/api/contract-expiry'));
    const n = d.remind_count||0;
    if(!n){ box.innerHTML=''; return; }
    const urgent=(d.counts||{}).expired||0, soon=(d.counts||{}).urgent||0+(d.counts||{}).soon||0;
    box.innerHTML = `<div class="contract-banner" onclick="switchTab('contractExpiry')">
      <span class="cb-icon">!</span>
      <b>合同到期提醒</b>：${n} 人合同将在 ${d.remind_days} 天内到期（已过期 ${urgent} 人、60天内 ${soon} 人）。点击查看明细 →</div>`;
  }catch(e){ box.innerHTML=''; }
}
async function render(){
  // 当前页不在角色可见范围（如出纳被移除合同到期提醒）时回到第一个可见页
  if(me && Array.isArray(me.tabs) && currentTab && !me.tabs.includes(currentTab)){
    currentTab = me.tabs[0] || 'overview';
    renderTabs();
  }
  const main = document.getElementById('main');
  main.innerHTML = '<div class="note blue">加载中…</div>';
  renderContractBanner();
  if(currentTab==='contractExpiry') return renderContractExpiry(main);
  if(currentTab==='overview') return renderOverview(main);
  if(currentTab==='forecast') return renderForecast(main);
  if(currentTab==='reports') return renderReports(main);
  if(currentTab==='payroll') return renderPayroll(main);
  if(currentTab==='period') return renderPeriod(main);
  if(currentTab==='audit') return renderAudit(main);
  if(currentTab==='dingtalk') return renderDingtalk(main);
  if(currentTab==='employeeLedger') return renderEmployeeLedger(main);
  if(currentTab==='users') return renderUsers(main);
  if(currentTab==='roleperm') return renderRolePerm(main);
  if(currentTab==='entry') return renderEntry(main);
  if(currentTab==='myapprovals') return renderMyApprovals(main);
  return renderDrafts(main);
}

/* ---------- 登录用户密码 ---------- */
function openPasswordDialog(){
  document.getElementById('pwdError').textContent='';
  document.getElementById('oldPwd').value='';
  document.getElementById('newPwd').value='';
  document.getElementById('pwdDialog').classList.remove('hidden');
}
function closePasswordDialog(){ document.getElementById('pwdDialog').classList.add('hidden'); }
async function submitPassword(){
  const err = document.getElementById('pwdError');
  err.textContent='';
  const r = await api('/api/change-password', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({old_password:document.getElementById('oldPwd').value,
                          new_password:document.getElementById('newPwd').value})});
  if(r.ok){ closePasswordDialog(); alert('密码已修改，请牢记新密码'); }
  else err.textContent = r.error || '修改失败';
}

/* ---------- 工作台（运营角色）/ 驾驶舱（管理角色） ---------- */
const VIEW_ROLES = ['ceo','vp','admin'];
const TAB_KIND = {approval:'approval',contract:'contract',ledger:'ledger',invoice:'invoice',expense:'expense'};
async function renderOverview(main){
  if(VIEW_ROLES.includes(me.role)) return renderDashboard(main);
  return renderWorkbench(main);
}
function draftName(k){return {approval:'审批台账',contract:'合同草稿',ledger:'流水草稿',invoice:'发票草稿',expense:'报销草稿',lead:'线索草稿'}[k]||k;}

async function renderWorkbench(main){
  const [w,s] = await Promise.all([api('/api/workspace'), api('/api/summary')]);
  const roleDesc = {cashier:'媒介付款、报销、开票与回款的草稿核对', accountant:'合同、开票、审批草稿与月末关账',
                    media:'执行项目台账登记与媒介成本登记'}[me.role]||'';
  const taskCards = w.tasks.map(t=>{
    const tab = TAB_KIND[t.kind];
    const allowed = (me.tabs||[]).includes(tab);
    return `<div class="task-card"><div class="task-name">${esc(t.name)}</div><div class="task-num">${t.pending.toLocaleString()}</div>
      <div class="task-foot">待核对${allowed?` · <a href="javascript:switchTab('${tab}')">前往处理 →</a>`:' · 只读'}</div></div>`;
  }).join('');
  let extra = '';
  if(me.role==='media' && w.execution){
    extra = `<div class="panel"><h3>执行项目台账进度</h3>${progressList(w.execution.map(b=>({
      name:b.name, value:b.done, max:b.total||1, label:`${b.done}/${b.total} 已完成`,
      color:b.code==='ai'?'#1f5fa8':b.code==='outdoor'?'#137a6a':'#a86b12'})))}</div>
      <div class="note blue">执行台账由王春宇维护，数据来自 4 月执行项目表；完成状态需定期更新。</div>`;
  }
  main.innerHTML = `
    <div class="note ok"><b>${esc(me.display_name)}</b> · ${esc(roleDesc)}　|　规则包 ${esc(s.rules_version)}</div>
    <div class="task-grid">${taskCards}</div>
    <div class="note amber">待核对合计 <b>${w.total_pending.toLocaleString()}</b> 条。确认后进入正式账，退回进入异常队列，所有操作写入审计日志。</div>
    ${extra}`;
}

let marginSelected = {ai:true, outdoor:true, online:true};
async function renderDashboard(main){
  const [a,b,s,ap,mg,rc,pp] = await Promise.all([
    api('/api/dashboard/trend'), api('/api/dashboard/bizline'),
    api('/api/dashboard/sales'), api('/api/dashboard/approval'),
    api('/api/dashboard/margin'), api('/api/dashboard/receivables'),
    api('/api/dashboard/profit-panels')]);
  const trend = a.items||[], biz=(b.items||[]).map(x=>({name:x.value,value:x.count}));
  const panels = pp.rows||[];
  const pLabel = m => String(m).slice(5)+'月';
  // 2026-12-08：应收/应付改为原合同表两列时点余额，与执行月份无关
  const recRaw = rc.raw || {ar:0, ap:0, ar_count:0, ap_count:0};
  // 月度三图（2026-12-11）：固定成本预计vs实际 / 纯项目毛利 / 经营盈亏
  const fixedSvg = lineChart([
    {name:'固定成本预计', data:panels.filter(d=>d.fixed_estimated!==null&&d.fixed_estimated!==undefined).map(d=>({x:pLabel(d.month),y:d.fixed_estimated})), color:'#1f5fa8'},
    {name:'固定成本实际', data:panels.filter(d=>d.fixed_actual!==null&&d.fixed_actual!==undefined).map(d=>({x:pLabel(d.month),y:d.fixed_actual,tip:'（四项已确定）'})), color:'#b03737'}
  ], {height:300, showValues:true, valueFmt:chartMoneyLabel});
  const grossSvg = lineChart([
    {name:'项目毛利', data:panels.map(d=>({x:pLabel(d.month),y:d.project_gross,
      tip:`合同额 ¥${chartFmt(d.project_income)} / 成本 ¥${chartFmt(d.project_cost)} / ${d.project_count}单`})), color:'#137a6a'}
  ], {area:true, height:300, showValues:true, valueFmt:chartMoneyLabel});
  const profitSvg = lineChart([
    {name:'经营盈亏', data:panels.filter(d=>d.business_profit!==null&&d.business_profit!==undefined).map(d=>({x:pLabel(d.month),y:d.business_profit,
      tip:`毛利 ¥${chartFmt(d.project_gross)} − 固定成本实际 ¥${chartFmt(d.fixed_actual)}`})), color:'#7c4dbe'}
  ], {area:true, height:300, showValues:true, valueFmt:chartMoneyLabel});
  const trendSvg = lineChart([
    {name:'收入', data:trend.map(d=>({x:d.month.slice(5)+'月',y:d.income})), color:'#1f5fa8'},
    {name:'支出', data:trend.map(d=>({x:d.month.slice(5)+'月',y:d.expense})), color:'#b03737'}
  ], {area:true, height:280});
  const salesSvg = barChart((s.items||[]).map(x=>({name:x.sales,
    value:(x.performance!==undefined?x.performance:x.amount),
    tip:`业绩 ¥${chartFmt(x.performance!==undefined?x.performance:x.amount)} / 合同额 ¥${chartFmt(x.amount)} / ${x.contracts} 个项目`})), {color:'#137a6a', height:280, showValues:true, valueFmt:chartMoneyLabel});
  const approvalDonut = donutChart((ap.items||[]).map(x=>({name:x.name,value:x.count})), {limit:8});
  const bizSvg = barChart(biz, {color:'#a86b12', height:220});
  // 业务线月度毛利率数字表（可勾选）
  const shown=(mg.series||[]).filter(x=>marginSelected[x.code]);
  const months=mg.months||[];
  const pointMap={};
  (mg.series||[]).forEach(s=>{ const m={}; (s.points||[]).forEach(p=>m[p.month]=p); pointMap[s.code]=m; });
  const head1=shown.map(s=>`<th colspan="2" style="text-align:center">${esc(s.name)}</th>`).join('');
  const head2=shown.map(()=>`<th style="text-align:right">毛利率</th><th style="text-align:right">合同额</th>`).join('');
  const bodyRows=months.map(mo=>{
    const cells=shown.map(s=>{
      const p=(pointMap[s.code]||{})[mo];
      if(!p) return '<td class="muted" style="text-align:right">—</td><td class="muted" style="text-align:right">—</td>';
      return `<td style="text-align:right">${Number(p.rate).toFixed(2)}%</td><td style="text-align:right">¥${chartFmt(p.amount)}<span class="muted"> (${p.count}单)</span></td>`;
    }).join('');
    return `<tr><td>${esc(mo)}</td>${cells}</tr>`;
  }).join('');
  const footCells=shown.map(s=>{
    const pts=s.points||[];
    const amt=pts.reduce((t,p)=>t+(p.amount||0),0);
    const grs=pts.reduce((t,p)=>t+(p.gross||0),0);
    const cnt=pts.reduce((t,p)=>t+(p.count||0),0);
    const rate=amt?(grs/amt*100).toFixed(2)+'%':'—';
    return `<td style="text-align:right"><b>${rate}</b></td><td style="text-align:right"><b>¥${chartFmt(amt)}</b><span class="muted"> (${cnt}单)</span></td>`;
  }).join('');
  const marginTable=shown.length?`<div class="table-wrap"><table>
      <thead><tr><th rowspan="2">月份</th>${head1}</tr><tr>${head2}</tr></thead>
      <tbody>${bodyRows}</tbody>
      <tfoot><tr><td><b>合计 / 加权毛利率</b></td>${footCells}</tr></tfoot>
    </table></div>`:'<div class="muted">请至少勾选一条业务线</div>';
  const marginBoxes=(mg.series||[]).map(x=>`<label class="chk" style="display:inline-flex;margin-right:16px">
    <input type="checkbox" ${marginSelected[x.code]?'checked':''} onchange="toggleMargin('${x.code}',this.checked)"> ${esc(x.name)}</label>`).join('');
  const totalInc = trend.reduce((x,d)=>x+d.income,0), totalExp = trend.reduce((x,d)=>x+d.expense,0);
  const allInc = trend.reduce((x,d)=>x+(d.income_all!==undefined?d.income_all:d.income),0);
  const allExp = trend.reduce((x,d)=>x+(d.expense_all!==undefined?d.expense_all:d.expense),0);
  main.innerHTML = `
    <div class="note ok"><b>经营驾驶舱</b> · 数据范围 2026 年内账流水 + 合同大表 + CRM 草稿 · 只读视图</div>
    <div class="kpis">
      <div class="kpi"><b>¥${chartFmt(totalInc)}</b><span>年内收入合计（经营口径）</span></div>
      <div class="kpi"><b>¥${chartFmt(totalExp)}</b><span>年内支出合计（经营口径）</span></div>
      <div class="kpi"><b style="color:${totalInc-totalExp<0?'var(--red)':'var(--green)'}">¥${chartFmt(totalInc-totalExp)}</b><span>收支差额</span></div>
      <div class="kpi"><b>¥${chartFmt(recRaw.ar||0)}</b><span>应收余额（原合同表未回款）</span></div>
      <div class="kpi"><b>¥${chartFmt(recRaw.ap||0)}</b><span>应付余额（原合同表未付款）</span></div>
      <div class="kpi"><b>${(ap.items||[]).filter(x=>['待确认','待审核','待提交'].includes(x.name)).reduce((x,d)=>x+d.count,0).toLocaleString()}</b><span>待处理审批</span></div>
    </div>
    <div class="panel"><h3>月度收入支出 · 三图</h3>
      <h4>一、固定成本月度预计 vs 实际支出</h4>${fixedSvg}
      <p class="hint">四项刚性固定成本：人员基本工资 + 公司社保 + 公积金 + 房租固定月租。预计按人员变动逐月调整，实际仅在四项数据齐备的月份显示；未确定月份不画点，不用 0 冒充。</p>
      <h4>二、月度纯项目利润（合同毛利）</h4>${grossSvg}
      <p class="hint">合同大表口径：收入=合同额、成本=合同成本、利润=毛利（原表毛利为空时按合同额−成本），按「合同收到月份」归集，与月度报表-经营情况同口径，不含固定成本。</p>
      <h4>三、月度经营情况（实际盈利亏损）</h4>${profitSvg}
      <p class="hint">经营盈亏 = 当月项目毛利 − 当月固定成本实际；固定成本未确定的月份不计算、不显示。${esc(pp.note||'')}</p>
      <details style="margin-top:10px"><summary>内账流水收支趋势（原图，供核对）</summary>${trendSvg}
        <p class="hint">收入/支出为经营口径，已剔除「科目=往来」的内部资金调拨。全口径收入 ¥${chartFmt(allInc)}、支出 ¥${chartFmt(allExp)} 供核对。</p></details>
      <p class="hint"><b>应收/应付</b>直接汇总原合同表「未回款」「未付款」两列时点余额（非自行推算）：应收 ¥${chartFmt(recRaw.ar||0)}（${recRaw.ar_count||0} 笔）、应付 ¥${chartFmt(recRaw.ap||0)}（${recRaw.ap_count||0} 笔）。与执行月份无关，不按当月/累计拆分，也不做年份、坏账、AI sheet 等过滤，与原始表对平。</p>
    </div>
    <div class="panel"><h3>各业务线月度毛利率（数字表）</h3>
      <div class="row" style="margin-bottom:8px">${marginBoxes}</div>
      ${marginTable}
      <p class="hint">每月每业务线列出毛利率、合同额与合同单数；合计行为加权毛利率（总毛利÷总合同额）。${esc(mg.note||'')} 剔除异常 ${mg.skipped||0} 条、未归类 ${mg.unassigned||0} 条。</p></div>
    <div class="grid2">
      <div class="panel"><h3>销售业绩排名</h3>${salesSvg}<p class="hint">业绩 = 该销售负责各项目业绩加总：户外/线上＝（合同额−成本）×85%（扣 15% 整体税费，<b>不扣策划费、不扣客户相关费用</b>）；AI＝合同签约额−客户相关费用（差旅费、策划费等关联该项目的费用，取自 CRM 报销）。合同大表按项目拆行，先合并同一项目的收入行与成本行再算；缺业务线/合同额/成本的项目用 CRM 同名合同补齐（补业务线 ${esc(String((s.coverage||{}).filled_line||0))} 项、补成本 ${esc(String((s.coverage||{}).filled_cost||0))} 项），AI 客户相关费用可关联 ${esc(String((s.coverage||{}).ai_customer_cost_matched||0))} 个（¥${chartFmt(((s.coverage||{}).ai_customer_cost)||0)}）。柱上为业绩额，悬停看合同额与项目数。</p></div>
      <div class="panel"><h3>审批状态分布</h3>${approvalDonut}</div>
    </div>
    <div class="panel"><h3>业务线执行台账</h3>${bizSvg}<p class="hint">执行台账由媒介后期维护，完成状态以台账登记为准。</p></div>
    <div class="panel"><h3>项目经营下钻</h3>
      <div class="row"><input id="projectKw" placeholder="输入项目名称关键字，如 王府井" onkeydown="if(event.key==='Enter')drillProject()">
        <button class="btn primary" onclick="drillProject()">查询</button></div>
      <div id="projectResult"><p class="hint">输入关键字查询该项目的合同与执行记录。</p></div>
    </div>`;
}
function toggleMargin(code, checked){
  marginSelected[code] = checked;
  render();
}
async function drillProject(){
  const kw=document.getElementById('projectKw').value.trim();
  if(!kw){ alert('请输入项目名称关键字'); return; }
  const box=document.getElementById('projectResult');
  box.innerHTML='<div class="note blue">查询中…</div>';
  const d=await api('/api/dashboard/project?keyword='+encodeURIComponent(kw));
  const rows=(d.contracts||[]).slice(0,12).map(r=>`<tr><td>${esc(r.project_name||'')}</td><td>${esc(r.sales||'')}</td><td>${esc(r.status||'')}</td><td>¥${fmt(r.amount)}</td><td>¥${fmt(r.received)}</td><td>¥${fmt(r.gross_profit)}</td></tr>`).join('');
  const erows=(d.executions||[]).slice(0,12).map(r=>`<tr><td>${esc(r.bizline)}</td><td>${esc(r.project||'')}</td><td>${esc(r.sales||'')}</td><td>${esc(r.status||'')}</td></tr>`).join('');
  box.innerHTML=`<div class="note blue">关键字「<b>${esc(kw)}</b>」：命中合同 ${d.contract_count} 条（金额 ¥${fmt(d.total_amount)}），执行记录 ${d.exec_count} 条</div>
    <div class="table-wrap"><table><thead><tr><th>项目名称</th><th>销售</th><th>状态</th><th>合同额</th><th>已回款</th><th>毛利</th></tr></thead><tbody>${rows||'<tr><td colspan="6">无匹配合同</td></tr>'}</tbody></table></div>
    <h4 style="margin:16px 0 8px">执行记录</h4>
    <div class="table-wrap"><table><thead><tr><th>业务线</th><th>项目</th><th>销售</th><th>状态</th></tr></thead><tbody>${erows||'<tr><td colspan="4">无匹配执行记录</td></tr>'}</tbody></table></div>`;
}

/* ---------- 出纳发票明细 / 汇总（CRM，2026-12-01 起） ---------- */
let invoiceReportData = null, invRecordId = '', invTargetCrm = '';
const INV_FIELDS = ['财务实际开票日期','开票公司','客户开票公司','开票类型','开票内容',
  '发票号','销售金额','税额','价税合计','领票销售名称'];
const DETAIL_MONEY = ['销售金额','税额','价税合计'];
const SUMMARY_MONEY = ['销售金额','税额','价税合计','全年销售金额','全年税额','全年价税合计'];
function invCols(){
  const cols = INV_FIELDS.map(k => ({key:k, cn:k}));
  cols.push({key:'_op', cn:'操作', actions: row => {
    const key = row._key || '';
    const btns = [
      {key:'edit', id:key, label:'修改', title:'只修改这一行，同号其他行不受影响'},
      {key:'copy', id:key, label:'复制新增', title:'以本行内容追加一行，同发票号允许重复'}
    ];
    if(String(key).startsWith('manual:'))
      btns.push({key:'del', id:key, label:'删除', title:'删除本条手工记录；覆盖记录删除后恢复 CRM 原值'});
    return btns;
  }});
  return cols;
}
function invSummaryCols(){
  return [{key:'开票公司',cn:'开票公司'}, ...SUMMARY_MONEY.map(k => ({key:k,cn:k}))];
}
/* 合计栏：由 GridTable.onRender 回调驱动，始终按当前筛选后的可见行计算 */
function renderInvTotal(rows, mountId, keys){
  const el = document.getElementById(mountId);
  if(!el) return;
  const sum = k => (rows||[]).reduce((a,r) => a + (Number(r[k])||0), 0);
  const cells = keys.map(k => `<span class="inv-total-item">${esc(k)} <b>¥${fmt(sum(k))}</b></span>`).join('');
  el.innerHTML = `<span class="inv-total-label">筛选后合计（${(rows||[]).length} 行）</span>${cells}`;
}
function syncInvGrid(name, mountId, cols, rows, opts){
  const mount = document.getElementById(mountId);
  if(!mount) return;
  if(window[name]){
    const g = window[name];
    g.mount = mount; g.columns = cols; g.rows = rows;
    g.filters = {}; g.sort = null;
    Object.assign(g, opts || {});
    g.render();
  } else {
    window[name] = new GridTable(Object.assign({mount:mountId, columns:cols, rows:rows,
      editable:false, msgEl:'', toolbar:null}, opts || {}));
  }
}
function exportInvCSV(which){
  const g = which==='detail' ? window._invGrid : window._invSumGrid;
  if(!g) return;
  const cols = g.columns;
  g.columns = cols.filter(c => c.key !== '_op');
  g.exportCSV(which==='detail' ? 'CRM发票明细表.csv' : 'CRM发票汇总表.csv');
  g.columns = cols;
}
function invCanEdit(){ return !!(me && me.permissions && me.permissions.create_entry); }
function invFormHTML(){
  const can = invCanEdit();
  const inputs = INV_FIELDS.map(k => {
    const type = (k==='销售金额'||k==='税额'||k==='价税合计') ? 'number' :
      (k==='财务实际开票日期' ? 'date' : 'text');
    const step = type==='number' ? ' step="0.01"' : '';
    return `<label class="inv-f"><span>${esc(k)}</span><input id="invf-${INV_FIELDS.indexOf(k)}" type="${type}"${step}></label>`;
  }).join('');
  return `<div class="panel" id="invoice-manual-panel" style="margin-top:14px">
    <h4>手工补录 / 修改发票（同发票号可多行）</h4>
    ${can ? `<div class="inv-form">${inputs}</div>
      <div class="row"><button class="btn primary sm" onclick="saveInvManual()">保存（新增或修改当前记录）</button>
      <button class="btn sm" onclick="clearInvForm()">清空表单 / 新增一行</button>
      <span id="inv-form-state" class="muted">当前为新增行；同一发票号允许重复登记，不会覆盖已有行。</span></div>
      <p class="muted" style="margin:6px 0">「修改」只改选中的那一行；「复制新增」以本行内容追加新行。CRM 行修改后生成覆盖记录，删除覆盖记录即恢复 CRM 原值。</p>
      <div id="invoice-manual-list" style="margin-top:10px"></div>`
      : `<p class="muted">当前角色无录入权限，仅可查看发票明细与汇总表。</p>`}
  </div>`;
}
function setInvFormState(text){
  const el = document.getElementById('inv-form-state');
  if(el) el.textContent = text;
}
function clearInvForm(){
  INV_FIELDS.forEach((_,i) => { const el=document.getElementById('invf-'+i); if(el) el.value=''; });
  invRecordId = ''; invTargetCrm = '';
  setInvFormState('当前为新增行；同一发票号允许重复登记，不会覆盖已有行。');
}
function fillInvForm(row, mode='edit'){
  if(!invCanEdit() || !row) return;
  INV_FIELDS.forEach((k,i) => { const el=document.getElementById('invf-'+i); if(el) el.value = row[k]==null ? '' : row[k]; });
  if(mode==='copy'){
    invRecordId = ''; invTargetCrm = '';
    setInvFormState('已复制本行内容；保存后追加为新行（同发票号允许）。');
  } else {
    invRecordId = row._record_id || row['记录ID'] || '';
    invTargetCrm = row._crm_id || row['关联CRM记录'] || '';
    setInvFormState(invRecordId
      ? '正在修改手工记录 '+invRecordId.slice(0,8)+'…；只影响这一行。'
      : '正在修改 CRM 行；保存后生成覆盖记录，只覆盖这一条 CRM 记录。');
  }
  document.getElementById('invoice-manual-panel')?.scrollIntoView({behavior:'smooth', block:'center'});
}
function fillInvManual(recordId){
  const key = decodeURIComponent(recordId || '');
  const row = (invoiceReportData?.manual_rows||[]).find(x => x['记录ID']===key);
  if(row) fillInvForm(row, 'edit');
}
function collectInvForm(){
  const row = {};
  INV_FIELDS.forEach((k,i) => { row[k] = (document.getElementById('invf-'+i)?.value||'').trim(); });
  return row;
}
async function saveInvManual(){
  const row = collectInvForm();
  if(!row['发票号'] || !row['财务实际开票日期']){ alert('发票号和财务实际开票日期为必填项'); return; }
  row['记录ID'] = invRecordId;
  row['关联CRM记录'] = invTargetCrm;
  const r = await api('/api/invoice-manual/save', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({values:row})});
  if(r.ok){ clearInvForm(); await loadInvoiceReport(); }
  else alert(r.error||'保存失败');
}
async function delInvManual(key){
  const raw = decodeURIComponent(key || '');
  const recordId = raw.startsWith('manual:') ? raw.slice(7) : raw;
  if(!recordId || !confirm('确认删除这条手工记录？只删除当前一行，同发票号其他行不受影响；若为 CRM 覆盖记录，删除后恢复 CRM 原值。')) return;
  const r = await api('/api/invoice-manual/delete', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({'记录ID':recordId})});
  if(r.ok) await loadInvoiceReport();
  else alert(r.error||'删除失败');
}
async function handleInvAction(action, key, rowIndex){
  const list = window._invGrid ? window._invGrid.rows : [];
  const row = list.find(x => x._key === key) || list[rowIndex];
  if(action==='edit' && row) fillInvForm(row, 'edit');
  else if(action==='copy' && row) fillInvForm(row, 'copy');
  else if(action==='del') delInvManual(key);
}
function renderInvManualList(rows){
  const box = document.getElementById('invoice-manual-list');
  if(!box || !invCanEdit()) return;
  if(!rows || !rows.length){ box.innerHTML='<p class="muted">暂无手工补录发票。</p>'; return; }
  const head = '<th>#</th>'+INV_FIELDS.map(k=>`<th>${esc(k)}</th>`).join('')+'<th>操作</th>';
  const body = rows.map((r,i) => `<tr><td>${i+1}</td>${INV_FIELDS.map(k=>`<td>${esc(r[k]||'')}</td>`).join('')}
    <td><button class="btn sm" onclick="fillInvManual('${encodeURIComponent(r['记录ID']||'')}')">修改</button>
    <button class="btn danger sm" onclick="delInvManual('manual:${encodeURIComponent(r['记录ID']||'')}')">删除</button></td></tr>`).join('');
  box.innerHTML = `<p class="muted" style="margin:4px 0">手工记录 ${rows.length} 条；同发票号可多行，按记录ID精确修改/删除。</p>
    <div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}
async function loadInvoiceReport(){
  const y=document.getElementById('inv-year')?.value.trim()||'';
  const m=document.getElementById('inv-month')?.value.trim()||'';
  const s=document.getElementById('inv-start')?.value||'';
  const e=document.getElementById('inv-end')?.value||'';
  const box=document.getElementById('invoice-report-box');
  if(!box) return;
  box.innerHTML='<p class="muted">正在读取 CRM 发票数据…</p>';
  const q=new URLSearchParams();
  if(y) q.set('year',y); if(m) q.set('month',m);
  if(s) q.set('start',s); if(e) q.set('end',e);
  const d=await api('/api/invoice-report'+(q.toString()?'?'+q.toString():''));
  if(d.error){ box.innerHTML='<div class="note">'+esc(d.error)+'</div>'; return; }
  invoiceReportData=d;
  const money=x=>Number(x||0).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  box.innerHTML=`
    <div class="kpis" style="margin-bottom:10px">
      <div class="kpi"><b>${(d.detail_rows||[]).length}</b><span>筛选期发票笔数</span></div>
      <div class="kpi"><b>¥${money(d.total?.sale)}</b><span>销售金额合计</span></div>
      <div class="kpi"><b>¥${money(d.total?.tax)}</b><span>税额合计</span></div>
      <div class="kpi"><b>¥${money(d.total?.gross)}</b><span>价税合计</span></div>
    </div>
    <p class="muted" style="margin:2px 0 6px">同一发票号允许多行，明细与汇总全部按行计入；同号分币尾差已归入该号最后一行${d.tail_adjusted?`（本次调整 ${d.tail_adjusted} 行）`:''}。</p>
    <h4 style="margin:8px 0">明细表（表头筛选后合计栏自动更新）</h4>
    <div id="invoice-detail-grid"></div>
    <div id="invoice-detail-total" class="inv-total-bar"></div>
    <h4 style="margin:14px 0 8px">汇总表（筛选日期：可按 年 / 月 / 日）</h4>
    <div id="invoice-summary-grid"></div>
    <div id="invoice-summary-total" class="inv-total-bar"></div>
    ${invFormHTML()}`;
  syncInvGrid('_invGrid', 'invoice-detail-grid', invCols(), d.detail_rows||[], {
    onRender: rows => renderInvTotal(rows, 'invoice-detail-total', DETAIL_MONEY),
    onAction: handleInvAction
  });
  syncInvGrid('_invSumGrid', 'invoice-summary-grid', invSummaryCols(), d.summary_rows||[], {
    onRender: rows => renderInvTotal(rows, 'invoice-summary-total', SUMMARY_MONEY)
  });
  renderInvManualList(d.manual_rows||[]);
}
function resetInvoiceReport(){
  ['inv-year','inv-month','inv-start','inv-end'].forEach(id=>{const el=document.getElementById(id);if(el) el.value='';});
  loadInvoiceReport();
}

/* ---------- 草稿核对（按权限控制操作） ---------- */
/* 状态筛选必须存在模块变量里：render() 会先把 #main 清成「加载中…」，
   此时再去读 #filterStatus 已经取不到元素，筛选会永远回落成「全部」。 */
let draftStatus = 'all';
function onDraftStatusChange(v){
  draftStatus = v || 'all';
  draftActMsg = '';
  render();
}
async function renderDrafts(main){
  const kind = currentTab==='approval'?'approval':currentTab==='contract'?'contract':currentTab==='ledger'?'ledger':currentTab==='invoice'?'invoice':'expense';
  const status = draftStatus;
  const d = await api(`/api/drafts?kind=${kind}&limit=2000&status=${status}`);
  const canConfirm = !!(me.permissions && me.permissions.confirm_draft);
  // 状态下拉带条数：确认过的行会从「待核对」里消失，必须让会计一眼看到去哪个状态找
  const cnt = d.counts || {};
  const cntAll = Object.values(cnt).reduce((a,b)=>a+b, 0);
  const opt = (v, label) => {
    const n = v==='all' ? cntAll : (cnt[v]||0);
    return `<option value="${v}" ${status===v?'selected':''}>${label}（${n}）</option>`;
  };
  const cols = d.columns.filter(c => c !== 'source_ref');
  const head = cols.map(c=>`<th>${esc(colLabel(c))}</th>`).join('')+'<th>状态</th><th>操作</th>';
  const body = d.rows.map(r=>{
    const cells = cols.map(c=>{
      let v = r[c]||'';
      // 枚举值中文化：审批类型、核对状态
      if(c==='approval_type' && TYPE_LABEL[v]) v = TYPE_LABEL[v];
      if(c==='draft_status' && DRAFT_STATUS_CN[v]) v = DRAFT_STATUS_CN[v];
      const money = /amount|total|received|receivable|income|expense|paid|cost|gross|unsettled/.test(c) && v!=='' && !isNaN(Number(v));
      return `<td title="${ae(v)}">${money?fmt(v):esc(v.length>30?v.slice(0,30)+'…':v)}</td>`;
    }).join('');
    const cls = r._status;
    const btn = cls==='pending'
      ? (canConfirm
          ? `<button class="btn primary" onclick="act('${encodeURIComponent(r._key)}','confirm')">确认</button> <button class="btn danger" onclick="act('${encodeURIComponent(r._key)}','reject')">退回</button>`
          : `<span class="tag">只读</span>`)
      : `<span class="tag ${cls}">${DRAFT_STATUS_CN[cls]||cls}</span>`;
    return `<tr>${cells}<td><span class="tag ${cls}">${DRAFT_STATUS_CN[cls]||cls}</span></td><td>${btn}</td></tr>`;
  }).join('');
  main.innerHTML = `
    <div class="panel"><h3>${tabName(currentTab)}（共 ${cntAll.toLocaleString()} 条，当前显示 ${d.rows.length}）</h3>
      ${draftActMsg?`<div class="note ok" id="draftActTip">${esc(draftActMsg)}</div>`:''}
      <div class="row">
        <select id="filterStatus" onchange="onDraftStatusChange(this.value)">
          ${opt('all','全部状态')}
          ${opt('pending','待核对')}
          ${opt('confirmed','已确认')}
          ${opt('rejected','已退回')}
        </select>
        <span class="muted">${canConfirm?'确认＝标记该行已核对（<b>不生成入账单据</b>）；退回进入异常队列。确认后的行请用上方状态切到「已确认」查看。所有操作写入审计日志。':'当前角色为只读，仅可查看，不能核对草稿。'}</span>
      </div>
      <div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
    </div>`;  if(kind==='contract'){
    main.insertAdjacentHTML('beforeend',`
      <div class="note amber"><b>本页是 CRM 合同核对台账</b>：点「确认」只是标记该行已核对，<b>不会生成入账单据</b>，也不会出现在合同大表里。正式入账请走「数据录入 → 录入类型=合同大表」，在「我的录入记录」里提交审批，审批通过并过账后才进报表。</div>
      <div class="row"><button class="btn sm primary" onclick="gotoContractEntry()">前往数据录入 → 合同大表</button></div>`);
  }
  if(kind==='invoice'){
    const yr=new Date().getFullYear();
    const years=Array.from({length:5},(_,i)=>`<option value="${yr-i}">${yr-i} 年</option>`).join('');
    const months=Array.from({length:12},(_,i)=>`<option value="${i+1}">${i+1} 月</option>`).join('');
    main.insertAdjacentHTML('beforeend',`
      <div class="panel" id="invoice-report-panel">
        <h3>CRM 发票明细表 / 汇总表（2026-12-01 起）</h3>
        <div class="row">
          <label class="muted">年</label><select id="inv-year" onchange="loadInvoiceReport()"><option value="">全部年份</option>${years}</select>
          <label class="muted">月</label><select id="inv-month" onchange="loadInvoiceReport()"><option value="">全部月份</option>${months}</select>
          <label class="muted">起</label><input type="date" id="inv-start" onchange="loadInvoiceReport()">
          <label class="muted">止</label><input type="date" id="inv-end" onchange="loadInvoiceReport()">
          <button class="btn sm" onclick="resetInvoiceReport()">重置</button>
          <button class="btn sm" onclick="exportInvCSV('detail')">导出明细表 CSV</button>
          <button class="btn sm" onclick="exportInvCSV('summary')">导出汇总表 CSV</button>
        </div>
        <div id="invoice-report-box"><p class="muted">正在读取 CRM 发票数据…</p></div>
      </div>`);
    loadInvoiceReport();
  }
}
let draftActMsg = '';
async function act(key, action){
  const r = await api('/api/drafts/confirm', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({key:decodeURIComponent(key), action, user:me.username, role:me.role})});
  if(!r.ok){ alert(r.error||'操作失败'); return; }
  // 确认过的行会从「待核对」视图消失，明确告诉会计去哪里找，避免以为没生效
  draftActMsg = action==='confirm'
    ? '已标记为「已确认」：该行已从当前视图移出，请把上方状态切到「已确认」查看。'
    : '已退回：可在上方状态「已退回」中查看。';
  render();
}

/* ---------- 年度成本预估 ---------- */
async function renderForecast(main){
  const f = await api('/api/forecast');
  const alloc = f.allocation || {};
  const rows = [
    ['人工/社保归集', (alloc.staff_by_department && alloc.staff_by_department.scope) || (alloc.staff_by_department ? '按人工明细所属部门核算' : '—')],
    ['部门分类', (alloc.staff_by_department && (alloc.staff_by_department.departments||[]).join(' / ')) || '—'],
    ['总部合计（人工/社保）', alloc.headquarters_staff || '—'],
    ['房租物业等固定办公费', alloc.beijing_fixed_office || '—'],
    ['总部费用池', alloc.headquarters_pool || '—'],
  ].map(([a,b])=>`<tr><td>${esc(a)}</td><td>${esc(b)}</td></tr>`).join('');
  const gap = f.coverage_gap || 0;
  const gapText = `${gap < 0 ? '缺口' : '盈余'} ¥${fmt(Math.abs(gap))}`;
  const gapHtml = gap < 0
    ? `<div class="note" style="background:#fff1f0;border-color:#f5c2c0;color:#b42318"><b>收入覆盖固定基础成本：${gapText}</b>（已含公司社保、公积金与房租固定月租）</div>`
    : `<div class="note ok"><b>收入覆盖固定基础成本：${gapText}</b>（已含公司社保、公积金与房租固定月租）</div>`;
  // 月度实际成本 vs 预估成本：同为四项固定基础成本，逐项可比
  const mc = f.monthly_cost||[];
  const readyRows = mc.filter(x=>x.actual_ready);
  const costSvg = mc.length ? lineChart([
    {name:'实际成本（四项已确定）', data:readyRows.map(x=>({x:x.month.slice(5)+'月', y:x.actual_total,
      tip:`工资 ¥${chartFmt(x.actual_labor)} / 社保 ¥${chartFmt(x.actual_social)} / 公积金 ¥${chartFmt(x.actual_fund)} / 房租 ¥${chartFmt(x.actual_rent)}`})), color:'#b03737'},
    {name:'预估成本（四项刚性）', data:mc.map(x=>({x:x.month.slice(5)+'月', y:x.estimated_total})), color:'#1f5fa8'}
  ], {height:280}) : '<div class="muted">暂无月度成本数据</div>';
  const pair = (a,e,ready)=>ready
    ? `¥${fmt(a)} <span class="muted">/ ¥${fmt(e)}</span>`
    : `<span class="muted">待确认 / ¥${fmt(e)}</span>`;
  const statusText = x => x.actual_status || (x.occurred?'已发生':'未发生');
  const costRows = mc.map(x=>{
    const ready = !!x.actual_ready;
    return `<tr${ready?'':' style="opacity:.62"'}>
      <td>${esc(x.month)}</td><td>${esc(statusText(x))}</td>
      <td>${pair(x.actual_labor,x.estimated_labor,ready)}</td>
      <td>${pair(x.actual_social,x.estimated_social,ready)}</td>
      <td>${pair(x.actual_fund,x.estimated_fund,ready)}</td>
      <td>${pair(x.actual_rent,x.estimated_rent,ready)}</td>
      <td>${pair(x.actual_total,x.estimated_total,ready)}</td>
      <td>${ready?(x.actual_total-x.estimated_total>=0?'+':'')+fmt(x.actual_total-x.estimated_total):'—'}</td></tr>`;
  }).join('');
  const actualSum = readyRows.reduce((s,x)=>s+x.actual_total,0);
  const estReadySum = readyRows.reduce((s,x)=>s+x.estimated_total,0);
  const estSum = mc.reduce((s,x)=>s+x.estimated_total,0);
  const fa = f.forecast_adjustment || {};
  const adjRows = (fa.changes||[]).map(c=>`<tr>
    <td>${esc(c.effective_month)}</td><td>${esc(c.type)}</td><td>${esc(c.name)}</td>
    <td>${c.labor_delta>=0?'+':''}${fmt(c.labor_delta)}</td>
    <td>${c.social_delta>=0?'+':''}${fmt(c.social_delta)}</td>
    <td>${c.fund_delta>=0?'+':''}${fmt(c.fund_delta)}</td>
    <td>${esc(c.note)}</td></tr>`).join('') || '<tr><td colspan="7" class="muted">暂无人员变动调整</td></tr>';
  main.innerHTML = `
    <div class="panel"><h3>年度收入成本预估（${esc(f.period)}）</h3>
      <div class="note blue"><b>统计口径：</b>${esc(f.data_scope)}；已排除取消/拒绝合同 ${f.excluded_cancelled} 条</div>
      <div class="grid2">
        <div><h3>收入端</h3><ul>
          <li>年框合同直接预估：¥${fmt(f.revenue.framework_contract)}</li>
          <li>其他已签合同：¥${fmt(f.revenue.other_signed_contract)}</li>
          <li><b>已确认收入合计：¥${fmt(f.revenue.total_confirmed)}</b></li>
          <li>${esc(f.revenue.pipeline)}</li>
        </ul><p class="hint">${esc(f.revenue.note)}</p></div>
        <div><h3>固定基础成本</h3><p>${esc(f.fixed_base_cost.note)}</p><ul>${f.fixed_base_cost.items.map(i=>`<li>${esc(i)}</li>`).join('')}</ul></div>
      </div>
      ${gapHtml}
      <p class="hint">变动成本：${esc(f.variable_cost)}</p>
    </div>
    <div class="panel"><h3>月度成本：实际 vs 预估</h3>
      <p class="hint">${esc(f.monthly_cost_note||'')}</p>
      ${costSvg}
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><b>¥${chartFmt(actualSum)}</b><span>已确定月份实际成本（四项）</span></div>
        <div class="kpi"><b>¥${chartFmt(estReadySum)}</b><span>已确定月份预估成本（四项）</span></div>
        <div class="kpi"><b style="color:${actualSum-estReadySum>0?'var(--red)':'var(--green)'}">¥${chartFmt(actualSum-estReadySum)}</b><span>同月份实际超出预估</span></div>
        <div class="kpi"><b>¥${chartFmt(estSum)}</b><span>全年预估成本合计（按人员变动调整）</span></div>
      </div>
      <div class="table-wrap"><table><thead><tr><th>月份</th><th>状态</th><th>人员基本工资<br><span class="muted">实际 / 预估</span></th><th>公司社保<br><span class="muted">实际 / 预估</span></th><th>公司公积金<br><span class="muted">实际 / 预估</span></th><th>房租固定月租<br><span class="muted">实际 / 预估</span></th><th>四项合计<br><span class="muted">实际 / 预估</span></th><th>差额</th></tr></thead>
        <tbody>${costRows}</tbody></table></div>
      <p class="hint">实际成本与预估成本项目组成完全一致，均为四项刚性固定基础成本；房租按固定月租平均值逐月确认，预估成本自最近实际月份后按人员变动调整。日记账全口径经营支出仅作核对，不再作为实际成本。四项数据未齐的月份状态显示「未确定」，实际成本不显示；11/12 月工资表经会计确认导入后会自动转为「已确定」。PostgreSQL 迁移后改为实时库表。</p>
    </div>
    <div class="panel"><h3>人员变动对预估成本的调整</h3>
      <p class="hint">${esc(fa.rule||'')} 基准月 ${esc(fa.base_period||'')}，调整后全年预估 ¥${fmt(fa.annual_estimated_total||0)}（基准年化 ¥${fmt(fa.annual_baseline_total||0)}）。</p>
      <div class="table-wrap"><table><thead><tr><th>生效月份</th><th>类型</th><th>姓名</th><th>工资变动</th><th>社保变动</th><th>公积金变动</th><th>说明</th></tr></thead><tbody>${adjRows}</tbody></table></div>
    </div>
    <div class="panel"><h3>成本分摊规则（2026-11-30 修订，取消按人头分摊）</h3>
      <div class="table-wrap"><table><thead><tr><th>项目</th><th>规则</th></tr></thead><tbody>${rows}</tbody></table></div></div>
    <div class="panel"><h3>风险提示</h3><ul>${f.risk.map(r=>`<li>${esc(r)}</li>`).join('')}</ul></div>`;
}

/* ---------- 合同到期提醒（全员只读） ---------- */
async function renderContractExpiry(main){
  const d = await api('/api/contract-expiry');
  contractBannerCache = d;
  const c = d.counts||{};
  const statusClass = s => ({expired:'bad',urgent:'bad',soon:'warn',later:'',unfilled:'muted'}[s]||'');
  const dayText = x => x.days_left===null?'—':(x.days_left<0?`已过期 ${-x.days_left} 天`:`${x.days_left} 天`);
  const rowHtml = x => `<tr class="${x.status==='expired'?'row-expired':''}">
    <td>${esc(x.name)}</td><td>${esc(x.dept)}</td>
    <td>${esc(x.contract_end_date||'—')}</td><td>${esc(dayText(x))}</td>
    <td><span class="tag ${statusClass(x.status)}">${esc(x.status_cn)}</span></td>
    <td>${esc(x.contract_type||'—')}</td><td>${esc(x.join_date||'—')}</td></tr>`;
  const rows = (d.items||[]).map(rowHtml).join('');
  const unfilled = (d.items||[]).filter(x=>x.status==='unfilled');
  const remind = (d.items||[]).filter(x=>['expired','urgent','soon'].includes(x.status));
  const remindRows = remind.map(rowHtml).join('');
  const emptyTip = !d.field_available
    ? `<div class="note amber"><b>数据源提示：</b>${esc(d.field_note||'钉钉合同到期字段未录入')}。当前共 ${unfilled.length} 人待补录；补录后重新同步花名册，本页与顶部提醒条会自动生效，无需改代码。</div>`
    : '';
  main.innerHTML = `
    <div class="note ok"><b>合同到期提醒</b> · 全员只读 · 数据源：${esc(d.source)} · 花名册同步时间 ${esc(d.generated_at||'—')} · 按 ${esc(d.today)} 计算</div>
    ${emptyTip}
    <div class="kpis">
      <div class="kpi"><b>${d.remind_count||0}</b><span>60天内需提醒（含已过期）</span></div>
      <div class="kpi"><b>${c.expired||0}</b><span>已过期</span></div>
      <div class="kpi"><b>${c.urgent||0}</b><span>30天内到期</span></div>
      <div class="kpi"><b>${c.soon||0}</b><span>31-60天到期</span></div>
      <div class="kpi"><b>${c.unfilled||0}</b><span>待HR补录到期日</span></div>
      <div class="kpi"><b>${d.total||0}</b><span>花名册在职人数</span></div>
    </div>
    <div class="panel"><h3>需提醒人员（${remind.length}）</h3>
      ${remind.length?`<div class="table-wrap"><table><thead><tr><th>姓名</th><th>部门</th><th>合同到期日</th><th>剩余天数</th><th>状态</th><th>合同类型</th><th>入职日期</th></tr></thead><tbody>${remindRows}</tbody></table></div>`
        :'<div class="note">当前无 60 天内到期或已过期的合同。</div>'}
    </div>
    <div class="panel"><h3>全部在职员工合同状态（${d.total||0}）</h3>
      <div class="table-wrap"><table><thead><tr><th>姓名</th><th>部门</th><th>合同到期日</th><th>剩余天数</th><th>状态</th><th>合同类型</th><th>入职日期</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="hint">提醒规则：到期前 ${d.remind_days} 天起在顶部显示全员提醒条；30 天内与已过期标红。到期日取自钉钉智能人事「现合同到期日」，未填的不参与到期计算。</p>
    </div>`;
}

/* ---------- 钉钉同步（管理员） ---------- */
async function renderDingtalk(main){
  const [d, months]=await Promise.all([api('/api/dingtalk/status'), loadDingtalkMonths()]);
  if(!dtCurrentPeriod || !months.some(m=>m.period===dtCurrentPeriod)){
    dtCurrentPeriod = d.api_period || (d.api_compare&&d.api_compare.period) || '2026-10';
  }
  const diff=await api('/api/dingtalk/differences?period='+encodeURIComponent(dtCurrentPeriod));
  const log=d.last_sync||{};
  const q=log.quality||{};
  const ok=log.status==='success';
  const cmp=d.api_compare||{};
  const pre=(d.prerequisites||[]).map(x=>`<li>${esc(x)}</li>`).join('');
  const allWarns=[...(q.warnings||[])];
  const warns=allWarns.map(w=>`<li>${esc(w)}</li>`).join('');
  const canSync=!!(me.permissions&&(me.permissions.sync_data||me.permissions.manage_users));
  const signoff=d.diff_signoff||null;
  const items=diff.items||[];
  const diffItems=items.filter(x=>x.type==='差异');
  // 服务端签认结论优先；前端本地选择只覆盖当前浏览器
  const signedMap={};
  (signoff&&signoff.records||[]).forEach(s=>{ signedMap[s.name+'|'+s.field]=s.decision; });
  window._dtDiffs={period:diff.period||dtCurrentPeriod, items, diffs:diffItems, signedMap};
  const selectVal=(x)=>{
    const dec=diffDecision(window._dtDiffs,x);
    if(dec==='采用钉钉API') return '采用API';
    if(dec==='采用签字版') return '采用签字版';
    if(dec==='有异议') return '有异议';
    return '';
  };
  const diffRows=items.map((x,i)=>{
    const isDiff=x.type==='差异';
    const chk=isDiff?selectVal(x):'';
    const opts=[['','待核对'],['采用签字版','采用签字版'],['采用API','采用钉钉API'],['有异议','有异议/需查']]
      .map(([v,t])=>`<option value="${v}" ${chk===v?'selected':''}>${t}</option>`).join('');
    const conclusion=isDiff
      ? `<select onchange="setDiffCheck('${ae(diff.period||'')}','${ae(x.name)}','${ae(x.field)}',this.value)">${opts}</select>`
      : `<span class="muted">${esc(x.decision||'需人工核对')}</span>`;
    const signed=(x.signed_value===''||x.signed_value==null)?'（空）':esc(String(x.signed_value));
    const apiVal=(x.api_value===''||x.api_value==null)?'—':esc(String(x.api_value));
    return `<tr${x.employee_status==='last_month'?' class="departing-row"':''}>
      <td>${i+1}</td><td>${esc(x.type)}</td><td>${esc(x.name||'—')}</td>
      <td>${esc(x.field_cn||dtFieldCN(x.field))}</td><td>${signed}</td><td>${apiVal}</td>
      <td>${x.delta>0?'+':''}${esc(String(x.delta||''))}</td>
      <td>${esc(x.note||'—')}</td><td>${conclusion}</td>
      <td>${x.employee_status==='last_month'?'离职':'在职'}</td></tr>`;
  }).join('');
  const dist=diffItems.length
    ? '<li>差异 '+diffItems.length+' 处</li>'
    : '<li>无差异</li>';
  const signoffBanner=(signoff&&signoff.period===diff.period)
    ?`<div class="note ok"><b>已完成签认（${esc(signoff.signed_at)}）：</b>${esc(signoff.policy)}。正式考勤已按此口径落地，可导出核对表留档。</div>`:'';
  const unavailable=diff.status==='unavailable';
  const diffPanel=`
    <div class="panel"><h3>钉钉考勤差异核对清单（${esc(diff.period||'—')}）</h3>
      ${signoffBanner}
      ${unavailable?`<div class="note">本月钉钉接口不可查：${esc(diff.reason||'无可用抓取数据')}。差异清单为空。</div>`:''}
      <div class="note"><b>共 ${diff.difference_count||0} 处差异、${diff.anomaly_count||0} 条其他异常：</b>
        本月状态为「离职」的 ${diff.last_month_count||0} 人已保留并整行标红；超过最后在职月份的 ${diff.excluded_count||0} 条已剔除。${items.length?'下方列出异常明细，可逐条选择采用口径（本机浏览器留痕）并导出 CSV。':'本月无异常差异，清单为空。'}</div>
      ${(diff.last_month_count||0)?'<div class="note" style="background:#ffd9d9;border-color:#e9b8b8;color:#8b0000"><b>红色行 = 离职当月人员：</b>请重点复核这些行的考勤与工资。</div>':''}
      <div class="grid2">
        <div><h3>按字段分布</h3><ul>${dist}</ul></div>
        <div><h3>核对进度与操作</h3><ul>
          <li><b id="dt-check-progress">${esc(diffProgressText())}</b></li>
          <li>查询窗口：${esc((diff.query_window||{}).from||'—')} 至 ${esc((diff.query_window||{}).to||'—')}</li>
          <li>在职人数：${esc(String(diff.users_queried||'—'))} 人</li>
          <li>生成时间：${esc(diff.generated_at||'—')}</li>
          <li>数据来源：${esc(diff.source||'—')}</li>
        </ul>
        <button class="btn" onclick="exportDiffCSV()">导出核对表（CSV）</button></div>
      </div>
      ${items.length?`<div class="table-wrap"><table><thead><tr><th>序号</th><th>类型</th><th>姓名</th><th>字段</th><th>签字版</th><th>钉钉API/值</th><th>差值</th><th>说明</th><th>核对结论</th><th>在职状态</th></tr></thead><tbody>${diffRows}</tbody></table></div>`:''}
      <p class="hint">说明：应出勤天数 = 当月应出勤工作日数；实际出勤天数 = 钉钉“出勤天数”/签字版实际出勤。两项已拆开核对，不再用实际出勤冒充应出勤；加班差异需对照打卡记录确认。Excel 空值与 API 0 已视为一致并过滤，不在清单内。</p>
    </div>`;
  const monthLabel=m=>{
    const n=(m.status==='ok'?'':(m.status==='pending_confirm'?'待签认·':''))+m.rows+' 人在职';
    return n||'不可查';
  };
  const monthOptions=months.map(m=>`<option value="${ae(m.period)}" ${m.period===dtCurrentPeriod?'selected':''}>${esc(m.period)}（${esc(monthLabel(m))}）</option>`).join('');
  main.innerHTML=`
    <div class="panel"><h3>钉钉考勤同步</h3>
      <div class="note blue"><b>只读同步：</b>系统只从钉钉拉数据写入考勤暂存区，不向钉钉回写补卡/请假审批。同步后仍需会计核对才能进入算薪。</div>
      <div class="row" style="margin-bottom:12px">
        <label>期间 <select id="dt-period-select" onchange="onDingtalkPeriodChange(this.value)">${monthOptions}</select></label>
        <span class="hint">差异清单、历史考勤与 API 同步均使用此期间；离职人员已自动剔除。</span>
      </div>
      <div class="grid2">
        <div><h3>当前状态</h3><ul>
          <li>配置版本：${esc(d.config_version)}</li>
          <li>当前模式：${esc(d.mode)}（API 启用：${d.api_enabled?'是':'否'}）</li>
          <li>已同步在职人数：${d.row_count} 人（其中离职当月 ${d.last_month_count||0} 人标红；离职名单共 ${d.excluded_total||d.excluded_count||0} 人）</li>
          <li>字段覆盖：${d.field_covered} / ${d.field_total}${(d.missing_fields||[]).length?'（整列为空：'+esc(d.missing_fields.join('、'))+'）':''}</li>
          <li>最近同步：${esc(log.sync_finished_at||'—')} · ${ok?'成功':esc(log.status||'未同步')}</li>
        </ul></div>
        <div><h3>数据质量</h3><ul>
          <li>错误：${(q.errors||[]).length} 项</li><li>警告：${(q.warnings||[]).length} 项</li>
          <li>唯一 userId：${q.unique_userid||'—'}</li>
        </ul>${warns?`<div class="note"><b>需人工核对：</b><ul>${warns}</ul></div>`:''}</div>
      </div>
      ${canSync?`<div class="row" style="margin-top:12px">
        <button class="btn primary" onclick="runDingtalkSync('excel')">从签字汇总同步（覆盖正式）</button>
        <button class="btn" onclick="runDingtalkSync('api')">从钉钉 API 同步（生成待确认）</button>
        ${(cmp.period===diff.period&&diff.status==='ok')?`<button class="btn" onclick="runDingtalkSync('api',true)">应用到正式考勤</button>`:''}
      </div>
      <p class="hint">API 取数：应出勤天数、实际出勤天数（钉钉“出勤天数”）、迟到次数/时长、严重迟到、早退、上下班缺卡、旷工、三类加班；事假/病假/年假由钉钉请假接口按 leave_code 自动取数（权限已开通）。「应用到正式考勤」仅对已签认的 ${esc(cmp.period||'期间')} 开放。</p>`:'<p class="muted">当前角色只读，不能触发同步。</p>'}
    </div>
    <div class="panel"><h3>CRM 数据抓取</h3>
      <div class="note blue"><b>只读抓取：</b>从 CRM 拉取销售合同、媒介合同、付款、报销、开票等 10 类实体，写入暂存区（草稿）供报表使用，不回写 CRM。凭据仅在本地读取，不会显示在页面。</div>
      ${canSync?`<div class="row" style="margin-top:12px">
        <button class="btn" onclick="runCrmSync()">立即从 CRM 抓取数据</button>
        <span class="hint" id="crm-sync-msg"></span>
      </div>`:'<p class="muted">当前角色只读，不能触发抓取。</p>'}
    </div>
    ${diffPanel}
    <div class="panel"><h3>历史月份考勤查询（2026 年）</h3>
      <div class="note blue">已抓取的月份可查看每人在职汇总值与请假天数；数据为钉钉原始值，<b>未经财务核对确认，不作为算薪依据</b>。月份跟随上方「期间」；1–4 月钉钉接口不支持查询更早数据。</div>
      <div id="dt-month-detail"><p class="muted">正在读取…</p></div>
    </div>
    <div class="panel"><h3>API 模式启用前置条件</h3><ul>${pre||'<li>暂无</li>'}</ul>
      <p class="hint">凭证从环境变量 ${esc((d.credential_env||{}).app_key||'DINGTALK_APP_KEY')} / ${esc((d.credential_env||{}).app_secret||'DINGTALK_APP_SECRET')} 读取，不写入配置文件。接口每次取数跨度不超过31天，触及上限或权限不足会明确失败，不会截断当成功。</p>
    </div>`;
  const current=months.find(m=>m.period===dtCurrentPeriod);
  // 待签认（pending_confirm）也有完整钉钉 API 数据，只是不能作为算薪依据；
  // 之前只有 status==='ok' 才显示，导致刚抓到的最新月份被误判为「不可查」。
  if(current && (current.status==='ok' || current.status==='pending_confirm')){
    showDingtalkMonth(dtCurrentPeriod);
  }else{
    const box=document.getElementById('dt-month-detail');
    if(box) box.innerHTML='<div class="note">'+esc((current&&current.reason)||'本月无可查询的钉钉考勤数据。')+'</div>';
  }
}
async function runDingtalkSync(mode,apply){
  const periodEl=document.getElementById('dt-period-select');
  const period=periodEl?periodEl.value.trim():dtCurrentPeriod;
  const msg=mode==='excel'
    ?'确定从签字汇总 Excel 同步？将直接覆盖当前正式考勤暂存区。'
    :(apply?'确定把 API 待确认结果应用到正式考勤？此操作会影响后续算薪，请先核对上方差异清单。':'确定从钉钉 API 拉取考勤？结果先写入待确认文件，不会覆盖正式考勤。');
  if(!confirm(msg)) return;
  const body={mode};
  if(mode==='api'){ if(period) body.period=period; if(apply) body.apply=true; }
  const r=await api('/api/dingtalk/sync',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  alert(r.ok?('同步成功：'+(r.result.written_rows||0)+' 人在职'+(r.result.applied_to_official?'（已应用到正式考勤）':'（待确认文件）')):('同步失败：'+((r.result&&r.result.error)||r.error||'未知错误')));
  if(period) dtCurrentPeriod=period;
  dtMonthCache=null;
  render();
}
async function runCrmSync(){
  if(!confirm('确定从 CRM 抓取数据？将更新暂存区（草稿），报表数据会随之刷新；不会回写 CRM。')) return;
  const msg=document.getElementById('crm-sync-msg');
  if(msg) msg.textContent='正在抓取，可能需要 7–10 分钟，请勿关闭页面…';
  const r=await api('/api/crm/sync',{method:'POST',headers:{'Content-Type':'application/json'},
    body:'{}'});
  const summary=r.summary||{};
  const failed=Object.entries(summary).filter(([k,v])=>v&&v.error);
  const line=Object.entries(summary).map(([k,v])=>`${k}: ${v&&v.error?('失败 '+v.error):((v&&v.rows||0)+' 行')}`).join('；');
  if(msg) msg.textContent='';
  alert(r.ok
    ?('CRM 抓取完成：'+line)
    :('CRM 抓取失败：'+((r.error)||('部分实体失败：'+failed.map(([k])=>k).join('、')))));
}

/* ---------- 人员在职台账（离职判断唯一数据源） ---------- */
async function renderEmployeeLedger(main){
  const d=await api('/api/ledger');
  const canReview=!!(me.permissions&&me.permissions.review_entry);
  const recs=d.records||[];
  const rows=recs.map((r,i)=>`<tr${r.last_work_month?' class="departing-row"':''}>
    <td>${esc(r.name)}</td><td>${esc(r.user_id||'—')}</td>
    <td>${esc(r.status||'—')}</td><td>${esc(r.last_work_month||'—')}</td>
    <td>${esc(r.source||'—')}</td><td>${esc(r.note||'—')}</td>
    <td><button class="btn sm" onclick="editLedgerRecord(${i})">编辑</button>
        <button class="btn sm danger" onclick="deleteLedgerRecord(${esc(r.name)})">删除</button></td></tr>`).join('');
  const dr=d.draft||{};
  const draftRecs=dr.records||[];
  const hasDraft=dr.status==='pending_confirm'&&draftRecs.length>0;
  const allExist=hasDraft&&draftRecs.every(x=>x.already_in_ledger);
  const draftRows=draftRecs.map((x,i)=>`<tr${x.already_in_ledger?' style="opacity:.55"':''}>
    <td><input type="checkbox" id="draft-${i}" ${x.already_in_ledger?'disabled':''} ${x.already_in_ledger?'':'checked'}></td>
    <td>${esc(x.name||'—')}${x.already_in_ledger?' <span class="tag">已在台账</span>':''}</td><td>${esc(x.user_id||'—')}</td>
    <td>${esc(x.status_cn||'—')}</td><td>${esc(x.last_work_month||'—')}</td>
    <td>${esc(x.main_dept_name||'—')}</td></tr>`).join('');
  main.innerHTML=`
    <div class="panel"><h3>人员在职台账</h3>
      <div class="note blue">台账是离职判断的唯一数据源：离职员工在其最后在职月份标红并纳入核算，之后月份自动剔除。钉钉、签字版 Excel、工资表都没有离职状态字段，因此离职必须在此维护。</div>
      <div class="row" style="margin-top:10px">
        <button class="btn primary" onclick="showLedgerForm()">新增人员</button>
        <span class="muted">台账版本 ${esc(d.version||'')} · 共 ${recs.length} 人</span>
      </div>
      <div id="ledger-form-box"></div>
      <div class="table-wrap"><table><thead><tr><th>姓名</th><th>钉钉用户ID</th><th>状态</th><th>最后在职月</th><th>来源</th><th>备注</th><th>操作</th></tr></thead>
        <tbody>${rows||'<tr><td colspan="7">台账为空，请新增人员</td></tr>'}</tbody></table></div>
    </div>
    <div class="panel"><h3>按月份查看在职人员</h3>
      <div class="row">
        <label>统计月份</label>
        <select id="ledger-month-select" onchange="loadLedgerMonthly(this.value)"><option value="">加载中…</option></select>
        <span class="muted">与钉钉月度明细、核算口径一致；离职员工在最后在职月份计入并标红，之后月份剔除</span>
      </div>
      <div id="ledger-month-summary" class="kpis"></div>
      <div id="ledger-month-detail"></div>
    </div>
    <div class="panel"><h3>钉钉自动抓取 · 待确认</h3>
      <div class="note">由「离职同步器」从钉钉智能人事抓取的结果先进入这里，财务核对后再写入台账。状态：${esc(dr.status||'无草稿')}${dr.generated_at?' · 抓取于 '+esc(dr.generated_at):''}</div>
      ${dr.note?`<div class="note muted">${esc(dr.note)}</div>`:''}
      ${hasDraft?`${allExist?`<div class="note ok">草稿中 ${draftRecs.length} 人已全部存在于台账，无需重复写入；可点「驳回草稿」清理此待确认项。</div>`:''}
        <div class="table-wrap"><table><thead><tr><th>选</th><th>姓名</th><th>钉钉用户ID</th><th>状态</th><th>最后工作日</th><th>离职前部门</th></tr></thead>
        <tbody>${draftRows}</tbody></table></div>
        <div class="row" style="margin-top:10px">
          ${canReview?`${allExist?'':`<button class="btn primary" onclick="confirmLedgerDraft()">确认选中项写入台账</button>`}
          <button class="btn" onclick="dismissLedgerDraft()">驳回草稿</button>`:'<span class="muted">当前角色无核对权限</span>'}
        </div>`
      :`<div class="muted">暂无待确认草稿。需在钉钉后台开通「智能人事」并为应用申请「智能人事个人信息读权限」，然后由管理员运行离职同步器。</div>`}
    </div>`;
  window._ledgerRecords=recs;
  window._ledgerDraftCount=draftRecs;
  loadLedgerMonthly(window._ledgerMonthlyPeriod||'');
}
async function loadLedgerMonthly(period){
  const sel=document.getElementById('ledger-month-select');
  const sum=document.getElementById('ledger-month-summary');
  const box=document.getElementById('ledger-month-detail');
  if(!sel||!sum||!box) return;
  try{
    const url=period?('/api/ledger/monthly?period='+encodeURIComponent(period)):'/api/ledger/monthly';
    const d=await api(url);
    if(d.error){ sum.innerHTML=''; box.innerHTML='<div class="note warn-note">'+esc(d.error)+'</div>'; return; }
    const months=d.months||[];
    const cur=d.period||period;
    window._ledgerMonthlyPeriod=cur;
    sel.innerHTML=months.map(m=>`<option value="${esc(m)}"${m===cur?' selected':''}>${esc(m)}</option>`).join('');
    sum.innerHTML=`<div class="kpi"><b>${d.total||0}</b><span>${esc(cur)} 在职总人数</span></div>
      <div class="kpi"><b>${d.last_month_count||0}</b><span>其中离职当月（标红）</span></div>
      <div class="kpi"><b>${d.excluded_count||0}</b><span>已离职剔除行</span></div>`;
    const rows=(d.rows||[]).map(r=>`<tr${r.status==='离职当月'?' class="departing-row"':''}>
      <td class="name-col">${esc(r.name)}</td><td>${esc(r.dept||'—')}</td>
      <td>${esc(r.dingtalk_userid||'—')}</td><td>${esc(r.status||'—')}</td>
      <td>${esc(r.last_work_month||'—')}</td><td>${esc(r.ledger_status||'—')}</td>
      <td>${esc(r.source||'—')}</td></tr>`).join('');
    box.innerHTML=`<div class="table-wrap"><table><thead><tr><th>姓名</th><th>部门</th><th>钉钉用户ID</th><th>状态</th><th>最后在职月</th><th>台账状态</th><th>来源</th></tr></thead>
      <tbody>${rows||'<tr><td colspan="7">该月无在职人员明细</td></tr>'}</tbody></table></div>
      ${d.note?`<div class="note muted">${esc(d.note)}</div>`:''}`;
    if(typeof applyNameColStyle==='function') applyNameColStyle();
  }catch(e){
    sum.innerHTML='';
    box.innerHTML='<div class="note warn-note">月度在职明细加载失败：'+esc(e&&e.message||e)+'</div>';
  }
}
function showLedgerForm(idx){
  const box=document.getElementById('ledger-form-box');
  const r=typeof idx==='number'?window._ledgerRecords[idx]:null;
  box.innerHTML=`<div class="note blue" style="margin-top:10px">
    <div class="row">
      <input id="lgName" placeholder="姓名" value="${ae(r&&r.name||'')}">
      <input id="lgUid" placeholder="钉钉用户ID(选填)" value="${ae(r&&r.user_id||'')}">
      <select id="lgStatus"><option value="已离职" ${(!r||r.status==='已离职')?'selected':''}>已离职</option><option value="在职" ${(r&&r.status==='在职')?'selected':''}>在职</option></select>
      <input id="lgMonth" placeholder="最后在职月 YYYY-MM" value="${ae(r&&r.last_work_month||'')}">
      <button class="btn primary" onclick="saveLedgerRecord()">保存</button>
      <button class="btn" onclick="document.getElementById('ledger-form-box').innerHTML=''">取消</button>
    </div></div>`;
  window._ledgerEditName=r?r.name:null;
}
function editLedgerRecord(idx){ showLedgerForm(idx); }
async function saveLedgerRecord(){
  const values={name:document.getElementById('lgName').value.trim(),
    user_id:document.getElementById('lgUid').value.trim(),
    status:document.getElementById('lgStatus').value,
    last_work_month:document.getElementById('lgMonth').value.trim()};
  if(window._ledgerEditName&&window._ledgerEditName!==values.name){
    await api('/api/ledger/delete',{method:'POST',body:JSON.stringify({name:window._ledgerEditName})});
  }
  const r=await api('/api/ledger/upsert',{method:'POST',body:JSON.stringify({values})});
  if(r.error){ alert(r.error); return; }
  render();
}
async function deleteLedgerRecord(name){
  if(!confirm('确定从台账删除 '+name+'？删除后该人员将按在职处理。')) return;
  const r=await api('/api/ledger/delete',{method:'POST',body:JSON.stringify({name})});
  if(r.error){ alert(r.error); return; }
  render();
}
async function confirmLedgerDraft(){
  const indices=[];
  const cnt=(window._ledgerDraftCount||[]).length;
  for(let i=0;i<cnt;i++){ const el=document.getElementById('draft-'+i); if(el&&el.checked&&!el.disabled) indices.push(i); }
  if(!indices.length){ alert('所选人员均已在台账，无需重复写入'); return; }
  const r=await api('/api/ledger/confirm',{method:'POST',body:JSON.stringify({indices})});
  if(r.error){ alert(r.error); return; }
  alert('已写入台账：'+(r.added||[]).join('、'));
  render();
}
async function dismissLedgerDraft(){
  if(!confirm('确定驳回本次钉钉抓取草稿？')) return;
  const r=await api('/api/ledger/dismiss',{method:'POST',body:'{}'});
  if(r.error){ alert(r.error); return; }
  render();
}

/* ---------- 关账管理（会计发起 → 独立批准人批准/驳回） ---------- */
const STATUS_CN={open:'未关账',pending_approval:'待批准',closed:'已关账',rejected:'已驳回'};
const ACTION_CN={close:'关账',reopen:'反关账',period_close:'关账',period_reopen:'反关账',rule_change:'规则变更',formal_payroll:'正式算薪'};
const ROLE_CN={accountant:'会计',admin:'系统管理员',approver:'独立批准人',cashier:'出纳',media:'媒介后期',ceo:'CEO',vp:'副总裁'};
function roleCN(k){ return ROLE_CN[k] || k; }
async function renderPeriod(main){
  const d=await api('/api/period');
  const p=d.permissions||{};
  const sod=d.sod||{};
  const dual=(sod.dual_control_actions||[]).filter(x=>/period/.test(x.action))
    .map(x=>`<li>${esc(ACTION_CN[x.action]||x.action)}：${esc(roleCN(x.initiator))} 发起 → ${esc(roleCN(x.approver))} 批准</li>`).join('');
  const rows=(d.items||[]).map(it=>{
    const st=it.status||'open';
    const tag=`<span class="tag ${st==='pending_approval'?'pending':st==='closed'?'confirmed':st==='rejected'?'rejected':''}">${STATUS_CN[st]||esc(st)}</span>`;
    let ops='—';
    if(st==='open'||st==='rejected'){
      ops=p.initiate?`<button class="btn primary" onclick="periodAct('${ae(it.period)}','close')">发起关账</button>`
                     :'<span class="muted">仅会计可发起</span>';
    }else if(st==='pending_approval'){
      const canApprove=it.action==='close'?p.approve_close:p.approve_reopen;
      const self=(it.requested_by===me.username);
      ops=canApprove&&!self
        ? `<button class="btn primary" onclick="periodDecide('${ae(it.period)}','approve')">批准</button> <button class="btn danger" onclick="periodDecide('${ae(it.period)}','reject')">驳回</button>`
        : (self?'<span class="muted">你发起的，需他人批准</span>':'<span class="muted">仅独立批准人可批准</span>');
    }else if(st==='closed'){
      ops=p.initiate?`<button class="btn" onclick="periodAct('${ae(it.period)}','reopen')">发起反关账</button>`
                     :'<span class="muted">只读</span>';
    }
    return `<tr><td>${esc(it.period)}</td><td>${tag}</td><td>${esc(it.action?ACTION_CN[it.action]||it.action:'—')}</td>
      <td>${esc(it.requested_by||'—')}</td><td>${esc(it.requested_at||'—')}</td>
      <td>${esc(it.approved_by||'—')}</td><td>${ops}</td></tr>`;
  }).join('');
  main.innerHTML=`
    <div class="panel"><h3>关账管理</h3>
      <div class="note blue"><b>职责分离：</b>${dual?`<ul>${dual}</ul>`:esc(sod.principle||'会计发起，独立批准人批准')}
        <span class="muted">审计记录不可覆盖；禁止批准自己发起的申请。</span></div>
      <div class="table-wrap"><table><thead><tr><th>期间</th><th>状态</th><th>动作</th><th>发起人</th><th>发起时间</th><th>批准人</th><th>操作</th></tr></thead>
        <tbody>${rows||'<tr><td colspan="7">暂无可用期间</td></tr>'}</tbody></table></div>
    </div>`;
}
async function periodAct(period,action){
  const r=await api('/api/period/request',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({period,action,user:me.username})});
  if(r.ok) render(); else alert(r.error||'操作失败');
}
async function periodDecide(period,decision){
  const r=await api('/api/period/approve',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({period,decision,user:me.username})});
  if(r.ok) render(); else alert(r.error||'操作失败');
}

/* ---------- 审计日志 ---------- */
let auditFilter={action:'',user:'',keyword:''};
function setAuditFilter(k,v){ auditFilter[k]=v; }
async function renderAudit(main){
  const {action,user,keyword}=auditFilter;
  const params=new URLSearchParams({limit:'500'});
  if(action) params.set('action',action);
  if(user) params.set('user',user);
  if(keyword) params.set('keyword',keyword);
  const d=await api('/api/audit?'+params.toString());
  const acts=[...new Set((d.items||[]).map(a=>a.action))].sort();
  const rows=(d.items||[]).slice().reverse().map(a=>`<tr>
    <td>${esc(a.at)}</td><td>${esc(a.user)}</td><td>${esc(a.action)}</td><td>${esc(a.detail||'—')}</td></tr>`).join('');
  main.innerHTML=`
    <div class="panel"><h3>审计日志（共 ${d.total} 条，当前显示 ${d.items.length}）</h3>
      <div class="row">
        <select id="auditAction" onchange="setAuditFilter('action',this.value);render()"><option value="">全部动作</option>
          ${acts.map(a=>`<option value="${ae(a)}" ${a===action?'selected':''}>${esc(a)}</option>`).join('')}</select>
        <input id="auditUser" placeholder="操作人（登录名）" value="${ae(user)}" onchange="setAuditFilter('user',this.value);render()">
        <input id="auditKeyword" placeholder="详情关键字" value="${ae(keyword)}" onchange="setAuditFilter('keyword',this.value);render()">
        <button class="btn" onclick="render()">筛选</button>
        <span class="muted">登录、退出、改密、用户变更、草稿核对、关账、角色变更、报表导出均留痕。</span>
      </div>
      <div class="table-wrap"><table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>详情</th></tr></thead>
        <tbody>${rows||'<tr><td colspan="4">暂无审计记录</td></tr>'}</tbody></table></div>
    </div>`;
}

/* ---------- 人员工资（独立页，需 view_salary 权限） ---------- */
let payrollPeriod = null;
function changePayrollPeriod(v){ payrollPeriod=v; render(); }
async function exportPayroll(){
  if(!payrollPeriod) return;
  const token = sessionStorage.getItem('finance_token');
  const view = window._payrollSalaryStatus==='pending' ? '&view=proposal' : '';
  const res = await fetch(`/api/reports/salary/export?period=${encodeURIComponent(payrollPeriod)}${view}`,
    {headers:{'Authorization':'Bearer '+token}});
  if(!res.ok){ let m='导出失败'; try{ m=(await res.json()).error||m; }catch(e){} alert(m); return; }
  const blob=await res.blob(), url=URL.createObjectURL(blob), a=document.createElement('a');
  a.href=url; a.download=`人员工资_${payrollPeriod}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function payrollTable(title, block){
  const head=block.columns.map(c=>`<th>${esc(colLabel(c))}</th>`).join('');
  const body=block.rows.map(row=>`<tr${rowClassFor(row)}>${row.map((v,i)=>`<td title="${ae(v)}">${reportCell(v,block.columns[i])}</td>`).join('')}</tr>`).join('');
  return `<div class="panel"><h3>${esc(title)}（${block.rows.length} 条）</h3>
    ${block.rows.length?`<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`
      :'<div class="note">该期间暂无数据。</div>'}</div>`;
}
async function renderPayroll(main){
  const d = await api('/api/payroll'+(payrollPeriod?`?period=${encodeURIComponent(payrollPeriod)}`:''));
  if(d.error){ main.innerHTML=`<div class="note">${esc(d.error)}</div>`; return; }
  payrollPeriod = d.period;
  window._payrollSalaryStatus = d.salary_status || '';
  const periodList = d.payroll_periods || d.payslip_periods || [];
  const periods=periodList.map(p=>`<option value="${p}" ${p===d.period?'selected':''}>${p}</option>`).join('');
  const st=d.salary_status;
  const tagCls=st==='confirmed'?'confirmed':(st==='pending'?'warn':'muted');
  const statusTag=`<span class="tag ${tagCls}">${esc(d.salary_label||'')}</span>`;
  const salaryNoteHtml=d.salary_note
    ? `<div class="note ${st==='confirmed'?'ok':(st==='pending'?'':'blue')}"><b>工资口径：</b>${esc(d.salary_note)}</div>` : '';
  const gateHtml = d.gate && d.gate.block_formal_payroll
    ? `<div class="note"><b>算薪门禁：</b>还有 ${d.gate.pending.length} 项参数未确认，仅可影子试算，不能正式发薪。</div>`
    : `<div class="note ok"><b>算薪门禁：</b>参数已确认，可进入正式算薪流程（仍须会计发起 + 独立批准人批准）。</div>`;
  main.innerHTML = `
    <div class="panel"><h3>人员工资 · ${esc(d.period)} ${statusTag}</h3>
      <div class="row">
        <label class="muted" for="payrollPeriod">工资期间</label>
        <select id="payrollPeriod" onchange="changePayrollPeriod(this.value)">${periods}</select>
        <button class="btn primary" onclick="exportPayroll()">导出工资表 CSV</button>
        <span class="muted">${esc(d.note)}</span>
      </div>
      ${salaryNoteHtml}
      ${gateHtml}
      <div class="note"><b>红色行：</b>该员工处于离职当月，仍计入本期考勤与工资核算，但需财务重点复核；超过最后在职月份的人员不再显示。</div>
    </div>
    ${payrollTable((d.salary&&d.salary.label)||'工资明细', d.salary)}
    ${payrollTable('考勤扣款试算（联动绩效）', d.attendance)}
    ${payrollTable('销售提成绩效（户外阶梯）', d.commission)}`;
}

/* ---------- 月度报表（登录后所有角色可用；工资表按权限） ---------- */
function reportCell(v, col){
  if(v==null || v==='') return '';
  if(typeof v === 'number'){
    if(/笔数|合同数/.test(col)) return String(v);
    return fmt(v);
  }
  return esc(String(v));
}
function rowClassFor(row){
  const marked=(row||[]).some(v=>v==='离职' || (v&&v._employee_status==='last_month'));
  return marked?' class="departing-row"':'';
}
function switchReport(name){ reportState.name=name; render(); }
function changeReportPeriod(v){ reportState.period=v; render(); }
async function downloadReport(){
  if(!reportState.name || !reportState.period) return;
  const token = sessionStorage.getItem('finance_token');
  const res = await fetch(`/api/reports/${reportState.name}/export?period=${encodeURIComponent(reportState.period)}&view=${encodeURIComponent(reportState.view||'auto')}`,
    {headers:{'Authorization':'Bearer '+token}});
  if(!res.ok){
    let msg = '导出失败';
    try{ msg = (await res.json()).error || msg; }catch(e){}
    alert(msg); return;
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = `${reportState.name}_${reportState.period}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(url), 1000);
}
function setReportView(v){ reportState.view=v; render(); }
async function proposalAction(action, extra){
  const payload = Object.assign({period:reportState.period, kind:reportState.name}, extra||{});
  const r = await api('/api/report-proposals/'+action, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  if(r.error){ alert(r.error); return; }
  if(action==='confirm') alert('已确认，形成该期间最终结果。');
  else if(action==='reject') alert('已退回，请修正后重新生成系统试算。');
  else if(action==='generate') alert('系统试算已按最新 CRM + 钉钉数据重新生成。');
  else if(action==='override') alert('人工兜底值已保存并应用。');
  reportState.meta = null;
  render();
}
function confirmProposal(){ proposalAction('confirm', {note:'会计核对后确认'}); }
function rejectProposal(){
  const note = prompt('退回原因（将记入审计日志）：','数据需人工核对');
  if(note===null) return;
  proposalAction('reject', {note});
}
function generateProposal(force){ proposalAction('generate', {force:!!force}); }
function saveProposalOverride(){
  const rowId=(document.getElementById('ovRow')||{}).value||'';
  const col=(document.getElementById('ovCol')||{}).value||'';
  const val=(document.getElementById('ovVal')||{}).value||'';
  if(!rowId.trim()||!col||!val.trim()){ alert('请填写行主键、列名与值'); return; }
  proposalAction('override', {row_id:rowId.trim(), fields:{[col]:val.trim()}});
}
function proposalPanel(d, meta){
  if(!d.is_converted_period || d.period < (meta.cutover||'2026-10')) return '';
  const st = d.proposal_status || 'none';
  const badge = st==='confirmed' ? '<span class="tag confirmed">已确认·最终结果</span>'
              : st==='rejected' ? '<span class="tag rejected">会计已退回</span>'
              : st==='generated' ? '<span class="tag warn">待会计确认</span>'
              : '<span class="tag">未生成系统试算</span>';
  const views = [['auto','自动（推荐）'],['proposal','系统试算'],['final','最终结果'],['legacy','线下签字表']]
    .map(([k,label])=>`<button class="btn ghost ${(reportState.view||'auto')===k?'primary':''}" onclick="setReportView('${k}')">${label}</button>`).join(' ');
  const can = !!meta.can_confirm_proposal;
  const actions = can ? `
      <div class="row" style="margin-top:8px">
        <button class="btn primary" onclick="confirmProposal()" ${st==='confirmed'?'disabled':''}>确认形成最终结果</button>
        <button class="btn ghost" onclick="rejectProposal()" ${st==='confirmed'?'disabled':''}>退回修正</button>
        <button class="btn ghost" onclick="generateProposal(true)">按最新数据重新生成</button>
      </div>
      <div class="row" style="margin-top:8px">
        <span class="muted">人工兜底（行主键取表首列；列名从下表表头选）：</span>
        <input id="ovRow" placeholder="行主键（如 CRM项目ID / 业务线|销售 / 姓名）" style="width:260px">
        <select id="ovCol">${(d.columns||[]).map(c=>`<option value="${ae(c)}">${esc(colLabel(c))}</option>`).join('')}</select>
        <input id="ovVal" placeholder="填写值" style="width:140px">
        <button class="btn ghost" onclick="saveProposalOverride()">保存覆盖</button>
      </div>` : '<div class="muted" style="margin-top:8px">仅会计 / 管理员可确认、退回或填写人工兜底值。</div>';
  return `<div class="panel"><h3>口径与确认 · ${esc(d.period)} ${badge}</h3>
      <div class="note blue">2026-10-01 起本项目经营 / 提成试算 / 工资表由 CRM + 钉钉自动生成；系统生成后须经会计确认才形成最终结果。当前显示：<b>${esc(d.proposal_label || (d.view==='legacy'?'线下签字表':'系统试算'))}</b></div>
      <div class="row">${views}</div>
      ${actions}
    </div>`;
}
async function renderReports(main){
  if(!reportState.meta) reportState.meta = await api('/api/reports');
  const meta = reportState.meta;
  const available = (meta.reports||[]).filter(r=>r.allowed);
  if(!available.length){
    main.innerHTML = '<div class="panel"><h3>月度报表</h3><p class="muted">当前角色无可用报表。</p></div>';
    return;
  }
  if(!reportState.name || !available.some(r=>r.name===reportState.name)) reportState.name = available[0].name;
  if(!reportState.period) reportState.period = meta.default_period;
  const [d, trendData, recData] = await Promise.all([
    api(`/api/reports/${reportState.name}?period=${encodeURIComponent(reportState.period)}&view=${encodeURIComponent(reportState.view||'auto')}&limit=100`),
    api('/api/dashboard/trend'), api('/api/dashboard/receivables')]);
  const trendRows = trendData.items||[];
  const yInc = trendRows.reduce((x,r)=>x+r.income,0), yExp = trendRows.reduce((x,r)=>x+r.expense,0);
  const yIncAll = trendRows.reduce((x,r)=>x+(r.income_all!==undefined?r.income_all:r.income),0);
  const yExpAll = trendRows.reduce((x,r)=>x+(r.expense_all!==undefined?r.expense_all:r.expense),0);
  // 2026-12-08：应收/应付不再按执行月份拆分，直接取原合同表两列余额
  const rRaw = recData.raw || {ar:0, ap:0, ar_count:0, ap_count:0};
  const pills = available.map(r=>`<button class="report-pill ${r.name===reportState.name?'active':''}" onclick="switchReport('${r.name}')">${esc(r.title)}</button>`).join('');
  const propSet = new Set(meta.proposal_periods||[]);
  const periods = (meta.periods||[]).map(p=>`<option value="${p}" ${p===reportState.period?'selected':''}>${p}${propSet.has(p)?'（系统试算）':''}</option>`).join('');
  const head = d.columns.map(c=>`<th>${esc(colLabel(c))}</th>`).join('');
  const body = d.rows.map(row=>`<tr${rowClassFor(row)}>${row.map((v,i)=>`<td title="${ae(v)}">${reportCell(v, d.columns[i])}</td>`).join('')}</tr>`).join('');
  const warnings = (d.warnings||[]).map(w=>`<li>${esc(w)}</li>`).join('');
  main.innerHTML = `
    <div class="kpis">
      <div class="kpi"><b>¥${chartFmt(yInc)}</b><span>年内收入合计（经营口径）</span></div>
      <div class="kpi"><b>¥${chartFmt(yExp)}</b><span>年内支出合计（经营口径）</span></div>
      <div class="kpi"><b>¥${chartFmt(rRaw.ar||0)}</b><span>应收余额（原合同表未回款）</span></div>
      <div class="kpi"><b>¥${chartFmt(rRaw.ap||0)}</b><span>应付余额（原合同表未付款）</span></div>
    </div>
    <div class="note">核对：收支已剔除内部往来款（全口径收入 ¥${chartFmt(yIncAll)}、支出 ¥${chartFmt(yExpAll)}）。应收/应付直接汇总原合同表「未回款」「未付款」两列时点余额：应收 ¥${chartFmt(rRaw.ar||0)}（${rRaw.ar_count||0} 笔）、应付 ¥${chartFmt(rRaw.ap||0)}（${rRaw.ap_count||0} 笔）。<b>与执行月份无关</b>，不按当月/累计拆分，也不做年份、坏账、AI sheet 等过滤，与原始表对平；下方「经营情况」报表每月显示同一组余额。</div>
    <div class="panel"><h3>月度报表导出</h3>
      <div class="row">${pills}</div>
      <div class="row">
        <label class="muted" for="reportPeriod">会计期间</label>
        <select id="reportPeriod" onchange="changeReportPeriod(this.value)">${periods}</select>
        <button class="btn primary" onclick="downloadReport()">导出 CSV（全量 ${d.total.toLocaleString()} 行）</button>
        <span class="muted">导出文件带 UTF-8 BOM，Excel 直接打开不乱码；导出行为写入审计日志。</span>
      </div>
    </div>
    ${proposalPanel(d, meta)}
    <div class="panel"><h3>${esc(d.title)} · ${esc(d.period)}（预览 ${d.display_count} / ${d.total.toLocaleString()} 行）</h3>
      <div class="note blue"><b>数据来源：</b>${esc(d.source)}　<b>口径：</b>${esc(d.note)}</div>
      ${warnings?`<div class="note"><b>口径提示：</b><ul>${warnings}</ul></div>`:''}
      <div class="note"><b>红色行：</b>离职当月人员仍纳入本期核算并标红；超过最后在职月份的人员不显示。</div>
      ${d.total ? `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`
                : `<div class="note">该期间暂无数据，请切换会计期间或先完成数据导入。</div>`}
      <p class="hint">报表基于已导入的真实工作表生成；财务 / 经营 / 项目 / 提成按期间过滤，工资表为影子试算口径，不作为正式发薪依据。</p>
    </div>`;
}

/* ---------- 用户与权限管理（仅管理员） ---------- */
async function renderUsers(main){
  const [d, r] = await Promise.all([api('/api/users'), api('/api/roles')]);
  const roleOpts = (k)=>Object.entries(r.roles).map(([code,v])=>`<option value="${ae(code)}" ${code===k?'selected':''}>${esc(v.name)}</option>`).join('');
  const rows = d.users.map(u=>`
    <tr>
      <td><input id="login-${ae(u.username)}" value="${ae(u.username)}" ${u.username===me.username?'readonly title="不能修改自己当前登录的账号，请用其他管理员账号操作"':''} style="width:140px"></td>
      <td><select id="role-${ae(u.username)}">${roleOpts(u.role)}</select></td>
      <td>${u.active?'启用':'<span class="tag rejected">停用</span>'}</td>
      <td>${esc(u.created_at||'')}</td>
      <td>${esc(u.password_changed_at||'')}</td>
      <td>
        <button class="btn ghost" onclick="saveUser('${ae(u.username)}')">保存</button>
        <button class="btn ghost" onclick="toggleUser('${ae(u.username)}')">${u.active?'停用':'启用'}</button>
        <button class="btn ghost" onclick="resetUser('${ae(u.username)}')">重置密码</button>
      </td>
    </tr>`).join('');
  main.innerHTML = `
    <div class="panel"><h3>用户管理（${d.total} 个账号）</h3>
      <div class="note blue">直接点击登录名文本框即可修改（支持汉字，2-32 位），改完点该行「保存」生效。角色决定可见页面与操作权限：出纳 / 会计 / 媒介可核对草稿，CEO / 副总裁只读，管理员可管理账号。修改角色后需该用户重新登录生效。</div>
      <div class="table-wrap"><table><thead><tr><th>登录名</th><th>角色</th><th>状态</th><th>创建时间</th><th>密码更新</th><th>操作</th></tr></thead><tbody>${rows}</tbody></table></div>
    </div>
    <div class="panel"><h3>新增账号</h3>
      <div class="row">
        <input id="newUsername" placeholder="登录名（支持汉字，2-32 位）">
        <select id="newRole">${roleOpts('cashier')}</select>
        <input id="newPassword" type="password" placeholder="初始密码（留空为 Aidiya@2026）">
        <button class="btn primary" onclick="createUser()">新增</button>
      </div>
    </div>`;
}
async function userAction(payload){
  const r = await api('/api/users', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  alert(r.detail || r.error || (r.ok?'已保存':'操作失败'));
  render();
}
async function saveUser(username){
  const next = document.getElementById('login-'+username).value.trim();
  const role = document.getElementById('role-'+username).value;
  if(!next){ alert('登录名不能为空'); return; }
  if(next !== username){
    if(!confirm('确定将登录名「'+username+'」改为「'+next+'」？')) return;
    const r = await api('/api/users', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'rename', username, new_username:next})});
    if(!r.ok){ alert(r.error||'改名失败'); return; }
  }
  userAction({action:'update', username: next, role});
}
function toggleUser(username){ userAction({action:'toggle', username}); }
function resetUser(username){
  if(confirm('确定重置 '+username+' 的密码为初始密码？')) userAction({action:'reset', username});
}
function createUser(){
  const username = document.getElementById('newUsername').value.trim();
  if(!username){ alert('请填写登录名'); return; }
  userAction({action:'create', username, role:document.getElementById('newRole').value,
              password:document.getElementById('newPassword').value || undefined});
}

/* ---------- 角色权限设置（管理员提交 → 独立批准人批准） ---------- */
const ALL_TABS = ['overview','forecast','reports','payroll','period','audit','dingtalk','employeeLedger','contractExpiry','approval','contract','ledger','invoice','expense','users','roleperm','entry','myapprovals'];
const ALL_PERMS = ['confirm_draft','manage_users','reset_password','close_period','view_salary',
                   'approve_close','approve_reopen','approve_rule_change','approve_payroll',
                   'create_entry','review_entry','sync_data'];
const PERM_LABEL = {
  confirm_draft:'核对草稿（确认/退回）',manage_users:'管理用户（新增/改名/启停）',
  reset_password:'重置他人密码',close_period:'发起关账/反关账',
  view_salary:'查看人员工资',approve_close:'批准关账',
  approve_reopen:'批准反关账',approve_rule_change:'批准角色权限变更',
  approve_payroll:'批准正式算薪',
  create_entry:'录入数据（填表/上传）',review_entry:'核对录入单据',
  sync_data:'抓取数据（钉钉/CRM 到暂存区）'
};
const REQ_STATUS_CN = {pending_approval:'待批准',approved:'已批准',rejected:'已驳回'};
function changesCN(changes){
  const parts=[];
  if(changes.tabs){
    const names=changes.tabs.map(t=>tabName(t)).join('、');
    parts.push('可见页面：'+names);
  }
  if(changes.permissions){
    const items=Object.entries(changes.permissions).map(([k,v])=>(PERM_LABEL[k]||k)+'='+(v?'开':'关'));
    parts.push('操作权限：'+items.join('，'));
  }
  return parts.join('；');
}
async function renderRolePerm(main){
  const cfg = await api('/api/roles/config');
  const canManage = !!(me.permissions && me.permissions.manage_users);
  const roleCards = Object.entries(cfg.roles).map(([code,r])=>{
    const tabBoxes = ALL_TABS.map(t=>`<label class="chk"><input type="checkbox" id="tab-${code}-${t}" ${(r.tabs||[]).includes(t)?'checked':''} ${canManage?'':'disabled'}> ${esc(t==='overview'?'工作台总览 / 经营驾驶舱':tabName(t))}</label>`).join('');
    const permBoxes = ALL_PERMS.map(k=>`<label class="chk"><input type="checkbox" id="perm-${code}-${k}" ${(r.permissions||{})[k]?'checked':''} ${canManage?'':'disabled'}> ${esc(PERM_LABEL[k]||k)}</label>`).join('');
    return `<div class="panel">
      <h3>${esc(r.name)}</h3>
      <p class="muted">${esc(r.description||'')}</p>
      <b>可见页面</b><div class="chk-grid">${tabBoxes}</div>
      <b style="display:block;margin-top:12px">操作权限</b><div class="chk-grid">${permBoxes}</div>
      ${canManage?`<div class="row" style="margin-top:12px"><button class="btn primary" onclick="submitRoleChange('${ae(code)}')">保存并立即生效</button></div>`:''}
    </div>`;
  }).join('');
  main.innerHTML = `
    <div class="note blue"><b>角色权限设置：</b>当前配置版本 <code>${esc(cfg.version)}</code>。系统管理员勾选后点「保存并立即生效」即可，无需独立批准人；每次操作写入审计日志。已登录用户权限按最新配置实时生效。</div>
    ${roleCards}`;
}
async function submitRoleChange(role){
  const tabs = ALL_TABS.filter(t=>document.getElementById(`tab-${role}-${t}`).checked);
  const permissions = {};
  ALL_PERMS.forEach(k=>{ permissions[k] = document.getElementById(`perm-${role}-${k}`).checked; });
  const r = await api('/api/roles/config/update', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({role, changes:{tabs, permissions}})});
  alert(r.ok ? ('权限已生效，版本 '+r.version) : (r.error||'保存失败'));
  render();
}

/* ---------- 数据录入 + 待我审批 ---------- */
const ROLE_KINDS = {
  cashier:['银行流水','现金收支','账户期初余额'],
  accountant:['合同大表','工资表','成本与分摊'],
  media:['项目执行台账','线上框架执行','推广费用'],
  admin:['银行流水','现金收支','账户期初余额','合同大表','工资表','成本与分摊','项目执行台账','线上框架执行','推广费用'],
  approver:[], ceo:[], vp:[]
};
const ENTRY_STATUS_CN = {draft:'草稿',submitted:'待核对',confirmed:'待批准',rejected:'已退回',approved:'已入账'};
const STATUS_COLOR = {draft:'#5F5E5A',submitted:'#BA7517',confirmed:'#185FA5',rejected:'#A32D2D',approved:'#0F6E56'};
const ENTRY_ICON = {'银行流水':'▤','现金收支':'◇','付款登记':'▣','账户期初余额':'◉','合同大表':'▥','工资表':'☰','成本与分摊':'▦',
  '项目执行台账':'▧','线上框架执行':'▨','推广费用':'▩'};
let entryMeta = null;
let dtMonthCache = null;

async function loadDingtalkMonths(){
  if(!dtMonthCache) dtMonthCache = await api('/api/dingtalk/months');
  return dtMonthCache.months||[];
}
function renderDtMonthTable(period, rows){
  const fields=['name','dept','attendance_days','person_required_days','actual_days','late_times','late_minutes',
    'severe_late_times','early_leave_times','missing_morning','missing_evening','absent_days',
    'personal_leave','sick_leave','annual_leave','bereavement_leave','overtime_workday','overtime_weekend','overtime_holiday'];
  const head=fields.map(f=>`<th>${esc(dtFieldCN(f))}</th>`).join('')+'<th>在职状态</th><th>特殊口径</th>';
  const body=rows.map(r=>{
    const cls=[r._employee_status==='last_month'?'departing-row':'',r._override_tag?'override-row':''].filter(Boolean).join(' ');
    return `<tr${cls?` class="${cls}"`:''}>${fields.map(f=>{
      const v=r[f]!==undefined&&r[f]!==null?String(r[f]):'—';
      return `<td>${esc(v)}${f==='name'&&r._employee_status==='last_month'?'（离职当月）':''}</td>`;
    }).join('')}<td>${r._employee_mark||'在职'}</td><td>${esc(r._override_tag||(r._pending_confirm?'待会计确认':'—'))}</td></tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="dt-month-table"><thead><tr>${head}</tr></thead>
    <tbody>${body||'<tr><td colspan="'+(fields.length+2)+'">暂无</td></tr>'}</tbody></table></div>`;
}
async function showDingtalkMonth(period){
  const box=document.getElementById('dt-month-detail');
  if(!box) return;
  box.innerHTML='<div class="note blue">正在读取…</div>';
  const r=await api('/api/dingtalk/month?period='+encodeURIComponent(period));
  if(r.error){ box.innerHTML='<div class="note">'+esc(r.error)+'</div>'; return; }
  window._dtMonth={period, rows:r.rows||[]};
  const ov=(r.overrides||[]).map(o=>`${esc(o.name)}：${esc(o.display_tag||'特殊口径')}（${esc(o.reason||'')}，确认人 ${esc(o.confirmed_by||'')}）`).join('；');
  box.innerHTML=`<div class="note ok">${esc(period)} 在职 ${r.total} 人，其中离职当月 ${r.last_month_count||0} 人已标红；超过最后在职月份的人员不显示。未经确认的月份不作为算薪依据。</div>
    ${ov?`<div class="note warn">已生效的特殊口径：${ov}。原始钉钉抓取值完整保留在 staging 文件，未被修改。</div>`:''}
    ${(r.pending_confirm||[]).length?`<div class="note info">待会计单独确认：${(r.pending_confirm||[]).map(p=>esc(p.name)+'（入职 '+esc(p.join_date)+'）').join('、')}。确认前不纳入正式算薪。</div>`:''}
    <button class="btn sm" onclick="exportDingtalkMonthCSV()">导出本月 CSV</button>
    ${renderDtMonthTable(period,r.rows||[])}`;
}
function exportDingtalkMonthCSV(){
  const d=window._dtMonth; if(!d) return;
  const fields=['name','dept','emp_no','attendance_days','person_required_days','actual_days','late_times','late_minutes',
    'severe_late_times','early_leave_times','missing_morning','missing_evening','absent_days',
    'personal_leave','sick_leave','annual_leave','bereavement_leave','overtime_workday','overtime_weekend','overtime_holiday'];
  const lines=[fields.map(f=>dtFieldCN(f)).concat('在职状态','特殊口径').join(',')];
  d.rows.forEach(r=>lines.push(fields.map(f=>`"${String(r[f]||'').replace(/"/g,'""')}"`)
    .concat('"'+(r._employee_mark||'在职')+'"','"'+(r._override_tag||'')+'"').join(',')));
  const blob=new Blob(['\ufeff'+lines.join('\n')],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob);
  a.download=`钉钉考勤_${d.period}.csv`; a.click(); URL.revokeObjectURL(a.href);
}

function myKinds(){
  const list = ROLE_KINDS[me.role] || [];
  return list;
}
function statusBadge(s){
  return `<span class="badge" style="background:${STATUS_COLOR[s]||'#888'}22;color:${STATUS_COLOR[s]||'#888'}">${ENTRY_STATUS_CN[s]||s}</span>`;
}
function approvalLabel(level){
  return level==='auto'?'出纳录入后直接入账':level==='dual'?'需会计核对+批准':'会计核对后入账';
}
/* 出纳固定选项：账户与三级科目联动 */
function cashierOpts(){ return window._cashierOptions || {accounts:[],subjects:{}}; }
function todayStr(){
  const d=new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
}
function canonicalCompany(v){
  const t=String(v||'').trim();
  if(!t) return '';
  const aliases=cashierOpts().company_aliases||{};
  return aliases[t]||t;
}
function accountCompany(name){
  const a=(cashierOpts().accounts||[]).find(x=>x.name===name);
  return a?canonicalCompany(a.company):'';
}
function companyOptions(selected){
  const list=(cashierOpts().companies||[]).slice();
  const canon=canonicalCompany(selected);
  if(canon && !list.includes(canon)) list.unshift(canon);
  return selOptions(list, canon, '请选择公司');
}
/* 账户-公司映射自检：跨主体映射在余额看板与录入表单提示，不阻断保存 */
let _acctCheckCache=null;
async function loadAccountCheck(){
  if(_acctCheckCache) return _acctCheckCache;
  try{ _acctCheckCache=await api('/api/cashier/account-check'); }
  catch(e){ _acctCheckCache={rows:[],summary:{}}; }
  return _acctCheckCache;
}
function acctCheckOf(account){
  const rows=(_acctCheckCache&&_acctCheckCache.rows)||[];
  return rows.find(x=>x.account===account)||null;
}
function acctCheckText(chk){
  if(!chk) return '';
  const dist=(chk.distribution||[]).map(d=>`${d.company} ${d.count} 笔`).join('、')||'无流水';
  if(chk.level==='warn')
    return `⚠ 账户名指向「${chk.expected||'—'}」，但配置公司是「${chk.company}」，属跨主体映射，请核对后再录入`;
  if(chk.level==='hint')
    return `该账户历史流水没有「${chk.company}」的业务（现有：${dist}），如为代收代付可忽略`;
  if(chk.level==='confirmed')
    return chk.note||`按已确认口径归属「${chk.company}」，历史流水：${dist}`;
  return '';
}
function acctFlagBadge(chk){
  if(!chk) return '';
  if(chk.level==='warn') return ` <span class="acct-flag warn" title="${ae(acctCheckText(chk))}">⚠ 待核对</span>`;
  if(chk.level==='hint') return ` <span class="acct-flag hint" title="${ae(acctCheckText(chk))}">流水不符</span>`;
  if(chk.level==='confirmed') return ` <span class="acct-flag ok" title="${ae(acctCheckText(chk))}">已确认</span>`;
  return '';
}
function refreshAcctHint(){
  const hint=document.getElementById('acct-company-hint');
  if(!hint) return;
  const acct=(document.getElementById('fld-bank_account')||{}).value||'';
  const chk=acctCheckOf(acct);
  const text=chk?acctCheckText(chk):'';
  hint.textContent=text;
  hint.className='hint'+(chk&&chk.level==='warn'?' warn-hint':'');
  hint.style.display=text?'':'none';
}
function selOptions(items, selected, placeholder){
  return `<option value="">${placeholder||'请选择'}</option>` + (items||[]).map(x=>{
    const v=typeof x==='string'?x:(x.name||x.value||'');
    const label=typeof x==='string'?x:(x.label||v);
    return `<option value="${ae(v)}" ${v===selected?'selected':''}>${esc(label)}</option>`;
  }).join('');
}
function subject1Options(selected){
  return selOptions(Object.keys(cashierOpts().subjects||{}), selected, '请选择');
}
function subject2Options(l1, selected){
  const tree=cashierOpts().subjects||{};
  return selOptions(Object.keys(tree[l1]||{}), selected, '请选择');
}
function subject3Options(l1, l2, selected){
  const tree=cashierOpts().subjects||{};
  return selOptions(((tree[l1]||{})[l2]||[]), selected, '请选择');
}
function onCashierAccountChange(){
  const el=document.getElementById('fld-bank_account');
  const company=document.getElementById('fld-company');
  if(company){
    company.innerHTML=companyOptions(accountCompany(el?el.value:''));
  }
  refreshAcctHint();
}
function onCashierSubject1Change(){
  const l1=(document.getElementById('fld-subject_level1')||{}).value||'';
  const l2=document.getElementById('fld-subject_level2');
  const l3=document.getElementById('fld-subject_detail');
  if(l2) l2.innerHTML=subject2Options(l1,'');
  if(l3) l3.innerHTML=subject3Options(l1,'','');
  updateCashierSubject();
}
function onCashierSubject2Change(){
  const l1=(document.getElementById('fld-subject_level1')||{}).value||'';
  const l2=(document.getElementById('fld-subject_level2')||{}).value||'';
  const l3=document.getElementById('fld-subject_detail');
  if(l3) l3.innerHTML=subject3Options(l1,l2,'');
  updateCashierSubject();
}
function updateCashierSubject(){
  const el=document.getElementById('fld-subject');
  if(!el) return;
  const parts=['subject_level1','subject_level2','subject_detail'].map(k=>(document.getElementById('fld-'+k)||{}).value||'');
  el.value=parts.filter(Boolean).join('/');
}

/* ---------- 表格化批量录入（Excel 式 · GridTable） ---------- */
function currentGridKind(){
  const sel=document.getElementById('grid-kind');
  return sel?sel.value:(window._gridKind||'');
}
function currentGridCols(){
  const kind=currentGridKind();
  return ((entryMeta[kind]||{}).columns)||[];
}
function normalizeGridValue(c,v){
  let s=String(v==null?'':v).trim();
  if(c.type==='日期' && s){
    if(/^\d{4}\/\d{1,2}\/\d{1,2}$/.test(s)) s=s.replace(/\//g,'-');
    else if(/^\d{4}\.\d{1,2}\.\d{1,2}$/.test(s)) s=s.replace(/\./g,'-');
    if(/^\d{4}-\d{1,2}-\d{1,2}$/.test(s)){
      const p=s.split('-'); s=`${p[0]}-${p[1].padStart(2,'0')}-${p[2].padStart(2,'0')}`;
    } else if(/^\d{5}$/.test(s)){
      const days=Number(s);
      if(days>30000 && days<60000){
        const d=new Date(Date.UTC(1899,11,30)+days*86400000);
        s=`${d.getUTCFullYear()}-${String(d.getUTCMonth()+1).padStart(2,'0')}-${String(d.getUTCDate()).padStart(2,'0')}`;
      }
    }
  }
  return s;
}
/* 科目二级+明细合并显示：值用「二级|明细」，读/写映射到两个底层字段 */
const SUBJ_SEP='|';
function comboValue(row){ return row.subject_level2?[row.subject_level2,row.subject_detail].filter(Boolean).join(SUBJ_SEP):''; }
function comboOptions(subjects, l1){
  const tree=subjects[l1]||{}; const out=[];
  Object.keys(tree).forEach(l2=>{
    const details=tree[l2]||[];
    if(!details.length) out.push({value:l2,label:l2});
    else details.forEach(d=>out.push({value:l2+SUBJ_SEP+d,label:l2+' / '+d}));
  });
  return out;
}
/* ---------- 录入值记忆（收付款单位 / 摘要 模糊联想，2026-12-14 出纳需求） ----------
   出纳在表格化批量录入里输入「传媒」，就带出所有历史输入过、包含「传媒」的单位，
   像 Excel 下拉那样。数据来自历史日记账 + 系统已录入单据，由
   /api/cashier/value-memory 提供；这里只缓存，不改任何数据。 */
let _valueMemory=null, _valueMemoryAt=0;
async function loadValueMemory(force){
  if(!force && _valueMemory && (Date.now()-_valueMemoryAt) < 60000) return _valueMemory;
  try{
    const r=await api('/api/cashier/value-memory');
    if(r && r.fields) { _valueMemory=r.fields; _valueMemoryAt=Date.now(); }
  }catch(e){ _valueMemory=_valueMemory||{counterparty:[],summary:[]}; }
  return _valueMemory||{counterparty:[],summary:[]};
}
function memoryOptions(key){
  return ((_valueMemory||{})[key]||[]).map(x=>({value:x.value,label:x.value,count:x.count}));
}
function gridColumnsForKind(kind){
  const opts=cashierOpts(), subjects=opts.subjects||{};
  const cols=currentGridCols();
  const cashierKind = kind==='银行流水' || kind==='现金收支';
  const lv2=cols.findIndex(c=>c.key==='subject_level2');
  const lv3=cols.findIndex(c=>c.key==='subject_detail');
  const out=[];
  cols.forEach((c,i)=>{
    if(i===lv3) return;  // 明细列并入二级列显示，不再单独占一列
    // 公司列仅出纳流水隐藏（由账户自动带出）；合同大表的「签约公司」要显示
    if(c.key==='company' && cashierKind) return;
    const o={key:c.key, cn:String(c.cn||'').replace(/\s*\*$/,'').trim(), type:c.type, desc:c.desc||'', ph:c.ph||''};
    if(c.group) o.group=c.group;
    if(c.key==='bank_account'){
      o.options=(opts.accounts||[]).map(a=>({value:a.name,label:a.name,title:`${a.company}（${a.name}）`}));
      o.suggest=true; o.strict=true;
    }
    else if(c.key==='company'){
      o.options=(opts.companies||[]).slice(); o.suggest=true; o.strict=true;
    }
    else if(c.key==='subject_level1'){ o.options=Object.keys(subjects); o.suggest=true; o.strict=true; }
    else if(i===lv2){
      o.key='subject_combo'; o.cn='二级/明细科目'; o.type='';
      o.options=(r,row)=>comboOptions(subjects,row.subject_level1);
      o.suggest=true; o.strict=true;
    }
    else if(c.key==='dept_category'){ o.options=['总部','线上','户外','AI','往来']; o.suggest=true; o.strict=true; }
    else if(c.key==='biz_line' && !c.options){ o.options=['AI','户外','线上','总部']; o.suggest=true; o.strict=true; }
    else if(c.key==='direction'){ o.options=['收','支']; o.suggest=true; o.strict=true; }
    // 收付款单位 / 摘要：自由文本记忆联想。只提示不替换，输什么存什么（2026-12-14）
    else if((c.key==='counterparty'||c.key==='summary') && cashierKind){
      o.suggest=true; o.suggestMode='memory'; o.strict=false; o.suggestLimit=80;
      o.options=()=>memoryOptions(c.key);
    }
    else if(Array.isArray(c.options) && c.options.length){ o.options=c.options.slice(); o.suggest=true; o.strict=true; }
    out.push(o);
  });
  return out;
}
function applyComboValue(row, val){
  const v=String(val||''); const p=v.split(SUBJ_SEP);
  row.subject_level2=p[0]||''; row.subject_detail=p[1]||''; row.subject_combo=v;
}
function blankGridRow(){
  const row={}; currentGridCols().forEach(c=>row[c.key]='');
  if(currentGridCols().some(c=>c.key==='subject_level2')) row.subject_combo='';
  return row;
}
const GRID_BLANK_ROWS=4;  // 默认空白行数：一次性呈现多行，视觉更像 Excel
function blankGridRows(n){ return Array.from({length:n||GRID_BLANK_ROWS},()=>blankGridRow()); }
/* 录入类型与「我的录入记录」类型联动：选了合同大表，下面立刻列出已存记录（2026-12-11） */
function onGridKindChange(){
  renderBulkGrid();
  const sel=document.getElementById('grid-kind');
  const rk=document.getElementById('record-kind');
  if(!sel||!rk) return;
  const hit=[...rk.options].find(o=>o.textContent.trim()===sel.value);
  if(!hit) return;
  rk.value=hit.value;
  onRecordKindChange();
}
function renderBulkGrid(){
  const box=document.getElementById('bulkGridBox');
  if(!box) return;
  const kind=currentGridKind();
  if(!kind){ box.innerHTML='<div class="muted">当前角色无录入类型</div>'; return; }
  const saveBtn=document.getElementById('grid-save-btn');
  if(saveBtn) saveBtn.textContent=(entryMeta[kind]?.approval_level==='auto')?'保存并直接入账':'保存为草稿';
  if(window._gridKind===kind && window._grid){
    window._grid.columns=gridColumnsForKind(kind);
    window._grid.render();
    return;
  }
  window._gridKind=kind;
  window._gridData=blankGridRows();
  window._gridErrors={};
  window._grid=new GridTable({
    mount:box, columns:gridColumnsForKind(kind), rows:window._gridData, editable:true,
    msgEl:'grid-msg', errors:window._gridErrors,
    onCellChange:(r,c,key,val)=>{
      const cols=gridColumnsForKind(kind);
      if(key==='bank_account' && val){
        // 公司列已隐藏，但仍在底层自动带出默认公司供保存使用
        const defaultCompany=accountCompany(val);
        if(defaultCompany && !window._gridData[r].company){
          window._gridData[r].company=defaultCompany;
        }
      }
      // 二级/明细合并列：一个选择同时写入两个底层字段
      if(key==='subject_combo'){
        applyComboValue(window._gridData[r], val);
        return;
      }
      // 一级科目变化时清空下级已选值（含合并显示列）
      if(key==='subject_level1'){
        window._gridData[r].subject_level2='';
        window._gridData[r].subject_detail='';
        window._gridData[r].subject_combo='';
        window._grid&&window._grid.render();
      }
    },
    onChange:(rows)=>{ window._gridData=rows; },
    onSave:()=>{ saveBulkGrid(); }   // Ctrl+S 保存并直接入账（2026-12-11）
  });
}
async function saveBulkGrid(){
  // 防重复：Ctrl+S 连按或保存进行中再点按钮，直接忽略
  if(window._gridSaving) return;
  window._gridSaving=true;
  try{ return await saveBulkGridInner(); }
  finally{ window._gridSaving=false; }
}
async function saveBulkGridInner(){
  // 先把正在输入的账户联想框解析为标准账户名，避免只保存了关键字
  if(window._grid&&window._grid.mount){
    window._grid.mount.querySelectorAll('input.gt-ac[data-cell="1"]').forEach(el=>window._grid.resolveSuggest(el));
  }
  const kind=currentGridKind();
  const cols=currentGridCols();
  const sourceRows=(window._grid&&window._grid.rows)||[];
  const rowIndices=[], rows=[];
  sourceRows.forEach((src,i)=>{
    if(Object.values(src).every(v=>!String(v||'').trim())) return;
    const values={};
    cols.forEach(c=>{
      let v=normalizeGridValue(c,src[c.key]||'');
      if(c.type==='日期' && !v) v=todayStr();
      if(v!=='') values[c.key]=v;
    });
    rows.push(values); rowIndices.push(i);
  });
  if(!rows.length){ window._grid&&window._grid.tip('没有可保存的数据行'); return; }
  window._grid&&window._grid.tip('正在保存…');
  let r;
  try{
    r=await api('/api/entries/batch',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({kind,rows})});
  }catch(err){
    const msg='保存失败：服务器无响应或返回了非 JSON 内容（'+(err&&err.message?err.message:err)+'）';
    window._grid&&window._grid.tip(msg);
    alert(msg);
    return;
  }
  if(!r || r.ok!==true){
    const msg='保存失败：'+((r&&r.error)||'未知错误');
    window._grid&&window._grid.tip(msg);
    alert(msg);
    return;
  }
  const res=r.result||{};
  const created=new Set((res.created_rows||[]).map(i=>rowIndices[i]));
  const errors={};
  const errorLines=[];
  (res.errors||[]).forEach(e=>{
    const original=rowIndices[e.row-1];
    const msgs=(e.errors||[]).slice();
    if(original!=null) errors[original]=(errors[original]||[]).concat(msgs);
    errorLines.push(`第 ${e.row} 行：${msgs.join('；')}`);
  });
  const remain=sourceRows.filter((_,i)=>!created.has(i));
  // 保存后补足到 4 行空白，保持与初始视觉一致，方便连续录入
  window._gridData=remain.concat(blankGridRows(Math.max(0,GRID_BLANK_ROWS-remain.length)));
  window._gridErrors=errors;
  window._grid.rows=window._gridData;
  window._grid.errors=errors;
  window._grid.render();
  if(entryMeta[kind]?.approval_level==='auto'){ loadCashierBalances(); loadCashierReports(); }
  // 刚录的收付款单位/摘要立刻进记忆库，下一行再输就能联想出来
  loadValueMemory(true);
  // 保存后即时刷新「我的录入记录」，无需手动刷新系统
  try{
    const fresh=await api('/api/entries');
    window._entryList=fresh.entries||[];
    const curDay=recordRangeValue();
    const curKind=(document.getElementById('record-kind')||{}).value||'';
    const list=window._entryList.filter(e=>!curKind||e.kind===curKind);
    renderRecordTable(list,curDay||latestEntryDay(window._entryList));
  }catch(e){ /* 刷新失败不影响保存结果提示 */ }
  const mode=entryMeta[kind]?.approval_level==='auto'?'已直接入账':'已存为草稿';
  const tip=res.failed
    ? `成功 ${res.created||0} 条，失败 ${res.failed} 条；${mode}；失败行已标红保留，可修改后重存。`
    : `成功 ${res.created||0} 条；${mode}。`;
  window._grid.tip(tip);
  if(res.failed){
    alert(`以下 ${res.failed} 行未保存（已标红保留）：\n${errorLines.join('\n')||'请检查必填项与科目层级'}`);
  }
}

/* ---------- 我的录入记录（类 Excel 表格，默认最近有记录的一天） ---------- */
function entryRowDate(e){
  const v=e.values||{};
  // 合同大表这类单据没有「日期」字段，按合同收到/完成/执行月份归集
  const biz=v.date||v.opening_date||v.pay_date||v.month||v.received_month||v.completed_month||v.exec_month||'';
  const raw=String(biz).slice(0,10);
  // 只到年月的补成当月 01 日，才能按天归集进「我的录入记录」
  const normalized=/^\d{4}-\d{2}$/.test(raw)?`${raw}-01`:raw;
  return normalized || String(e.created_at||'').slice(0,10);
}
function latestEntryDay(list){
  const days=(list||[]).map(entryRowDate).filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
  return days.length?days[days.length-1]:todayStr();
}
function recordColumns(kind){
  const selected = kind || (document.getElementById('record-kind')||{}).value || '';
  const metaKind = selected && entryMeta[selected] ? selected : (entryMeta['银行流水'] ? '银行流水' : '');
  const cols = metaKind ? (entryMeta[metaKind].columns||[]) : [];
  const lv2=cols.findIndex(c=>c.key==='subject_level2');
  const lv3=cols.findIndex(c=>c.key==='subject_detail');
  const cashierKind = metaKind==='银行流水' || metaKind==='现金收支';
  const base=[];
  cols.forEach((c,i)=>{
    if(i===lv3) return;                        // 明细并入二级列
    if(c.key==='company' && cashierKind) return;  // 出纳流水的公司列由账户带出，隐藏
    if(i===lv2){ base.push({key:'_subject_combo',cn:'二级/明细科目',type:'文本'}); return; }
    const o={key:c.key, cn:String(c.cn||'').replace(/\s*\*$/,'').trim(), type:c.type};
    if(c.group) o.group=c.group;
    base.push(o);
  });
  // 合同大表模板没有「备注」列，但导入时把 CRM合同号写进了 values.note；
  // 补一列备注，保证能追溯来源（流水类型本来就有备注，不重复加）
  if(!base.some(c=>c.key==='note')) base.push({key:'note',cn:'备注'});
  return base.concat([
    // 2026-12-11 用户要求：「类型」「状态」两列隐藏，类型已由上方筛选器决定，
    // 状态可从录入人右侧的创建时间旁的操作列推断，不再占列宽
    {key:'_by',cn:'录入人'},{key:'_created',cn:'创建时间'},
    {key:'_ops',cn:'操作'}
  ]);
}
function filterEntriesByDay(list, day){
  return (list||[]).filter(e=>{
    if(!day||day==='all') return true;
    const d=entryRowDate(e);
    if(d.length===4) return d.slice(0,4)===day;            // 年
    if(d.length===7) return d.slice(0,7)===day;            // 月
    if(day.includes('~')){                                  // 任意期间 YYYY-MM-DD~YYYY-MM-DD
      const [s,t]=day.split('~');
      return (!s||d>=s)&&(!t||d<=t);
    }
    return d===day;                                         // 日
  });
}
/* 按某种录入类型的列定义，把一条单据映射成表格行。
   必须在「每一条单据自己的类型列」下取值：混在一起用流水列渲染合同大表，
   就会出现整行空白（2026-12-11 用户反馈「CRM 数据没映射到项目列」即此因）。 */
function entryRecordRow(e, cols){
  const v=e.values||{};
  const row={};
  cols.forEach(c=>{
    if(c.key==='_kind') row[c.key]=e.kind||'';
    else if(c.key==='_status') row[c.key]=(ENTRY_STATUS_CN[e.status]||e.status||'')+(e.posted?'（已联动报表）':'');
    else if(c.key==='_by') row[c.key]=e.submitted_by||'';
    else if(c.key==='_created') row[c.key]=String(e.created_at||'').slice(0,16).replace('T',' ');
    else if(c.key==='_ops') row[c.key]='修改 删除';
    else if(c.key==='_subject_combo') row[c.key]=[v.subject_level2,v.subject_detail].filter(Boolean).join(' / ');
    else row[c.key]=v[c.key]==null?'':String(v[c.key]);
  });
  row.id=e.id;
  row._kind=e.kind||'';
  row._status=e.status||'';   // 供操作列判断是否显示「提交」
  return row;
}
function recordRows(list, day){
  const cols=recordColumns();
  return filterEntriesByDay(list, day).map(e=>entryRecordRow(e, cols));
}
/* 通用合计栏：对当前「筛选后可见行」按指定金额列求和（2026-12-11）
   行数据来自 GridTable 的 onRender 回调（已应用表头筛选/排序），
   所以合计会随筛选条件变化，而不是全表合计。 */
function renderSumBar(elId, rows, cols, note){
  const el = document.getElementById(elId);
  if(!el) return;
  const list = rows || [];
  const num = v => {
    const n = Number(String(v == null ? '' : v).replace(/,/g, '').trim());
    return Number.isFinite(n) ? n : 0;
  };
  const items = (cols || []).map(c => {
    const sum = list.reduce((a, r) => a + num(r[c.key]), 0);
    return `<span class="inv-total-item">${esc(c.label || c.cn || c.key)} <b>¥${fmt(sum)}</b></span>`;
  }).join('');
  el.innerHTML = `<span class="inv-total-label">${esc(note || '筛选后合计')}（${list.length} 行）</span>${items}`;
}
/* 录入记录里当前列定义下的金额列（合同大表有 9 个金额列，带「收款方/成本方」前缀区分） */
function recordMoneyCols(){
  return recordColumns().filter(c => c.type === '金额')
    .map(c => ({key: c.key, label: (c.group ? c.group + '·' : '') + c.cn}));
}
function renderRecordTotal(rows){
  renderSumBar('record-total', rows, recordMoneyCols(), '当前筛选合计');
}
async function afterEntryMutation(){
  // 修改/删除后：刷新录入列表、余额看板、费用报表及驾驶舱相关视图
  const listRes=await api('/api/entries');
  window._entryList=listRes.entries||[];
  if(typeof loadCashierBalances==='function') await loadCashierBalances();
  if(typeof loadCashierReports==='function' && document.getElementById('cash-report-box')) await loadCashierReports();
  if(typeof render==='function') await render();
  const day=recordRangeValue()||'all';
  const kind=(document.getElementById('record-kind')||{}).value||'';
  renderRecordTable(window._entryList.filter(e=>!kind||e.kind===kind),day);
}
/* 「我的录入记录」只展示当前角色有权录入的类型（2026-12-11）
   原因：出纳账号会在列表里看到会计/导入方录入的「合同大表」单据，
   看起来像"会计的账跑到出纳日记账里"。这里按角色可录入类型收口；
   无录入权限的角色（批准人/高管）保持只读全量，不做裁剪。 */
function scopedEntries(list){
  const allowed = myKinds();
  if(!allowed || !allowed.length) return list || [];
  return (list || []).filter(e => allowed.includes(e.kind));
}
/* 记录表的操作列定义：草稿才显示「提交」 */
function recordColsWithOps(cols){
  return cols.map(c=>c.key==='_ops'
    ? {...c, actions:(row)=>[
        ...(row._status==='draft'
            ? [{key:'submit',id:row.id,label:'提交',title:'提交审批（提交后进入待我审批）'}]
            : []),
        {key:'edit',id:row.id,label:'修改',title:'修改该笔记录并自动重算关联数据'},
        {key:'del',id:row.id,label:'删除',title:'删除该笔记录并自动重算关联数据'}]}
    : c);
}
async function onRecordAction(op,id){
  if(!id) return;
  if(op==='submit'){
    const r=await api('/api/entries/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    if(!r.ok){ alert(r.error||'提交失败'); return; }
    await afterEntryMutation();
    return;
  }
  if(op==='del'){
    if(!confirm('确定删除该笔记录？删除后余额看板、费用报表等关联数据将自动重算。')) return;
    const r=await api('/api/entries/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    alert(r.ok?('已删除'+(r.posting?'，关联数据已自动重算':'')):(r.error||'删除失败'));
    if(r.ok) await afterEntryMutation();
    return;
  }
  if(op==='edit'){
    const e=(window._entryList||[]).find(x=>x.id===id);
    if(!e){ alert('未找到该记录'); return; }
    openEntryForm(e.kind, id, false);
  }
}
function renderRecordTable(list, day){
  const mount=document.getElementById('recordGridBox');
  if(!mount) return;
  const items=filterEntriesByDay(scopedEntries(list), day);
  const kindSel=(document.getElementById('record-kind')||{}).value||'';
  const cnt=document.getElementById('record-count');
  if(cnt) cnt.textContent=`${items.length} 条`;
  // 类型=全部：按类型分组，每组用自己的列定义渲染。
  // 混在一张表里只能用一种列结构，合同大表会被套进流水列导致整行空白。
  if(!kindSel){ renderRecordGroups(mount, items); return; }
  const cols=recordColumns();
  const rows=items.map(e=>entryRecordRow(e, cols));
  const withOps=recordColsWithOps(cols);
  if(window._recGrid){
    // render() 会重建整个面板，#recordGridBox 是新的 DOM，必须重新指过去
    window._recGrid.mount=mount;
    window._recGrid.columns=withOps;
    window._recGrid.rows=rows;
    window._recGrid.onAction=onRecordAction;
    window._recGrid.onRender=renderRecordTotal;
    window._recGrid.render();
  } else {
    mount.innerHTML='';
    window._recGrid=new GridTable({
      mount, columns:withOps, rows, editable:false, keyField:'id', msgEl:'record-msg',
      onAction:onRecordAction, onRender:renderRecordTotal,
      onDelete:async(id)=>{
        const r=await api('/api/entries/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
        alert(r.ok?'已删除':(r.error||'删除失败'));
        if(r.ok) await afterEntryMutation();
      }
    });
  }
}
/* 全部类型视图：每个类型一个区块（标题 + 条数 + 导出 + 表格 + 合计） */
function renderRecordGroups(mount, items){
  // 先清掉上一批实例的全局监听，避免重复绑定
  Object.values(window._recGrids||{}).forEach(g=>{
    if(g && g._onDocDown) document.removeEventListener('mousedown', g._onDocDown);
  });
  window._recGrids={};
  window._recGrid=null;
  const groups=new Map();
  items.forEach(e=>{
    const k=e.kind||'（未分类）';
    if(!groups.has(k)) groups.set(k,[]);
    groups.get(k).push(e);
  });
  if(!groups.size){ mount.innerHTML='<div class="muted" style="padding:12px">当前筛选条件下没有记录</div>'; return; }
  let html='';
  let i=0;
  groups.forEach((list, kind)=>{
    const rows=list.map(e=>entryRecordRow(e, recordColumns(kind)));
    const gid=`rec-g-${i}`, tid=`rec-gt-${i}`;
    html+=`<div class="rec-group" style="margin-top:12px">
      <div class="rec-group-head" style="display:flex;align-items:center;gap:10px;margin:6px 0 4px">
        <b style="font-size:13px">${esc(ENTRY_ICON[kind]||'▫')} ${esc(kind)}</b>
        <span class="muted">${rows.length} 条</span>
        <button class="btn sm" onclick="const g=window._recGrids['${esc(kind)}']; if(g) g.exportCSV('${esc(kind)}.csv')">导出 CSV</button>
      </div>
      <div id="${gid}"></div>
      <div id="${tid}" class="inv-total-bar"></div>
    </div>`;
    i++;
  });
  mount.innerHTML=html;
  let j=0;
  groups.forEach((list, kind)=>{
    const cols=recordColumns(kind);
    const rows=list.map(e=>entryRecordRow(e, cols));
    const money=cols.filter(c=>c.type==='金额')
      .map(c=>({key:c.key,label:(c.group?c.group+'·':'')+(c.cn||c.key)}));
    const tid=`rec-gt-${j}`;
    const grid=new GridTable({
      mount:`rec-g-${j}`, columns:recordColsWithOps(cols), rows, editable:false,
      keyField:'id', msgEl:'', toolbar:null, onAction:onRecordAction,
      onRender:vis=>renderSumBar(tid, vis, money, kind+' 合计')
    });
    window._recGrids[kind]=grid;
    j++;
  });
}
/* 导出：选中类型时导出当前表；全部类型时导出所有分组（列取并集） */
function exportRecordCSV(){
  const kindSel=(document.getElementById('record-kind')||{}).value||'';
  if(kindSel){ if(window._recGrid) window._recGrid.exportCSV('我的录入记录.csv'); return; }
  const kinds=[...new Set((window._entryList||[]).map(e=>e.kind))];
  const day=recordRangeValue()||'all';
  const items=filterEntriesByDay(scopedEntries(window._entryList||[]), day);
  const colMap=new Map();
  kinds.forEach(k=>recordColumns(k).forEach(c=>{
    if(c.key==='_ops') return;
    if(!colMap.has(c.key)) colMap.set(c.key,{key:c.key,label:(c.group?c.group+'·':'')+(c.cn||c.key)});
  }));
  const cols=[...colMap.values()];
  const head=cols.map(c=>c.label).join(',');
  const lines=items.map(e=>{
    const row=entryRecordRow(e, recordColumns(e.kind));
    return cols.map(c=>{
      const v=String(row[c.key]==null?'':row[c.key]);
      return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;
    }).join(',');
  });
  const blob=new Blob(['\ufeff'+head+'\n'+lines.join('\n')],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob);
  a.download='我的录入记录（全部类型）.csv'; a.click(); URL.revokeObjectURL(a.href);
}
function renderRecordToolbar(kinds, defaultDay){
  const typs=Array.from(new Set(kinds)).map(k=>`<option>${esc(k)}</option>`).join('');
  const day=defaultDay||latestEntryDay(window._entryList||[]);
  const years=Array.from(new Set((window._entryList||[]).map(entryRowDate).filter(d=>/^\d{4}-/.test(d)).map(d=>d.slice(0,4)))).sort();
  return `<div class="gt-toolbar">
    <label>日期粒度 <select id="record-gran" onchange="onRecordGran(this.value)">
      <option value="day">日</option><option value="month">月</option><option value="year">年</option><option value="range">任意期间</option>
    </select></label>
    <label id="record-day-lbl">日期 <input type="date" id="record-day" value="${day}"></label>
    <label id="record-month-lbl" style="display:none">月份 <input type="month" id="record-month" value="${day.slice(0,7)}"></label>
    <label id="record-year-lbl" style="display:none">年份 <select id="record-year">${years.map(y=>`<option ${y===day.slice(0,4)?'selected':''}>${y}</option>`).join('')}</select></label>
    <span id="record-range-lbl" style="display:none"><input type="date" id="record-rs" value="${day}"> 至 <input type="date" id="record-re" value="${day}"></span>
    <button class="btn sm primary" onclick="queryRecords()">查询</button>
    <button class="btn sm" onclick="resetRecords()">全部</button>
    <label>类型 <select id="record-kind" onchange="onRecordKindChange()"><option value="">全部</option>${typs}</select></label>
    <button class="btn sm" onclick="submitDisplayedDrafts()" title="把当前列表里的草稿一次性提交审批">提交本页草稿</button>
    <button class="btn sm" onclick="exportRecordCSV()">导出 CSV</button>
    <span class="gt-msg" id="record-msg"></span>
    <span class="muted" id="record-count"></span>
  </div>`;
}
function onRecordGran(g){
  const ids={day:'record-day-lbl',month:'record-month-lbl',year:'record-year-lbl',range:'record-range-lbl'};
  Object.keys(ids).forEach(k=>{const el=document.getElementById(ids[k]);if(el)el.style.display=k===g?'':'none';});
}
function recordRangeValue(){
  const g=(document.getElementById('record-gran')||{}).value||'day';
  if(g==='month') return (document.getElementById('record-month')||{}).value||'';
  if(g==='year') return (document.getElementById('record-year')||{}).value||'';
  if(g==='range'){
    const s=(document.getElementById('record-rs')||{}).value||'';
    const e=(document.getElementById('record-re')||{}).value||'';
    return s||e?`${s}~${e}`:'';
  }
  return (document.getElementById('record-day')||{}).value||'';
}
function queryRecords(){
  const day=recordRangeValue();
  const kind=(document.getElementById('record-kind')||{}).value||'';
  const list=(window._entryList||[]).filter(e=>!kind||e.kind===kind);
  renderRecordTable(list,day||'all');
}
/* 切换类型：清空日期条件直接看该类型全部，避免沿用别的类型的日期查成空表（2026-12-11） */
function onRecordKindChange(){
  ['record-day','record-month','record-rs','record-re'].forEach(id=>{const el=document.getElementById(id);if(el)el.value='';});
  if(window._recGrid) window._recGrid.filters={};
  queryRecords();
}
/* 批量提交当前列表里的草稿：草稿不提交就进不了「待我审批」，也永远过不了账（2026-12-11 补） */
async function submitDisplayedDrafts(){
  // 全部类型视图下是多张分组表，要把各组草稿都收进来
  const groups=Object.values(window._recGrids||{}).filter(Boolean);
  const rows=groups.length ? groups.flatMap(g=>g.rows||[]) : ((window._recGrid&&window._recGrid.rows)||[]);
  const ids=[...new Set(rows.filter(r=>r._status==='draft').map(r=>r.id))];
  if(!ids.length){ alert('当前列表没有可提交的草稿'); return; }
  if(!confirm(`把当前列表里的 ${ids.length} 条草稿提交审批？`)) return;
  let ok=0, fail=0;
  for(const id of ids){
    const r=await api('/api/entries/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    if(r&&r.ok) ok++; else fail++;
  }
  alert(`已提交 ${ok} 条${fail?`，失败 ${fail} 条`:''}，请到「待我审批」核对`);
  await afterEntryMutation();
}
function resetRecords(){
  ['record-day','record-month','record-rs','record-re'].forEach(id=>{const el=document.getElementById(id);if(el)el.value='';});
  // 只清日期条件，保留「类型」：类型决定表格列，混类型会把合同大表按流水列渲染成空行
  if(window._recGrid){window._recGrid.filters={};window._recGrid.sort=null;}
  queryRecords();
}
async function renderEntry(main){
  const [metaRes, listRes, optRes] = await Promise.all([
    api('/api/entries/meta'), api('/api/entries'), api('/api/cashier/options')]);
  entryMeta = metaRes.kinds || {};
  window._cashierOptions = optRes || {accounts:[],subjects:{}};
  window._entryList = listRes.entries||[];
  const retired=window._cashierOptions.retired_entry_kinds||[];
  const kinds = myKinds().filter(k=>!retired.includes(k));
  const cy = new Date().getFullYear();
  const gridDefault = kinds.includes('银行流水') ? '银行流水' : (kinds[0]||'');
  const showCashier = kinds.includes('银行流水') || kinds.includes('账户期初余额');
  const cashYears=Array.from(new Set((window._entryList||[]).map(entryRowDate).filter(d=>/^\d{4}-/.test(d)).map(d=>d.slice(0,4)))).sort().reverse();
  if(!cashYears.includes(String(cy))) cashYears.unshift(String(cy));
  const cashierSection = showCashier ? `
    <div class="panel"><h3>账户余额看板</h3>
      <p class="hint">按筛选期统计各账户期初余额、本期收入、本期支出与期末余额；只统计已入账单据。</p>
      <div class="row" style="gap:10px;flex-wrap:wrap">
        <label>开始日期 <input type="date" id="cash-start" value="${cy}-01-01"></label>
        <label>结束日期 <input type="date" id="cash-end" value="${cy}-12-31"></label>
        <button class="btn primary sm" onclick="loadCashierBalances()">查询余额</button>
      </div>
      <div id="cash-balance-box" style="margin-top:10px"></div>
    </div>
    <div class="panel"><h3>费用与其他往来报表</h3>
      <p class="hint">费用汇总表按科目分组、1–12 月列示并合计（格式同《艾迪亚费用汇总表》）；月度明细按筛选期列出每笔费用；其他应收/应付按日期筛选统计。</p>
      <div class="row" style="gap:10px;flex-wrap:wrap">
        <label>年份（可选） <select id="cash-year" onchange="onCashYearChange(this.value)"><option value="">留空按日期区间</option>${cashYears.map(y=>`<option value="${y}" ${y===String(cy)?'selected':''}>${y} 年</option>`).join('')}</select></label>
        <label>月份（可选） <input id="cash-month" placeholder="如 10" style="width:90px"></label>
        <label>开始日期 <input type="date" id="cash-rstart" value="${cy}-01-01"></label>
        <label>结束日期 <input type="date" id="cash-rend" value="${cy}-12-31"></label>
        <button class="btn primary sm" onclick="loadCashierReports()">查询报表</button>
      </div>
      <div id="cash-report-box" style="margin-top:10px"></div>
    </div>` : '';
  main.innerHTML = `
    <div class="note ok"><b>数据录入</b> · 出纳只需录入银行流水与现金收支（付款信息已在其中），账户期初余额用于初始化；付款登记已停用。所有录入在下方类 Excel 表格中完成，保存后直接入账并联动报表。</div>
    <div class="entry-toolbar">
      <span class="muted">快捷入口</span>
      <label class="btn primary file-btn">上传 Excel 批量导入
        <input type="file" id="entryFile" accept=".xlsx,.xls" onchange="pickUpload(event)" style="display:none"></label>
      <label>单笔录入 <select onchange="if(this.value)openEntryForm(this.value);this.value=''"><option value="">选择类型</option>${kinds.map(k=>`<option>${esc(k)}</option>`).join('')}</select></label>
    </div>
    <div class="panel"><h3>表格化批量录入（Excel 式）</h3>
      <div id="acct-check-bar"></div>
      <p class="hint">与 Excel / WPS 操作一致：<b>方向键 / Enter / Tab</b> 移动单元格，<b>Shift+方向键</b>扩展选区，<b>Ctrl+A/C/V/X/Z/Y</b> 全选/复制/粘贴/剪切/撤销/重做，<b>Delete</b> 清空，<b>右键</b>插入或删除行，点表头可筛选与排序；从 Excel 整块复制后点选首格 Ctrl+V 即可粘贴。<b>Ctrl+S</b> 保存并直接入账，<b>Ctrl+;</b> 在日期格填当天。账户名称输入关键字自动带出完整账户；<b>「收付款单位」「摘要」支持历史记忆联想</b>——输入「传媒」即列出所有录入过、包含「传媒」的单位，也支持空格分词（如「北京 传媒」），↑↓ 选择、Enter 取用，直接回车则保留你输入的原样文本；公司、科目按层级联动选择，无需手填科目全称。</p>
      <div class="grid-tools">
        <label>录入类型 <select id="grid-kind" onchange="onGridKindChange()">${kinds.map(k=>`<option ${k===gridDefault?'selected':''}>${esc(k)}</option>`).join('')}</select></label>
        <button class="btn sm" onclick="window._grid&&window._grid.addRow('after')">＋ 新增一行</button>
        <button class="btn primary sm" id="grid-save-btn" title="快捷键 Ctrl+S" onclick="saveBulkGrid()">保存为草稿</button>
        <button class="btn sm" onclick="window._grid&&window._grid.exportCSV('录入表格.csv')">导出表格</button>
        <span class="gt-msg" id="grid-msg"></span>
      </div>
      <div class="bulk-grid-wrap" id="bulkGridBox"></div>
    </div>
    <div id="uploadBox"></div>
    <div class="panel"><h3>我的录入记录（默认最近一天）</h3>
      ${renderRecordToolbar(kinds, latestEntryDay(window._entryList))}
      <div id="recordGridBox"></div>
      <div id="record-total" class="inv-total-bar"></div>
    </div>${cashierSection}`;
  renderBulkGrid();
  renderRecordTable(window._entryList, latestEntryDay(window._entryList));
  loadValueMemory();   // 预取历史收付款单位/摘要，第一次输入就能联想
  loadAccountCheck().then(()=>syncGridAcctHints());
  if(showCashier){ loadCashierBalances(); loadCashierReports(); }
}
function syncGridAcctHints(){
  const box=document.getElementById('acct-check-bar');
  if(!box) return;
  const data=_acctCheckCache||{rows:[]};
  const rows=(data.rows||[]).filter(x=>x.level==='warn');
  const only=(data.ledger_only||[]);
  let html='';
  if(rows.length){
    html+=`<div class="note warn-note"><b>账户-公司映射需核对（${rows.length} 个）：</b>`+
      rows.map(x=>`${esc(x.account)}（账户名指向「${esc(x.expected||'—')}」，现配置「${esc(x.company)}」）`).join('；')+
      `。修正由系统管理员维护账户配置后自动消失。</div>`;
  }
  if(only.length){
    html+=`<div class="note amber"><b>日记账有流水、但录入下拉里没有的账户（${only.length} 个）：</b>`+
      only.map(x=>`${esc(x.bank)}（${x.rows} 笔：${(x.distribution||[]).map(d=>esc(d.company)+' '+d.count+' 笔').join('、')}）`).join('；')+
      `。这些账户的流水目前无法在系统里录入，需补进账户清单。</div>`;
  }
  const retired=(data.retired_accounts||[]);
  if(retired.length){
    html+=`<div class="note"><b>已注销主体（不补录入下拉）：</b>`+
      retired.map(x=>`${esc(x.bank)}（历史 ${x.rows} 笔，${esc(x.note||'主体已注销')}）`).join('；')+`。</div>`;
  }
  box.innerHTML=html;
}
async function loadCashierBalances(){
  const box=document.getElementById('cash-balance-box'); if(!box) return;
  const start=document.getElementById('cash-start').value;
  const end=document.getElementById('cash-end').value;
  box.innerHTML='<div class="note blue">正在读取账户余额…</div>';
  const r=await api(`/api/cashier/balances?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`);
  if(r.error){ box.innerHTML='<div class="note">'+esc(r.error)+'</div>'; return; }
  const t=r.totals||{};
  const flagBadge=x=>{
    const level=x.company_flag||'';
    const dist=(x.company_distribution||[]).map(d=>`${d.company} ${d.count} 笔`).join('、')||'无流水';
    if(level==='warn') return ` <span class="acct-flag warn" title="账户名指向的主体与配置公司不一致，请核对账户配置">⚠ 待核对</span>`;
    if(level==='hint') return ` <span class="acct-flag hint" title="该账户历史流水没有本公司的业务：${ae(dist)}">流水不符</span>`;
    if(level==='confirmed') return ` <span class="acct-flag ok" title="${ae(x.company_note||'已确认主体口径')}">已确认</span>`;
    return '';
  };
  const rows=(r.rows||[]).map(x=>`<tr>
    <td title="${esc(x.account)}">${esc(x.account)}</td><td title="${esc(x.company)}">${esc(x.company)}${flagBadge(x)}</td>
    <td class="num"${x.opening_backfill?` title="期初日期 ${esc(x.opening_backfill)} 晚于查询起点，已按该日期余额倒推"`:''}>¥${fmt(x.opening)}${x.opening_backfill?' <span class="muted" style="font-size:11px">倒推</span>':''}</td><td class="num">¥${fmt(x.income)}</td>
    <td class="num">¥${fmt(x.expense)}</td><td class="num"><b>¥${fmt(x.closing)}</b></td>
    <td class="num">${x.flow_count}</td><td class="spacer"></td></tr>`).join('');
  const align=r.alignment?`<div class="note blue" style="margin-bottom:10px"><b>余额对齐口径：</b>${esc(r.alignment.method)}</div>`:'';
  box.innerHTML=`${align}<div class="kpis" style="margin-bottom:10px">
      <div class="kpi"><b>¥${chartFmt(t.opening||0)}</b><span>期初余额合计</span></div>
      <div class="kpi"><b>¥${chartFmt(t.income||0)}</b><span>本期收入合计</span></div>
      <div class="kpi"><b>¥${chartFmt(t.expense||0)}</b><span>本期支出合计</span></div>
      <div class="kpi"><b>¥${chartFmt(t.closing||0)}</b><span>期末余额合计</span></div>
    </div>
    <div class="table-wrap"><table class="bal-table">
      <colgroup><col style="width:200px"><col style="width:280px"><col style="width:122px"><col style="width:122px"><col style="width:122px"><col style="width:128px"><col style="width:84px"><col></colgroup>
      <thead><tr><th>账户名称</th><th>公司</th><th class="num">期初余额</th><th class="num">本期收入</th><th class="num">本期支出</th><th class="num">期末余额</th><th class="num">流水笔数</th><th class="spacer"></th></tr></thead>
      <tbody>${rows||'<tr><td colspan="8">暂无已入账流水或期初余额</td></tr>'}</tbody></table></div>`;
}
function renderAnnualExpenseMatrix(m){
  if(!m) return '';
  const months=m.months||[];
  const groups=m.groups||[];
  const cell=v=>Number(v)?('¥'+fmt(v)):'';
  const head=`<tr><th colspan="2">科目（净额：支出−收入）</th>${months.map(x=>`<th>${esc(x)}</th>`).join('')}<th>合计</th></tr>`;
  const body=groups.map(g=>g.items.map((it,i)=>
    `<tr>${i===0?`<td class="grp" rowspan="${g.items.length}">${esc(g.name)}</td>`:''}<td>${esc(it.name)}</td>`+
    (it.months||[]).map(v=>`<td class="num">${cell(v)}</td>`).join('')+
    `<td class="num">${cell(it.total)}</td></tr>`).join('')).join('');
  const total=`<tr><td class="grp" colspan="2"><b>合计</b></td>`+
    (m.total_months||[]).map(v=>`<td class="num"><b>${cell(v)}</b></td>`).join('')+
    `<td class="num"><b>${cell(m.total)}</b></td></tr>`;
  return `<h4>${esc(m.title||'')}<span class="muted" style="font-weight:400;font-size:12px;margin-left:10px">表格可上下滚动查看全部科目（表头固定）</span></h4>
    <div class="table-wrap expense-full"><table class="expense-matrix"><thead>${head}</thead>
    <tbody>${body}${total}</tbody></table></div>`;
}
function onCashYearChange(y){
  if(!y) return;  // 留空时保留用户自定义日期区间
  const s=document.getElementById('cash-rstart'), e=document.getElementById('cash-rend');
  if(s) s.value=`${y}-01-01`;
  if(e) e.value=`${y}-12-31`;
}
async function loadCashierReports(){
  const box=document.getElementById('cash-report-box'); if(!box) return;
  const year=document.getElementById('cash-year').value.trim();
  const month=document.getElementById('cash-month').value.trim();
  const start=document.getElementById('cash-rstart').value;
  const end=document.getElementById('cash-rend').value;
  box.innerHTML='<div class="note blue">正在读取费用与往来报表…</div>';
  const r=await api(`/api/cashier/expense-report?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`);
  if(r.error){ box.innerHTML='<div class="note">'+esc(r.error)+'</div>'; return; }
  const rec=r.receivables||{};
  // 2026-12-11：加部门分类；隐藏公司与费用净额列；收付款单位沿用录入原始值
  const detCols=[
    {key:'date',cn:'日期'},{key:'account',cn:'账户'},{key:'counterparty',cn:'收付款单位'},
    {key:'summary',cn:'摘要'},{key:'subject',cn:'科目'},
    {key:'dept_category',cn:'部门分类'},
    {key:'income',cn:'收入金额'},{key:'expense',cn:'支出金额'},
    {key:'payment_request_no',cn:'付款申请单号'}
  ];
  const detRows=(r.detail||[]).map(x=>({...x}));
  const recCols=[
    {key:'date',cn:'日期'},{key:'type',cn:'类型'},{key:'counterparty',cn:'往来单位'},
    {key:'subject',cn:'科目'},{key:'income',cn:'收入'},{key:'expense',cn:'支出'},{key:'net',cn:'净额'}
  ];
  const recRows=(rec.detail||[]).map(x=>({...x}));
  box.innerHTML=`<div class="kpis" style="margin-bottom:10px">
      <div class="kpi"><b>¥${chartFmt(r.total||0)}</b><span>筛选期费用净额（支出−收入）</span></div>
      <div class="kpi"><b>¥${chartFmt(r.expense_total||0)}</b><span>支出合计</span></div>
      <div class="kpi"><b>¥${chartFmt(r.income_total||0)}</b><span>收入合计</span></div>
      <div class="kpi"><b>${(r.detail||[]).length}</b><span>费用流水笔数</span></div>
    </div>
    ${renderAnnualExpenseMatrix(r.annual_matrix)}
    <h4 style="margin-top:14px">费用月度明细
      <button class="btn sm" style="margin-left:8px" onclick="window._cashDetGrid&&window._cashDetGrid.exportCSV('费用月度明细.csv')" title="导出当前筛选后的明细">导出表格</button>
    </h4>
    <p class="hint">表头漏斗可筛选：点「日期」列选「日期筛选」按日/月/年层级或输入起止日期；其余列可用搜索框、下拉勾选与计数快速定位。公司列与费用净额列已按出纳要求隐藏；新增部门分类列。「收付款单位」取自录入时填写的原始值——早期几笔手续费被填成了银行简称（如中信银行），如需批量更正请在「我的录入记录」逐笔修改。</p>
    <div id="cash-det-grid"></div>
    <div id="cash-det-total" class="inv-total-bar"></div>
    <h4 style="margin-top:14px">其他应收 / 其他应付
      <button class="btn sm" style="margin-left:8px" onclick="window._cashRecGrid&&window._cashRecGrid.exportCSV('其他应收应付.csv')" title="导出当前筛选后的明细">导出表格</button>
    </h4>
    <div id="cash-rec-grid"></div>
    <div id="cash-rec-total" class="inv-total-bar"></div>`;
  const detMoney=[{key:'income',label:'收入金额'},{key:'expense',label:'支出金额'}];
  const recMoney=[{key:'income',label:'收入'},{key:'expense',label:'支出'},{key:'net',label:'净额'}];
  const onDetRender=rows=>renderSumBar('cash-det-total',rows,detMoney,'费用明细合计');
  const onRecRender=rows=>renderSumBar('cash-rec-total',rows,recMoney,'往来合计');
  if(window._cashDetGrid){
    window._cashDetGrid.columns=detCols;window._cashDetGrid.rows=detRows;
    window._cashDetGrid.onRender=onDetRender;window._cashDetGrid.render();
  }
  else window._cashDetGrid=new GridTable({mount:'cash-det-grid',columns:detCols,rows:detRows,editable:false,msgEl:'',toolbar:null,onRender:onDetRender});
  if(window._cashRecGrid){
    window._cashRecGrid.columns=recCols;window._cashRecGrid.rows=recRows;
    window._cashRecGrid.onRender=onRecRender;window._cashRecGrid.render();
  }
  else window._cashRecGrid=new GridTable({mount:'cash-rec-grid',columns:recCols,rows:recRows,editable:false,msgEl:'',toolbar:null,onRender:onRecRender});
}
/* 全局 Ctrl+S：无论焦点在表格内还是页面别处，都保存录入表格并阻止浏览器「另存为」（2026-12-11） */
document.addEventListener('keydown', e=>{
  if((e.ctrlKey||e.metaKey) && (e.key==='s'||e.key==='S')){
    if(currentTab==='entry' && typeof saveBulkGrid==='function'){
      e.preventDefault(); e.stopPropagation();
      saveBulkGrid();
    }
  }
}, true);
function continuousCount(){ return window._entryContinuousCount||0; }
function entryFormFields(){
  return Array.from(document.querySelectorAll('#entryModal [data-entry-field]')).filter(el=>!el.disabled);
}
function focusEntryField(index){
  const el=entryFormFields()[index];
  if(!el) return;
  el.focus();
  if(el.type==='date' && typeof el.showPicker==='function'){ try{ el.showPicker(); }catch(_){} }
}
function jumpNextEntryField(el){
  const fields=entryFormFields();
  const i=fields.indexOf(el);
  if(i>=0 && i<fields.length-1) focusEntryField(i+1);
}
function onEntryFieldKeydown(e){
  if(e.key!=='Enter' && e.key!=='Tab') return;
  e.preventDefault();
  const fields=entryFormFields();
  const i=fields.indexOf(e.currentTarget);
  if(e.key==='Tab'){
    const next=i+(e.shiftKey?-1:1);
    if(next>=0 && next<fields.length) focusEntryField(next);
    else {
      const target=e.shiftKey?'entry-cancel':(document.getElementById('entry-save-continue')?'entry-save-continue':'entry-save-close');
      const btn=document.getElementById(target);
      if(btn) btn.focus();
    }
    return;
  }
  if(i===fields.length-1){
    const modal=document.getElementById('entryModal');
    const editing=!!(modal&&modal.dataset.entryId);
    saveEntryForm(modal.dataset.kind, modal.dataset.entryId||'', editing?'close':'continue');
  } else focusEntryField(i+1);
}
function onEntryFieldChange(e){
  if(e.target && e.target.value) jumpNextEntryField(e.target);
}
function initEntryFormKeyboard(kind, id){
  const modal=document.getElementById('entryModal');
  if(!modal) return;
  modal.dataset.kind=kind;
  modal.dataset.entryId=id||'';
  Array.from(modal.querySelectorAll('[id^="fld-"]')).forEach(el=>el.setAttribute('data-entry-field','1'));
  entryFormFields().forEach((el,i)=>{
    el.dataset.entryIndex=String(i);
    if(el.readOnly) el.tabIndex=-1;
    el.addEventListener('keydown', onEntryFieldKeydown);
    if(el.tagName==='SELECT'||el.type==='date') el.addEventListener('change', onEntryFieldChange);
  });
  const first=entryFormFields()[0];
  if(first) setTimeout(()=>first.focus(),0);
}
function openEntryForm(kind, id, keepContinuous){
  if(!keepContinuous) window._entryContinuousCount=0;
  const cols = (entryMeta[kind]?.columns)||[];
  const existing = id ? (window._entryList||[]).find(e=>e.id===id) : null;
  const vals = existing?.values||{};
  const fields = cols.map(c=>{
    const req = c.required?'<span style="color:#A32D2D">*</span>':'';
    const stored = vals[c.key]!=null?vals[c.key]:'';
    const v = (!id && c.type==='日期' && !stored) ? todayStr() : stored;
    const cashierKind = kind==='银行流水' || kind==='账户期初余额';
    const input = c.type==='日期'
      ? `<input type="date" id="fld-${ae(c.key)}" value="${ae(v)}">`
      : c.key==='bank_account' && cashierKind
      ? `<select id="fld-bank_account" onchange="onCashierAccountChange()">${selOptions((cashierOpts().accounts||[]).map(x=>({name:x.name,label:`${x.company}（${x.name}）`})), v, '请选择账户')}</select>`
      : c.key==='company' && cashierKind
      ? `<select id="fld-company">${companyOptions(v||accountCompany(vals.bank_account||''))}</select><div class="hint" id="acct-company-hint" style="display:none"></div>`
      : c.key==='subject_level1' && kind==='银行流水'
      ? `<select id="fld-subject_level1" onchange="onCashierSubject1Change()">${subject1Options(v)}</select>`
      : c.key==='subject_level2' && kind==='银行流水'
      ? `<select id="fld-subject_level2" onchange="onCashierSubject2Change()">${subject2Options(vals.subject_level1||'',v)}</select>`
      : c.key==='subject_detail' && kind==='银行流水'
      ? `<select id="fld-subject_detail" onchange="updateCashierSubject()">${subject3Options(vals.subject_level1||'',vals.subject_level2||'',v)}</select>`
      : c.key==='subject' && kind==='银行流水'
      ? `<input id="fld-subject" value="${ae(v)}" readonly>`
      : c.key==='dept_category'
      ? `<select id="fld-${ae(c.key)}"><option value="">请选择</option>${['总部','线上','户外','AI','往来'].map(x=>`<option ${v===x?'selected':''}>${x}</option>`).join('')}</select>`
      : c.key==='biz_line'
      ? `<select id="fld-${ae(c.key)}"><option value="">请选择</option>${['AI','户外','线上','总部'].map(x=>`<option ${v===x?'selected':''}>${x}</option>`).join('')}</select>`
      : c.key==='direction'
      ? `<select id="fld-${ae(c.key)}"><option value="">请选择</option>${['收','支'].map(x=>`<option ${v===x?'selected':''}>${x}</option>`).join('')}</select>`
      : `<input id="fld-${ae(c.key)}" value="${ae(v)}" placeholder="${esc(c.desc||'')}">`;
    return `<div class="form-field"><label>${esc(c.cn)} ${req}</label>${input}<div class="hint">${esc(c.desc||'')}</div></div>`;
  }).join('');
  const count=continuousCount();
  const auto=entryMeta[kind]?.approval_level==='auto';
  const saveClose=auto?'保存并直接入账':'保存并关闭';
  const saveContinue=auto?'保存并直接入账+继续':'保存草稿并继续';
  const actions=id
    ? `<button class="btn" id="entry-cancel" onclick="closeModal()">取消</button>
       <button class="btn primary" id="entry-save-close" onclick="saveEntryForm('${ae(kind)}','${id||''}','close')">${auto?'保存并直接入账':'保存草稿'}</button>`
    : `<button class="btn" id="entry-cancel" onclick="closeModal()">取消</button>
       <button class="btn" id="entry-save-close" onclick="saveEntryForm('${ae(kind)}','${id||''}','close')">${saveClose}</button>
       <button class="btn primary" id="entry-save-continue" onclick="saveEntryForm('${ae(kind)}','${id||''}','continue')">${saveContinue}</button>`;
  showModal(`<h3>${id?'编辑':'录入'}${esc(kind)}</h3>
    <div class="form-grid">${fields}</div>
    <div id="formMsg" class="note ok" style="${count>0?'':'display:none'}">${count>0?`本次已连续录入 ${count} 笔，可继续录入下一笔。`:''}</div>
    <div id="formErr" style="color:#A32D2D;font-size:13px"></div>
    <div class="modal-actions">${actions}</div>
    <div class="hint" style="margin-top:6px">快捷录入：回车或 Tab 跳下一项，空项回车直接跳过；下拉框、日期选完自动跳下一项；最后一项回车保存草稿。</div>`);
  if(kind==='银行流水') updateCashierSubject();
  if(kind==='银行流水' || kind==='账户期初余额'){
    loadAccountCheck().then(()=>{ refreshAcctHint(); syncGridAcctHints(); });
  }
  initEntryFormKeyboard(kind,id);
}
async function saveEntryForm(kind, id, mode){
  const cols=(entryMeta[kind]?.columns)||[];
  const values={};
  cols.forEach(c=>{ const el=document.getElementById('fld-'+c.key); if(el) values[c.key]=el.value.trim(); });
  const url = id?'/api/entries/update':'/api/entries/create';
  const body = id?{id, values}:{kind, values};
  const r = await api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const err=document.getElementById('formErr');
  const msg=document.getElementById('formMsg');
  if(r.ok){
    if(err) err.textContent='';
    if(mode==='continue' && !id){
      window._entryContinuousCount=continuousCount()+1;
      await render();
      openEntryForm(kind,'',true);
      const nextMsg=document.getElementById('formMsg');
      const savedText=(r.entry&&r.entry.status==='approved')?'已直接入账':'已保存为草稿';
      if(nextMsg){ nextMsg.style.display=''; nextMsg.textContent=`本次已连续录入 ${continuousCount()} 笔，上一笔${savedText}；可继续录入。`; }
      return;
    }
    window._entryContinuousCount=0;
    closeModal();
    if(id && r.posting){ await afterEntryMutation(); }
    else render();
  } else {
    if(msg) msg.style.display='none';
    if(err) err.textContent=(r.error||'保存失败')+(r.errors?('：'+r.errors.join('；')):'');
  }
}
async function submitEntry(id){
  const r=await api('/api/entries/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
  alert(r.ok?'已提交，等待审批':(r.error||'提交失败')); render();
}
async function delEntry(id){
  if(!confirm('确定删除这条草稿？')) return;
  const r=await api('/api/entries/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
  alert(r.ok?'已删除':(r.error||'删除失败')); render();
}
async function pickUpload(e){
  const file=e.target.files[0]; if(!file) return;
  // 从文件名推断类型："银行流水_模板.xlsx" -> "银行流水"
  const kind=file.name.replace(/_模板.*$/,'');
  if(!myKinds().includes(kind)){ alert('文件类型「'+kind+'」不属于当前角色可录入范围'); e.target.value=''; return; }
  if(!confirm('将上传「'+file.name+'」导入'+kind+'，继续？')) { e.target.value=''; return; }
  const buf=await file.arrayBuffer();
  const bytes=new Uint8Array(buf); let bin='';
  for(let i=0;i<bytes.length;i++) bin+=String.fromCharCode(bytes[i]);
  const content_base64=btoa(bin);
  const box=document.getElementById('uploadBox');
  box.innerHTML='<div class="note blue">正在解析导入…</div>';
  const r=await api('/api/entries/upload',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind,filename:file.name,content_base64})});
  if(r.ok){
    const res=r.result;
    box.innerHTML=`<div class="note ok">导入完成：成功 <b>${res.created}</b> 条，失败 <b>${res.failed}</b> 条。${
      res.failed?('<br>失败行：'+res.errors.slice(0,5).map(x=>'第'+x.row+'行 '+x.errors.join('/')).join('；')):''}</div>`;
    render();
  } else { box.innerHTML='<div class="note">导入失败：'+esc(r.error||'')+'</div>'; }
  e.target.value='';
}
function showModal(html){
  let m=document.getElementById('entryModal');
  if(!m){ m=document.createElement('div'); m.id='entryModal'; m.className='modal-mask'; document.body.appendChild(m); }
  m.innerHTML='<div class="modal-box">'+html+'</div>'; m.classList.remove('hidden');
}
function closeModal(){ const m=document.getElementById('entryModal'); if(m) m.classList.add('hidden'); }

async function renderMyApprovals(main){
  const canReview=!!(me.permissions&&me.permissions.review_entry);
  const canApprove=!!(me.permissions&&(me.permissions.approve_close||me.permissions.approve_reopen||me.permissions.approve_rule_change||me.permissions.approve_payroll));
  const [metaRes, listRes]=await Promise.all([api('/api/entries/meta'),api('/api/entries')]);
  entryMeta=metaRes.kinds||{};
  window._entryList=listRes.entries||[];
  const reviewList=window._entryList.filter(e=>e.status==='submitted');
  const approveList=window._entryList.filter(e=>e.status==='confirmed');
  const renderList=(list,mode)=>{
    const rows=list.map(e=>{
      const v=e.values||{};
      const brief=v.date||v.pay_date||v.month||v.period||v.contract_id||v.project||v.project_name||v.name||'—';
      const amount=v.income||v.expense||v.amount||v.exec_amount||v.cost_amount||v.monthly_wage||'';
      const actions = mode==='review'&&canReview
        ? `<button class="btn sm primary" onclick="decideEntry('${ae(e.id)}','review','approve')">核对通过</button>
           <button class="btn sm" onclick="decideEntry('${ae(e.id)}','review','reject')">退回</button>`
        : mode==='approve'&&canApprove
        ? `<button class="btn sm primary" onclick="decideEntry('${ae(e.id)}','approve','approve')">批准入账</button>
           <button class="btn sm" onclick="decideEntry('${ae(e.id)}','approve','reject')">驳回</button>` : '—';
      return `<tr><td>${esc(brief)}</td><td>${esc(e.kind)}</td><td class="num">${amount?('¥'+fmt(amount)):'—'}</td>
        <td>${esc(e.submitted_by)}</td><td>${esc((e.submitted_at||e.created_at||'').slice(0,16).replace('T',' '))}</td>
        <td>${e.source||'手工录入'}</td><td>${actions}</td></tr>`;
    }).join('');
    return `<div class="table-wrap"><table><thead><tr><th>摘要</th><th>类型</th><th>金额</th><th>提交人</th><th>提交时间</th><th>来源</th><th>操作</th></tr></thead>
      <tbody>${rows||'<tr><td colspan="7">暂无</td></tr>'}</tbody></table></div>`;
  };
  const postedList=window._entryList.filter(e=>e.posted).slice(0,12);
  const postedRows=postedList.map(e=>{
    const v=e.values||{};
    const brief=v.date||v.pay_date||v.month||v.period||v.contract_id||v.project||v.project_name||v.name||'—';
    return `<tr><td>${esc(brief)}</td><td>${esc(e.kind)}</td><td>${esc(e.period||'—')}</td>
      <td>${esc(e.confirmed_by||'—')}</td><td>${esc(e.approved_by||'—')}</td>
      <td>${esc((e.posted_at||'').replace('T',' '))}</td></tr>`;
  }).join('');
  main.innerHTML=`
    <div class="note ok"><b>待我审批</b> · 核对与批准分离：会计核对录入内容，独立批准人最终批准入账。通过后自动过账到报表，不能处理自己提交的单据。</div>
    <div class="panel"><h3>待核对（${reviewList.length}）</h3>${renderList(reviewList,'review')}</div>
    <div class="panel"><h3>待批准（${approveList.length}）</h3>${renderList(approveList,'approve')}</div>
    <div class="panel"><h3>已过账（最近 ${postedList.length} 笔）${canReview||canApprove?' <button class="btn sm" onclick="postPending()">补跑过账</button>':''}</h3>
      <div class="table-wrap"><table><thead><tr><th>摘要</th><th>类型</th><th>归属期间</th><th>核对人</th><th>批准人</th><th>过账时间</th></tr></thead>
      <tbody>${postedRows||'<tr><td colspan="6">暂无已过账单据</td></tr>'}</tbody></table></div></div>`;
}
async function decideEntry(id, kind, decision){
  const url=kind==='review'?'/api/entries/review':'/api/entries/approve';
  const r=await api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,decision})});
  const msg=r.ok?(decision==='approve'?'已通过，数据已联动报表':'已退回'):(r.error||'操作失败');
  alert(msg); render();
}
async function postPending(){
  const r=await api('/api/entries/post',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  alert(r.ok?`补跑完成，本次过账 ${r.result?.posted_count||0} 笔`:(r.error||'过账失败')); render();
}

/* 全系统通用：所有表格的「姓名」列统一不换行、显示全名（含离职标注）。
   用 MutationObserver 监听主区域 DOM 变化，静态表、动态表、报表预览、工资表、数据录入网格一并覆盖。 */
function applyNameColStyle(){
  document.querySelectorAll('#main table').forEach(tbl=>{
    const nameTh=Array.from(tbl.querySelectorAll('thead th'))
      .find(th=>(th.textContent||'').trim()==='姓名');
    if(!nameTh) return;
    const key=nameTh.getAttribute('data-k');
    if(key){
      // 数据录入网格：分组表头 + 行号列会让 cellIndex 错位，用 data-k 精确定位整列
      tbl.querySelectorAll('[data-k="'+key+'"]').forEach(el=>{
        if(!el.classList.contains('name-col')) el.classList.add('name-col');
      });
    }else{
      const idx=nameTh.cellIndex;
      tbl.querySelectorAll('tr').forEach(tr=>{
        const cell=tr.cells[idx];
        if(cell && !cell.classList.contains('name-col')) cell.classList.add('name-col');
      });
    }
  });
}
function watchNameColumns(){
  const main=document.getElementById('main');
  if(!main || main._nameColWatched) return;
  main._nameColWatched=true;
  const obs=new MutationObserver(()=>applyNameColStyle());
  obs.observe(main,{childList:true,subtree:true});
  applyNameColStyle();
}

watchNameColumns();
init().catch(e=>{document.body.innerHTML='<div style="padding:40px">加载失败：'+esc(e.message)+'</div>';});
