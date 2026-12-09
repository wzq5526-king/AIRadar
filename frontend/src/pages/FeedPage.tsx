import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import { feedSearchParams, parseFeedFilters } from '../lib/feedQuery'
import type { FeedFilters } from '../lib/feedQuery'
import { useQuota } from '../lib/session'
import type { CandidateOut, ItemListOut } from '../types'

const TIER_LABEL: Record<string, string> = { official: '官方', verified: '已验证', community: '社区', media: '媒体', unknown: '未知' }
const TYPE_LABEL: Record<string, string> = {
  model: '模型', agent_tool: 'Agent / 工具', workflow: '工作流', framework: '框架', project: '实用项目',
  research: '论文研究', infra: '基础设施', industry: '产业', other: '其他',
}
const EVENT_LABEL: Record<string, string> = { release: '发布', update: '更新', tutorial: '教程', analysis: '分析', discussion: '讨论', other: '其他' }
const CHANNELS = [
  ['follow', '关注'], ['model_release', '模型发布'], ['agent', 'Agent / 工具'], ['workflow', '工作流 / 项目'],
  ['research', '论文研究'], ['all', '全部'], ['discovery', '新发现'],
]

export default function FeedPage() {
  const quota = useQuota()
  const [searchParams, setSearchParams] = useSearchParams()
  const filters = useMemo(() => parseFeedFilters(searchParams), [searchParams])
  const [keywordInput, setKeywordInput] = useState(filters.keyword)
  const [data, setData] = useState<ItemListOut | null>(null)
  const [candidates, setCandidates] = useState<CandidateOut[]>([])
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(false)

  const updateFilters = useCallback((patch: Partial<FeedFilters>) => {
    const next = { ...filters, page: 1, ...patch }
    setSearchParams(feedSearchParams(next), { replace: false })
  }, [filters, setSearchParams])

  useEffect(() => setKeywordInput(filters.keyword), [filters.keyword])
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (keywordInput !== filters.keyword) updateFilters({ keyword: keywordInput })
    }, 350)
    return () => window.clearTimeout(timer)
  }, [keywordInput, filters.keyword, updateFilters])

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      setLoading(true)
      setError('')
      try {
        if (filters.channel === 'discovery') {
          const payload = await apiFetch<CandidateOut[]>('/discovery-candidates')
          if (!cancelled) setCandidates(payload)
          return
        }
        const params = feedSearchParams(filters)
        params.set('page', String(filters.page))
        params.set('page_size', '20')
        const payload = await apiFetch<ItemListOut>(`/items?${params.toString()}`)
        if (!cancelled) setData(payload)
      } catch (err) {
        if (!cancelled) setError(err instanceof ApiError ? err.message : '加载失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => { cancelled = true }
  }, [filters])

  const saveDefaults = async () => {
    setMessage('')
    try {
      await apiFetch('/me/feed-preferences', {
        method: 'PUT',
        body: { filters: { ...filters, page: 1 }, content_types: filters.primary_type ? [filters.primary_type] : [] },
      })
      setMessage('已保存为个人默认筛选')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存失败')
    }
  }

  const reviewCandidate = async (candidate: CandidateOut, action: 'follow' | 'ignore') => {
    try {
      await apiFetch(`/discovery-candidates/${candidate.id}/${action}`, { method: 'POST' })
      setCandidates((rows) => rows.filter((row) => row.id !== candidate.id))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    }
  }

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <>
      <div className="page-heading-row">
        <div>
          <h1 className="page-title">实用资讯</h1>
          <p className="page-desc">优先发现模型发布、Agent 工具、工作流和实用项目；论文独立保留。</p>
        </div>
        <Link className="button-link" to="/subscriptions">我的关注</Link>
      </div>

      {quota && !quota.unlimited && (
        <div className="quota-row">
          <div className="quota-chip">今日学习卡 <strong>{quota.learning_card.used}</strong> / {quota.learning_card.limit}</div>
          <div className="quota-chip">今日深研 <strong>{quota.research.used}</strong> / {quota.research.limit}</div>
          <div className="quota-chip">全站深研 <strong>{quota.global_research.used}</strong> / {quota.global_research.limit}</div>
        </div>
      )}

      <div className="channel-tabs" role="tablist" aria-label="资讯频道">
        {CHANNELS.map(([value, label]) => (
          <button key={value} className={filters.channel === value ? 'active' : ''} onClick={() => updateFilters({ channel: value })}>
            {label}
          </button>
        ))}
      </div>

      {filters.channel !== 'discovery' && (
        <div className="filter-panel">
          <div className="toolbar">
            <input aria-label="搜索标题或摘要" placeholder="搜索标题或摘要" value={keywordInput} onChange={(e) => setKeywordInput(e.target.value)} />
            <select aria-label="内容类型" value={filters.primary_type} onChange={(e) => updateFilters({ primary_type: e.target.value })}>
              <option value="">全部类型</option>
              {Object.entries(TYPE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <select aria-label="事件类型" value={filters.event_type} onChange={(e) => updateFilters({ event_type: e.target.value })}>
              <option value="">全部事件</option>
              {Object.entries(EVENT_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <select aria-label="时间范围" value={filters.time_range} onChange={(e) => updateFilters({ time_range: e.target.value })}>
              <option value="24h">24 小时</option><option value="7d">7 天</option><option value="30d">30 天</option><option value="all">全部时间</option>
            </select>
            <select aria-label="排序方式" value={filters.sort} onChange={(e) => updateFilters({ sort: e.target.value })}>
              <option value="latest">最新</option><option value="recommended">推荐</option>
            </select>
          </div>
          <div className="toolbar filter-actions">
            <select aria-label="来源级别" value={filters.source_tier} onChange={(e) => updateFilters({ source_tier: e.target.value })}>
              <option value="">全部来源级别</option>{Object.entries(TIER_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <button onClick={() => updateFilters({ channel: 'all', primary_type: '', event_type: '', time_range: 'all', sort: 'latest', keyword: '', source: '', source_tier: '' })}>清空筛选</button>
            <button onClick={() => void saveDefaults()}>保存为默认</button>
            {loading && <span className="loading-text">加载中…</span>}
          </div>
        </div>
      )}

      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}

      {filters.channel === 'discovery' ? (
        <div className="card">
          <h2 className="card-title">候选实体与证据</h2>
          <p className="page-desc">候选尚未成为全局可信实体；关注或忽略只影响你的个人视图。</p>
          {candidates.length === 0 && !loading && <p className="loading-text">暂无待发现候选。</p>}
          {candidates.map((candidate) => (
            <div className="discovery-row" key={candidate.id}>
              <div>
                <strong>{candidate.name}</strong> <span className="badge">{TYPE_LABEL[candidate.candidate_type] ?? candidate.candidate_type}</span>
                <div className="item-meta">热度 {candidate.heat_score.toFixed(2)} · {candidate.related_item_count} 条资讯 · {candidate.independent_source_count} 个独立信源</div>
                <div className="item-summary">{Array.isArray(candidate.heat_signals.reasons) ? (candidate.heat_signals.reasons as string[]).join(' · ') : '规则候选发现'}</div>
                <div className="item-actions">
                  {candidate.evidence_links.map((url) => <a key={url} href={url} target="_blank" rel="noreferrer noopener">查看证据 ↗</a>)}
                </div>
              </div>
              <div className="item-actions"><button onClick={() => void reviewCandidate(candidate, 'follow')}>关注</button><button onClick={() => void reviewCandidate(candidate, 'ignore')}>忽略</button></div>
            </div>
          ))}
        </div>
      ) : (
        <div className="card">
          {data && data.items.length === 0 && !loading && <p className="loading-text">当前筛选下暂无资讯，可尝试放宽时间或类型条件。</p>}
          {data?.items.map((item) => (
            <article className="item-row" key={item.id}>
              <div className="item-title">
                <Link to={`/items/${item.id}`} state={{ from: `/feed?${searchParams.toString()}` }}>{item.title_zh ?? item.title}</Link>
                {item.title_zh && <p className="item-title-origin">{item.title}</p>}
              </div>
              <div className="item-meta">
                <span className={`badge ${item.source_tier}`}>{TIER_LABEL[item.source_tier] ?? item.source_tier}</span>
                <span className={`badge cat-${item.primary_type}`}>{TYPE_LABEL[item.primary_type] ?? item.primary_type}</span>
                <span className="badge">{EVENT_LABEL[item.event_type] ?? item.event_type}</span>
                {item.entity_names.map((name) => <span className="badge verified" key={name}>{name}</span>)}
                <span>{item.source}</span>
                <span>版本 {item.version ?? '未知'}</span>
                <span>{item.time_basis === 'published' ? '发布' : '收录'} {(item.published_at ?? item.collected_at ?? '').slice(0, 10)}</span>
                {item.official_mirror && <span>官方内容·镜像获取</span>}
              </div>
              {item.summary && <p className="item-summary">{item.summary}</p>}
              <div className="item-actions">
                <Link to={`/items/${item.id}`} state={{ from: `/feed?${searchParams.toString()}` }}>快速学习</Link><Link to={`/items/${item.id}#research`} state={{ from: `/feed?${searchParams.toString()}` }}>深度研究</Link>
                <a href={item.url} target="_blank" rel="noreferrer noopener">查看原文 ↗</a>
                <span>推荐分 {item.recommendation_score.toFixed(2)}</span>
              </div>
            </article>
          ))}
          {data && data.total > data.page_size && (
            <div className="toolbar pagination">
              <button disabled={filters.page <= 1} onClick={() => updateFilters({ page: filters.page - 1 })}>上一页</button>
              <span className="loading-text">第 {filters.page} / {totalPages} 页 · 共 {data.total} 条</span>
              <button disabled={filters.page >= totalPages} onClick={() => updateFilters({ page: filters.page + 1 })}>下一页</button>
            </div>
          )}
        </div>
      )}
    </>
  )
}
