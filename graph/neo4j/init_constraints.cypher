// 图谱初始化：唯一约束与索引（graph/neo4j/init_constraints.cypher）
// 执行方式：load_candidates.py 首次运行时自动执行；或在 neo4j-browser 手动执行
CREATE CONSTRAINT doc_id IF NOT EXISTS FOR (d:GuidelineDocument) REQUIRE d.doc_id IS UNIQUE;
CREATE CONSTRAINT frag_id IF NOT EXISTS FOR (f:EvidenceFragment) REQUIRE f.frag_id IS UNIQUE;
// chunk_id 非唯一：一个 TextChunk 可产出多条证据片段；仅建索引加速定位查询
CREATE INDEX frag_chunk IF NOT EXISTS FOR (f:EvidenceFragment) ON (f.chunk_id);
// 领域节点按 类标签 + name 查重（各类标签分别建索引）
CREATE INDEX rec_name IF NOT EXISTS FOR (r:Recommendation) ON (r.name);
CREATE INDEX act_name IF NOT EXISTS FOR (m:ManagementAction) ON (m.name);
CREATE INDEX ind_name IF NOT EXISTS FOR (h:HealthIndicator) ON (h.name);
CREATE INDEX org_name IF NOT EXISTS FOR (o:OrgRequirement) ON (o.name);
CREATE INDEX pop_name IF NOT EXISTS FOR (p:Population) ON (p.name);
CREATE INDEX bf_name IF NOT EXISTS FOR (b:BehaviorFactor) ON (b.name);
CREATE INDEX cc_name IF NOT EXISTS FOR (c:ChronicCondition) ON (c.name);
// 全局图版本标记
MERGE (gv:GraphVersion {graph_version: 'gv0-dev'})
  ON CREATE SET gv.created_at = toString(datetime()), gv.mode = 'dev_demo_auto_pass'
