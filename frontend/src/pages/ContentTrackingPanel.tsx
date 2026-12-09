import { useCallback, useEffect, useState } from 'react'
import { apiFetch, ApiError } from '../lib/api'
import type { AdminEntityOut, AdminSourceOut, CandidateOut } from '../types'

export default function ContentTrackingPanel() {
  const [entities, setEntities] = useState<AdminEntityOut[]>([])
  const [sources, setSources] = useState<AdminSourceOut[]>([])
  const [candidates, setCandidates] = useState<CandidateOut[]>([])
  const [entityForm, setEntityForm] = useState({ name: '', type: 'tool', aliases: '', official_homepage: '', github_repo: '', rule_type: 'github_repo', rule_value: '' })
  const [sourceForm, setSourceForm] = useState({ name: '', adapter_type: 'rss', url: '', source_tier: 'official', default_primary_type: 'other' })
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const load = useCallback(async () => {
    try {
      const [entityRows, sourceRows, candidateRows] = await Promise.all([
        apiFetch<AdminEntityOut[]>('/admin/entities'),
        apiFetch<AdminSourceOut[]>('/admin/sources'),
        apiFetch<CandidateOut[]>('/admin/discovery-candidates'),
      ])
      setEntities(entityRows)
      setSources(sourceRows)
      setCandidates(candidateRows)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载内容管理数据失败')
    }
  }, [])
  useEffect(() => { void load() }, [load])

  const run = async (action: () => Promise<unknown>, success: string) => {
    setError('')
    setMessage('')
    try {
      await action()
      setMessage(success)
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    }
  }

  const createEntity = () => run(async () => {
    const rules = entityForm.rule_value ? [{ rule_type: entityForm.rule_type, rule_value: entityForm.rule_value, poll_interval_seconds: 1800, daily_search_budget: 10, priority: 100 }] : []
    await apiFetch('/admin/entities', { method: 'POST', body: { ...entityForm, aliases: entityForm.aliases.split(',').map((value) => value.trim()).filter(Boolean), watch_rules: rules } })
    setEntityForm({ name: '', type: 'tool', aliases: '', official_homepage: '', github_repo: '', rule_type: 'github_repo', rule_value: '' })
  }, '实体已新增，后续调度将使用数据库规则')

  const createSource = () => run(async () => {
    await apiFetch('/admin/sources', { method: 'POST', body: { ...sourceForm, poll_interval_seconds: 1800, enabled: true, config: {} } })
    setSourceForm({ name: '', adapter_type: 'rss', url: '', source_tier: 'official', default_primary_type: 'other' })
  }, '信源已新增')

  return (
    <>
      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}
      <div className="card">
        <h2 className="card-title">候选审核</h2>
        <p className="page-desc">自动发现只进入候选池。通过、合并或拒绝均需管理员明确操作。</p>
        {candidates.filter((row) => row.status === 'pending').map((candidate) => (
          <div className="discovery-row" key={candidate.id}>
            <div><strong>{candidate.name}</strong> <span className="badge">{candidate.candidate_type}</span><div className="item-meta">置信度 {candidate.confidence.toFixed(2)} · 热度 {candidate.heat_score.toFixed(2)} · {candidate.evidence_links.length} 条证据</div>{candidate.github_repo && <a href={candidate.github_repo} target="_blank" rel="noreferrer noopener">{candidate.github_repo}</a>}</div>
            <div className="item-actions"><button onClick={() => void run(() => apiFetch(`/admin/discovery-candidates/${candidate.id}/review`, { method: 'POST', body: { action: 'approve' } }), '候选已转为全局实体')}>通过</button><button onClick={() => void run(() => apiFetch(`/admin/discovery-candidates/${candidate.id}/review`, { method: 'POST', body: { action: 'reject' } }), '候选已拒绝')}>拒绝</button><button onClick={() => {
              const target = window.prompt('输入要合并到的目标实体 ID')
              if (target) void run(() => apiFetch(`/admin/discovery-candidates/${candidate.id}/review`, { method: 'POST', body: { action: 'merge', target_entity_id: Number(target) } }), '候选已合并')
            }}>合并</button></div>
          </div>
        ))}
      </div>

      <div className="card">
        <h2 className="card-title">新增全局实体</h2>
        <div className="form-grid two-columns">
          <div className="field"><label htmlFor="entity-name">规范名称</label><input id="entity-name" value={entityForm.name} onChange={(e) => setEntityForm({ ...entityForm, name: e.target.value })} /></div>
          <div className="field"><label htmlFor="entity-type">类型</label><select id="entity-type" value={entityForm.type} onChange={(e) => setEntityForm({ ...entityForm, type: e.target.value })}>{['company', 'model', 'agent', 'tool', 'workflow', 'framework', 'project', 'paper', 'concept', 'other'].map((value) => <option key={value}>{value}</option>)}</select></div>
          <div className="field"><label htmlFor="entity-aliases">别名（逗号分隔）</label><input id="entity-aliases" value={entityForm.aliases} onChange={(e) => setEntityForm({ ...entityForm, aliases: e.target.value })} /></div>
          <div className="field"><label htmlFor="entity-home">官方主页</label><input id="entity-home" value={entityForm.official_homepage} onChange={(e) => setEntityForm({ ...entityForm, official_homepage: e.target.value })} /></div>
          <div className="field"><label htmlFor="entity-repo">GitHub 仓库</label><input id="entity-repo" value={entityForm.github_repo} onChange={(e) => setEntityForm({ ...entityForm, github_repo: e.target.value })} /></div>
          <div className="field"><label htmlFor="rule-value">追踪规则值</label><div className="secret-input"><select value={entityForm.rule_type} onChange={(e) => setEntityForm({ ...entityForm, rule_type: e.target.value })}>{['github_repo', 'rss', 'official_page', 'search_query', 'keyword'].map((value) => <option key={value}>{value}</option>)}</select><input id="rule-value" placeholder="owner/repo、RSS 或搜索词" value={entityForm.rule_value} onChange={(e) => setEntityForm({ ...entityForm, rule_value: e.target.value })} /></div></div>
        </div>
        <button className="primary" disabled={!entityForm.name} onClick={() => void createEntity()}>新增实体</button>
      </div>
      <div className="card">
        <h2 className="card-title">实体与追踪规则</h2>
        <div className="table-scroll"><table className="table"><thead><tr><th>ID / 名称</th><th>类型</th><th>状态</th><th>规则</th><th>操作</th></tr></thead><tbody>{entities.map((entity) => <tr key={entity.id}><td>{entity.id} · {entity.name}<div className="item-meta">{(entity.aliases || []).join(', ')}</div></td><td>{entity.type}</td><td>{entity.status}</td><td>{entity.watch_rules.map((rule) => <div key={rule.id}>{rule.rule_type}: {rule.rule_value}<div className="error-text">{rule.last_error}</div></div>)}</td><td><div className="item-actions"><button onClick={() => void run(() => apiFetch(`/admin/entities/${entity.id}`, { method: 'PATCH', body: { status: entity.status === 'paused' ? 'active' : 'paused' } }), '实体状态已更新')}>{entity.status === 'paused' ? '启用' : '停用'}</button><button onClick={() => {
          const target = window.prompt('输入合并目标实体 ID')
          if (target) void run(() => apiFetch(`/admin/entities/${entity.id}/merge`, { method: 'POST', body: { target_id: Number(target) } }), '实体已合并并保留资讯关联')
        }}>合并</button></div></td></tr>)}</tbody></table></div>
      </div>

      <div className="card">
        <h2 className="card-title">新增信源</h2>
        <div className="form-grid two-columns"><div className="field"><label htmlFor="source-name">名称</label><input id="source-name" value={sourceForm.name} onChange={(e) => setSourceForm({ ...sourceForm, name: e.target.value })} /></div><div className="field"><label htmlFor="source-url">URL / 搜索词</label><input id="source-url" value={sourceForm.url} onChange={(e) => setSourceForm({ ...sourceForm, url: e.target.value })} /></div><div className="field"><label htmlFor="source-adapter">适配器</label><select id="source-adapter" value={sourceForm.adapter_type} onChange={(e) => setSourceForm({ ...sourceForm, adapter_type: e.target.value })}>{['rss', 'github_repo', 'official_page', 'search_query'].map((value) => <option key={value}>{value}</option>)}</select></div><div className="field"><label htmlFor="source-type">默认内容类型</label><select id="source-type" value={sourceForm.default_primary_type} onChange={(e) => setSourceForm({ ...sourceForm, default_primary_type: e.target.value })}>{['other', 'model', 'agent_tool', 'workflow', 'framework', 'project', 'research', 'infra', 'industry'].map((value) => <option key={value}>{value}</option>)}</select></div></div>
        <button className="primary" disabled={!sourceForm.name || !sourceForm.url} onClick={() => void createSource()}>新增信源</button>
      </div>
      <div className="card"><h2 className="card-title">信源与同步健康</h2>{sources.map((source) => <div className="model-config-row" key={source.id}><div><strong>{source.name}</strong> <span className="badge">{source.adapter_type}</span><div className="item-meta">{source.url}</div><div className="item-meta">状态 {source.last_sync_status} · 最近采集 {source.last_item_count} 条 · {source.last_success_at ?? '尚未成功'}</div>{source.last_error && <div className="error-text">{source.last_error}</div>}</div><div className="item-actions"><button onClick={() => void run(() => apiFetch(`/admin/sources/${source.id}`, { method: 'PATCH', body: { enabled: !source.enabled } }), '信源状态已更新')}>{source.enabled ? '停用' : '启用'}</button><button onClick={() => void run(() => apiFetch(`/admin/sources/${source.id}/sync`, { method: 'POST' }), '手动补搜已结束，请查看同步状态')}>手动补搜</button></div></div>)}</div>
    </>
  )
}
