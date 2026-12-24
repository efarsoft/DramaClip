-- 项目级无人值守自动链：从导入后自动分析到规划、导出、渲染守望的持久编排状态。
-- 一条链对应一个项目的一次自动运行；阶段游标、关联作业/批次、累计计数与挂起原因
-- 都落库，sidecar 重启后由对账器据此重入，而不是依赖前端轮询或内存回调。
-- paused / waiting_human 仍占用项目（保留游标与批次关联），只有终态释放唯一占用。
CREATE TABLE IF NOT EXISTS production_chains (
  id               TEXT PRIMARY KEY,
  project_id       TEXT NOT NULL,
  trigger_source   TEXT NOT NULL DEFAULT 'manual', -- import | manual | gateway
  status           TEXT NOT NULL DEFAULT 'enrolled',
  stage            TEXT NOT NULL DEFAULT '',       -- analyzing|planning|exporting|rendering
  settings_json    TEXT NOT NULL DEFAULT '{}',     -- 本次预算/模式/证据等设置快照
  scope_json       TEXT NOT NULL DEFAULT '{}',     -- 分析范围、取材集、滚动窗口等
  plan_batch_id    TEXT,                           -- narration 作业 id 即规划批次 id
  export_batch_id  TEXT,                           -- 导出聚合批次（默认复用规划批次）
  totals_json      TEXT NOT NULL DEFAULT '{}',     -- submitted/deduped/skipped/rejected/failed
  waiting_json     TEXT NOT NULL DEFAULT '[]',     -- 挂起原因 [{reason_code,message,...}]
  stop_reason      TEXT,
  version          INTEGER NOT NULL DEFAULT 0,     -- 乐观锁 CAS
  created_at       INTEGER NOT NULL,
  updated_at       INTEGER NOT NULL,
  finished_at      INTEGER
);

CREATE INDEX IF NOT EXISTS idx_production_chains_project
  ON production_chains(project_id, created_at DESC);

-- 同一项目至多一条未终结链（含暂停与待人工处理）；终态行不占唯一索引，允许结束后新开。
CREATE UNIQUE INDEX IF NOT EXISTS idx_production_chains_one_active
  ON production_chains(project_id)
  WHERE status NOT IN ('done', 'failed_fatal', 'cancelled');
