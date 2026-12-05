-- 跨集说话人身份：每个「集内角色标签」的声纹质心（2026-12-05）。
-- 背景：角色A/B 是每集按说话时长重排的簇编号，不是跨集固定的人
-- （《莞城那条街》第1集角色A=洗头房老板、第9集角色A=石头、第12集=小伙子）。
-- 想给角色填真名，必须先知道「哪些集里的哪些标签是同一个人」——这就是这张表。
CREATE TABLE IF NOT EXISTS speaker_clusters (
  episode_id   TEXT NOT NULL,
  project_id   TEXT NOT NULL,
  label        TEXT NOT NULL,          -- 集内标签：角色A/角色B…
  centroid     BLOB NOT NULL,          -- float32 声纹质心（已归一化）
  seconds      REAL NOT NULL,          -- 该角色本集说话时长：对齐时做权重
  seg_count    INTEGER NOT NULL,
  updated_at   INTEGER NOT NULL,
  PRIMARY KEY (episode_id, label)
);

CREATE INDEX IF NOT EXISTS idx_speaker_clusters_project
  ON speaker_clusters(project_id, episode_id);
