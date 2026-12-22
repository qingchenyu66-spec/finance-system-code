-- 艾迪亚财务与经营系统 · P1 数据底座
-- 金额统一 numeric(18,2)，期间统一 date，所有表带 source_ref 便于回溯到 Excel 行

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS sys_user (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username text UNIQUE NOT NULL,
  display_name text NOT NULL,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('cashier','accountant','media','ceo','vice_president','admin')),
  data_scope jsonb DEFAULT '{}'::jsonb,
  active boolean DEFAULT true,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_log (
  id bigserial PRIMARY KEY,
  actor text NOT NULL,
  action text NOT NULL,
  table_name text,
  record_id text,
  before_value jsonb,
  after_value jsonb,
  source_ref text,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS period_close (
  period date PRIMARY KEY,
  attendance_locked boolean DEFAULT false,
  project_exec_locked boolean DEFAULT false,
  commission_locked boolean DEFAULT false,
  salary_locked boolean DEFAULT false,
  finance_closed boolean DEFAULT false,
  closed_by text,
  closed_at timestamptz
);

CREATE TABLE IF NOT EXISTS org_dept (
  id text PRIMARY KEY,
  name text NOT NULL,
  biz_line text CHECK (biz_line IN ('outdoor','online','ai','hq')),
  parent_id text
);

CREATE TABLE IF NOT EXISTS org_employee (
  id text PRIMARY KEY,
  name text NOT NULL,
  archive_no text,
  dept_id text REFERENCES org_dept(id),
  entry_date date,
  social_work_years numeric(4,2) DEFAULT 0,
  dingtalk_userid text,
  base_salary numeric(18,2) DEFAULT 0,
  social_base numeric(18,2) DEFAULT 0,
  fund_base numeric(18,2) DEFAULT 0,
  active boolean DEFAULT true,
  source_ref text
);

CREATE TABLE IF NOT EXISTS crm_approval (
  crm_id text PRIMARY KEY,
  approval_type text NOT NULL CHECK (approval_type IN ('sales_contract','media_contract','media_payment','expense','invoice')),
  applicant text,
  customer_name text,
  project_name text,
  amount numeric(18,2),
  paid_amount numeric(18,2),
  due_date date,
  status text,
  approved_at timestamptz,
  raw_payload jsonb,
  draft_status text DEFAULT 'pending' CHECK (draft_status IN ('pending','confirmed','rejected')),
  source_ref text,
  synced_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS crm_sync_log (
  id bigserial PRIMARY KEY,
  batch_id text NOT NULL,
  mode text NOT NULL,
  started_at timestamptz,
  finished_at timestamptz,
  inserted int DEFAULT 0,
  updated int DEFAULT 0,
  exceptions int DEFAULT 0,
  note text
);

CREATE TABLE IF NOT EXISTS crm_lead (
  lead_id text PRIMARY KEY,
  source text,
  owner text,
  status text,
  assigned_at date,
  source_ref text
);

CREATE TABLE IF NOT EXISTS contract (
  id text PRIMARY KEY,
  project_status text,
  accounting_type text,
  contract_received_month text,
  exec_month date,
  completed_month date,
  company text,
  project_name text NOT NULL,
  contract_type text,
  is_new_client text,
  region text,
  sales text,
  media text,
  payee text,
  total_amount numeric(18,2) DEFAULT 0,
  receivable numeric(18,2) DEFAULT 0,
  receivable_due date,
  received numeric(18,2) DEFAULT 0,
  received_month date,
  cost_vendor text,
  cost_total numeric(18,2) DEFAULT 0,
  cost_paid numeric(18,2) DEFAULT 0,
  cost_due date,
  unsettled numeric(18,2) DEFAULT 0,
  gross_profit numeric(18,2),
  overdue_flag text,
  source_ref text
);
CREATE INDEX IF NOT EXISTS idx_contract_sales ON contract(sales);
CREATE INDEX IF NOT EXISTS idx_contract_exec_month ON contract(exec_month);

CREATE TABLE IF NOT EXISTS ledger_entry (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  bank_account text,
  counterparty text,
  summary text,
  subject text,
  form text,
  company text,
  dept_category text,
  income numeric(18,2) DEFAULT 0,
  expense numeric(18,2) DEFAULT 0,
  source_ref text
);
CREATE INDEX IF NOT EXISTS idx_ledger_period ON ledger_entry(period);

CREATE TABLE IF NOT EXISTS invoice (
  id bigserial PRIMARY KEY,
  company text,
  invoice_type text,
  content text,
  amount numeric(18,2),
  contract_id text REFERENCES contract(id),
  source_ref text
);

CREATE TABLE IF NOT EXISTS expense_claim (
  id bigserial PRIMARY KEY,
  applicant text,
  amount numeric(18,2),
  voucher_no text,
  project_name text,
  cost_vendor text,
  status text,
  source_ref text
);

CREATE TABLE IF NOT EXISTS att_raw (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  name text NOT NULL,
  dingtalk_userid text,
  dept text,
  attendance_days numeric(6,2),
  late_times int DEFAULT 0,
  late_minutes int DEFAULT 0,
  severe_late_times int DEFAULT 0,
  early_leave_times int DEFAULT 0,
  missing_morning int DEFAULT 0,
  missing_evening int DEFAULT 0,
  absent_days numeric(6,2) DEFAULT 0,
  business_trip_days numeric(6,2) DEFAULT 0,
  personal_leave numeric(6,2) DEFAULT 0,
  sick_leave numeric(6,2) DEFAULT 0,
  annual_leave numeric(6,2) DEFAULT 0,
  overtime_workday numeric(6,2) DEFAULT 0,
  overtime_weekend numeric(6,2) DEFAULT 0,
  overtime_holiday numeric(6,2) DEFAULT 0,
  source_ref text
);

CREATE TABLE IF NOT EXISTS weekly_report (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  week_no int NOT NULL,
  name text NOT NULL,
  submitted boolean DEFAULT false,
  late_days int DEFAULT 0,
  penalty numeric(18,2) DEFAULT 0,
  source_ref text
);

CREATE TABLE IF NOT EXISTS att_adjustment (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  name text NOT NULL,
  item text NOT NULL,
  original_value text,
  adjusted_value text,
  reason text,
  evidence_path text,
  approver text,
  created_by text NOT NULL,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS att_result (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  name text NOT NULL,
  required_days numeric(6,2),
  actual_days numeric(6,2),
  late_deduction numeric(18,2) DEFAULT 0,
  absent_deduction numeric(18,2) DEFAULT 0,
  personal_deduction numeric(18,2) DEFAULT 0,
  sick_deduction numeric(18,2) DEFAULT 0,
  missing_deduction numeric(18,2) DEFAULT 0,
  out_punch_deduction numeric(18,2) DEFAULT 0,
  weekly_penalty numeric(18,2) DEFAULT 0,
  performance_reduction numeric(18,2) DEFAULT 0,
  full_attendance_bonus numeric(18,2) DEFAULT 0,
  annual_leave_days numeric(6,2) DEFAULT 0,
  is_full_attendance boolean DEFAULT false,
  rule_version text NOT NULL,
  source_ref text,
  UNIQUE (period, name, rule_version)
);

CREATE TABLE IF NOT EXISTS project_exec (
  id bigserial PRIMARY KEY,
  period date,
  biz_line text CHECK (biz_line IN ('outdoor','ai','online')),
  crm_project_name text,
  project_name text,
  sales text,
  media text,
  company text,
  city text,
  media_form text,
  contract_publish_date date,
  actual_publish_date date,
  exec_status text,
  keywords text,
  service_start date,
  service_end date,
  completed boolean DEFAULT false,
  source_ref text
);

CREATE TABLE IF NOT EXISTS ai_service_alloc (
  id bigserial PRIMARY KEY,
  contract_id text REFERENCES contract(id),
  project_name text,
  sales text,
  signed_amount numeric(18,2),
  service_months int,
  start_month date,
  monthly_amount numeric(18,2),
  period date,
  source_ref text
);

CREATE TABLE IF NOT EXISTS online_frame (
  id bigserial PRIMARY KEY,
  project_name text,
  signed_amount numeric(18,2),
  period date,
  monthly_revenue numeric(18,2),
  monthly_media_cost numeric(18,2),
  source_ref text
);

CREATE TABLE IF NOT EXISTS promo_monthly (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  biz_line text,
  category text,
  amount numeric(18,2),
  reported_by text,
  source_ref text
);

CREATE TABLE IF NOT EXISTS commission_rule (
  rule_key text PRIMARY KEY,
  version text NOT NULL,
  effective_from date NOT NULL,
  effective_to date,
  biz_line text,
  payload jsonb NOT NULL,
  interim boolean DEFAULT false,
  source_ref text
);

CREATE TABLE IF NOT EXISTS commission_calc (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  sales text NOT NULL,
  biz_line text NOT NULL,
  contract_amount numeric(18,2),
  cost_amount numeric(18,2),
  calc_amount numeric(18,2),
  base_rate numeric(8,4),
  tier2_add_rate numeric(8,4),
  tier3_rate numeric(8,4),
  performance_due numeric(18,2),
  commission_due numeric(18,2),
  overdue_reduction numeric(18,2) DEFAULT 0,
  rule_version text NOT NULL,
  source_ref text,
  UNIQUE (period, sales, biz_line, rule_version)
);

CREATE TABLE IF NOT EXISTS salary_slip (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  employee_id text REFERENCES org_employee(id),
  base_salary numeric(18,2),
  performance numeric(18,2),
  commission numeric(18,2),
  bonus numeric(18,2),
  attendance_deduction numeric(18,2),
  performance_reduction numeric(18,2),
  full_attendance_bonus numeric(18,2),
  social_insurance numeric(18,2),
  housing_fund numeric(18,2),
  individual_tax numeric(18,2),
  net_pay numeric(18,2),
  confirm_status text DEFAULT 'draft',
  rule_version text NOT NULL,
  UNIQUE (period, employee_id, rule_version)
);

CREATE TABLE IF NOT EXISTS cost_alloc (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  subject text NOT NULL,
  biz_line text NOT NULL,
  amount numeric(18,2),
  basis text,
  source_ref text
);

CREATE TABLE IF NOT EXISTS report_snapshot (
  id bigserial PRIMARY KEY,
  period date NOT NULL,
  report_type text NOT NULL,
  basis text NOT NULL,
  payload jsonb NOT NULL,
  created_by text,
  created_at timestamptz DEFAULT now()
);
