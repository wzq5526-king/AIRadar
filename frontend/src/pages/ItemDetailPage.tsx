import { useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import MarkdownReport from '../components/MarkdownReport'
import { useQuota, useSession } from '../lib/session'
import type {
  ItemDetailOut,
  LearningCardOut,
  ReportOut,
  ResearchJobDetailOut,
} from '../types'

const KIND_LABEL: Record<string, string> = {
  official_doc: '官方文档',
  paper: '论文',
  source_code: '源码',
  demo: 'Demo',
  tutorial: '教程',
  video: '视频',
  community: '社区讨论',
  reference: '参考资料',
}

// 与后端 backend/airadar/resources/classify.py 的 CATEGORY_RULES 保持一致
const CATEGORY_LABEL: Record<string, string> = {
  model: '模型',
  framework: '框架',
  tool: '工具',
  infra: '基础设施',
  research: '研究',
  product: '产品',
  industry: '产业',
  other: '其他',
}

const STATUS_LABEL: Record<string, string> = {
  idle: '待处理',
  resolving: '识别实体中',
  searching: '搜索资源中',
  fetching: '抓取验证中',
  ranking: '资源排序中',
  generating: '生成中',
  ready: '已完成',
  failed: '失败',
  queued: '排队中',
  planning: '研究规划中',
  searching_job: '搜索中',
  extracting: '取证中',
  verifying: '校验中',
  writing: '撰写中',
  succeeded: '已完成',
  partial: '部分完成',
  incomplete: '证据不完整',
  cancelled: '已取消',
}

export default function ItemDetailPage() {
  const { id } = useParams<{ id: string }>()
  const location = useLocation()
  const itemId = Number(id)
  const { refreshQuota } = useSession()
  const quota = useQuota()

  const [detail, setDetail] = useState<ItemDetailOut | null>(null)
  const [card, setCard] = useState<LearningCardOut | null>(null)
  const [job, setJob] = useState<ResearchJobDetailOut | null>(null)
  const [report, setReport] = useState<ReportOut | null>(null)
  const [question, setQuestion] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [favorited, setFavorited] = useState(false)

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const payload = await apiFetch<ItemDetailOut>(`/items/${itemId}`)
        if (cancelled) return
        setDetail(payload)
        if (payload.learning_card_id) {
          const cardPayload = await apiFetch<LearningCardOut>(
            `/learning-cards/${payload.learning_card_id}`,
          )
          if (!cancelled) setCard(cardPayload)
        }
        if (payload.latest_research_job_id) {
          const jobPayload = await apiFetch<ResearchJobDetailOut>(
            `/research-jobs/${payload.latest_research_job_id}`,
          )
          if (!cancelled) setJob(jobPayload)
          if (['succeeded', 'partial', 'incomplete'].includes(jobPayload.job.status)) {
            const reportPayload = await apiFetch<ReportOut>(
              `/research-jobs/${payload.latest_research_job_id}/report`,
            )
            if (!cancelled) setReport(reportPayload)
          }
        }
        // 收藏状态随详情一起取，避免额外一次请求渲染后才知道
        const favPayload = await apiFetch<{ item_ids: number[] }>('/me/favorites/ids')
        if (!cancelled) setFavorited(favPayload.item_ids.includes(itemId))
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : '加载失败')
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [itemId])

  const toggleFavorite = async () => {
    setBusy('favorite')
    setError('')
    try {
      if (favorited) {
        await apiFetch(`/me/favorites/${itemId}`, { method: 'DELETE' })
        setFavorited(false)
      } else {
        await apiFetch(`/me/favorites/${itemId}`, { method: 'POST' })
        setFavorited(true)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    } finally {
      setBusy('')
    }
  }

  async function pollJob(jobId: number) {
    try {
      const payload = await apiFetch<ResearchJobDetailOut>(`/research-jobs/${jobId}`)
      setJob(payload)
      if (['succeeded', 'partial', 'incomplete'].includes(payload.job.status)) {
        const reportPayload = await apiFetch<ReportOut>(`/research-jobs/${jobId}/report`)
        setReport(reportPayload)
        await refreshQuota()
        return
      }
      if (['failed', 'cancelled'].includes(payload.job.status)) {
        await refreshQuota()
        return
      }
      window.setTimeout(() => void pollJob(jobId), 3000)
    } catch {
      await refreshQuota()
    }
  }

  const handleGenerateCard = async (regenerate = false) => {
    setBusy('card')
    setError('')
    try {
      const payload = await apiFetch<{ card: LearningCardOut; reused: boolean }>(
        `/items/${itemId}/learning-card${regenerate ? '?regenerate=true' : ''}`,
        { method: 'POST' },
      )
      setCard(payload.card)
      await refreshQuota()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '学习卡生成失败')
    } finally {
      setBusy('')
    }
  }

  const handleStartResearch = async () => {
    setBusy('research')
    setError('')
    try {
      const payload = await apiFetch<{ job: { id: number }; reused: boolean }>(
        `/items/${itemId}/research`,
        { method: 'POST', body: { question: question || null, learning_card_id: card?.id ?? null, mode: 'standard' } },
      )
      setQuestion('')
      await refreshQuota()
      await pollJob(payload.job.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '深研任务创建失败')
      await refreshQuota()
    } finally {
      setBusy('')
    }
  }

  const handleRetry = async () => {
    if (!job) return
    setBusy('retry')
    try {
      const payload = await apiFetch<{ job: { id: number } }>(`/research-jobs/${job.job.id}/retry`, { method: 'POST' })
      setReport(null)
      await pollJob(payload.job.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '重试失败')
    } finally {
      setBusy('')
    }
  }

  const exportReport = () => {
    if (!report || !job) return
    const blob = new Blob([report.content_markdown], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `airadar-research-${job.job.id}.md`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  /**
   * 下载服务端归档的 PDF / DOCX。
   * 端点需要会话 Cookie，所以走 fetch 取 blob 再触发下载，
   * 直接用 <a href> 会被浏览器当成未登录请求。
   */
  const downloadAttachment = async (kind: 'pdf' | 'docx') => {
    if (!report || !job) return
    setBusy(kind)
    setError('')
    try {
      const response = await fetch(
        `/api/v1/research-jobs/${job.job.id}/report/${kind}`,
        { credentials: 'include' },
      )
      if (!response.ok) {
        throw new Error(response.status === 404 ? '该报告没有可下载的附件' : '下载失败')
      }
      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `airadar-research-${job.job.id}.${kind}`
      anchor.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setError(err instanceof Error ? err.message : '下载失败')
    } finally {
      setBusy('')
    }
  }

  const handleCancel = async () => {
    if (!job) return
    setBusy('cancel')
    try {
      await apiFetch(`/research-jobs/${job.job.id}/cancel`, { method: 'POST' })
      await pollJob(job.job.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '取消失败')
    } finally {
      setBusy('')
    }
  }

  if (!detail) {
    return (
      <>
        <h1 className="page-title">加载中…</h1>
        {error && <div className="error-box">{error}</div>}
      </>
    )
  }

  const researchRunning = job && !['succeeded', 'partial', 'incomplete', 'failed', 'cancelled'].includes(job.job.status)
  const researchExhausted = Boolean(quota && !quota.unlimited && quota.research.used >= (quota.research.limit ?? 0))
  const cardExhausted = Boolean(quota && !quota.unlimited && quota.learning_card.used >= (quota.learning_card.limit ?? 0))

  return (
    <>
      <h1 className="page-title">{detail.item.title_zh ?? detail.item.title}</h1>
      {detail.item.title_zh && (
        <p className="page-desc" style={{ marginTop: 4 }}>
          {detail.item.title}
        </p>
      )}
      <p className="page-desc">
        <Link to={(location.state as { from?: string } | null)?.from ?? '/feed'}>← 返回资讯流</Link>
        {detail.item.source && <> · 来源 {detail.item.source}</>}
        {detail.item.published_at && <> · {detail.item.published_at.slice(0, 10)}</>}
      </p>

      {detail.item.categories.length > 0 && (
        <p className="page-desc" style={{ marginTop: 4 }}>
          分类：
          {detail.item.categories.map((category) => (
            <span className={`badge cat-${category}`} key={category}>
              {CATEGORY_LABEL[category] ?? category}
            </span>
          ))}
        </p>
      )}

      {error && <div className="error-box">{error}</div>}

      <div className="row-actions" style={{ marginTop: 8 }}>
        <button
          className={favorited ? 'primary' : ''}
          onClick={() => void toggleFavorite()}
          disabled={busy === 'favorite'}
        >
          {busy === 'favorite' ? '处理中…' : favorited ? '★ 已收藏' : '☆ 收藏'}
        </button>
        <Link to="/my">我的产物与收藏 →</Link>
      </div>

      <div className="card">
        <div className="item-meta"><span className="badge">{detail.item.primary_type}</span><span className="badge">{detail.item.event_type}</span><span>版本 {detail.item.version ?? '未知'}</span>{detail.item.official_mirror && <span>官方内容·镜像获取</span>}</div>
        <p style={{ margin: '10px 0 0' }}><a href={detail.item.url} target="_blank" rel="noreferrer noopener">查看原文 ↗</a></p>
      </div>

      {detail.item.summary && (
        <div className="card">
          <h2 className="card-title">摘要</h2>
          <p style={{ margin: 0, color: 'var(--text-secondary)' }}>{detail.item.summary}</p>
        </div>
      )}

      {detail.entities.length > 0 && (
        <div className="card">
          <h2 className="card-title">相关实体</h2>
          {detail.entities.map((entity) => (
            <div className="resource-item" key={entity.id}>
              <span>
                {entity.name}
                {entity.version && <span className="badge">{entity.version}</span>}
              </span>
              <span className="badge">{entity.type}</span>
            </div>
          ))}
        </div>
      )}

      {detail.resources.length > 0 && (
        <div className="card">
          <h2 className="card-title">已关联资源</h2>
          {detail.resources.map((resource) => (
            <div className="resource-item" key={resource.id}>
              <a href={resource.url} target="_blank" rel="noreferrer noopener">
                {resource.title}
              </a>
              <span className="badge">{KIND_LABEL[resource.kind] ?? resource.kind}</span>
            </div>
          ))}
        </div>
      )}

      <div className="card">
        <h2 className="card-title">学习卡 · 快速入门（约 10–20 分钟）</h2>
        {!card && (
          <>
            <p className="loading-text" style={{ marginTop: 0 }}>
              尚未生成。点击后将识别实体、搜索并验证官方文档、论文、源码与 Demo。
            </p>
            <button className="primary" onClick={() => void handleGenerateCard()} disabled={busy === 'card' || cardExhausted}>
              {busy === 'card' ? '生成中…' : '生成学习卡'}
            </button>
          </>
        )}

        {card && card.status !== 'ready' && (
          <>
            <p className="loading-text">{STATUS_LABEL[card.status] ?? card.status}</p>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: '45%' }} />
            </div>
          </>
        )}

        {card?.status === 'failed' && <div className="error-box">{card.error ?? '生成失败'}</div>}

        {card?.status === 'ready' && (
          <>
            {card.overview && <div className="list-block"><h4>这次发生了什么</h4><p>{card.overview}</p></div>}
            {card.why_it_matters && <div className="list-block"><h4>为什么值得关注</h4><p>{card.why_it_matters}</p></div>}
            {card.goals.length > 0 && (
              <div className="list-block">
                <h4>学完可以做什么</h4>
                <ul>
                  {card.goals.map((goal, index) => (
                    <li key={index}>{goal}</li>
                  ))}
                </ul>
              </div>
            )}
            {card.prerequisites.length > 0 && (
              <div className="list-block">
                <h4>先修知识</h4>
                <ul>
                  {card.prerequisites.map((item, index) => (
                    <li key={index}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {card.steps.length > 0 && (
              <div className="list-block">
                <h4>学习步骤</h4>
                <ol>
                  {card.steps.map((step, index) => (
                    <li key={index}>{step}</li>
                  ))}
                </ol>
              </div>
            )}
            {card.practices.length > 0 && (
              <div className="list-block">
                <h4>动手实践</h4>
                <ul>
                  {card.practices.map((practice, index) => (
                    <li key={index}>{practice}</li>
                  ))}
                </ul>
              </div>
            )}
            {card.resources.length > 0 && (
              <div className="resource-group">
                <div className="resource-group-title">分类资源</div>
                {card.resources.map((resource) => (
                  <div className="resource-item" key={resource.id}>
                    <a href={resource.url} target="_blank" rel="noreferrer noopener">
                      {resource.title}
                    </a>
                    <span className="badge">{KIND_LABEL[resource.kind] ?? resource.kind}</span>
                  </div>
                ))}
              </div>
            )}
            {card.recommended_questions.length > 0 && (
              <div className="list-block">
                <h4>推荐深研问题</h4>
                <div className="question-list">
                  {card.recommended_questions.map((recommended, index) => (
                    <button key={index} onClick={() => {
                      setQuestion(recommended)
                      document.getElementById('research')?.scrollIntoView({ behavior: 'smooth' })
                    }}>{recommended}</button>
                  ))}
                </div>
              </div>
            )}
            <button onClick={() => void handleGenerateCard(true)} disabled={busy === 'card' || cardExhausted}>
              重新生成新版本
            </button>
          </>
        )}
      </div>

      <div className="card" id="research">
        <h2 className="card-title">深度研究 · 带引用的异步研究</h2>
        <p className="loading-text" style={{ marginTop: 0 }}>
          异步执行问题拆解、搜索、全文取证与报告生成，所有引用可回到证据。
        </p>

        <div className="field">
          <input
            placeholder={
              card?.recommended_questions[0] ?? '输入你想研究的问题，留空则使用推荐问题'
            }
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </div>
        <button
          className="primary"
          onClick={() => void handleStartResearch()}
          disabled={busy === 'research' || Boolean(researchRunning) || researchExhausted}
        >
          {busy === 'research' ? '创建中…' : '开始深度研学'}
        </button>

        {job && (
          <>
            <div className="list-block" style={{ marginTop: 16 }}>
              <h4>
                任务状态：{STATUS_LABEL[job.job.status] ?? job.job.status}
                {job.job.error && ` · ${job.job.error}`}
              </h4>
              {job.events.length > 0 && (
                <ul>
                  {job.events.map((event, index) => (
                    <li key={index}>
                      {STATUS_LABEL[event.stage] ?? event.stage} · {event.status}
                      {event.error && ` · ${event.error}`}
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="progress-track"><div className="progress-fill" style={{ width: `${Math.round(job.job.progress * 100)}%` }} /></div>
            <div className="item-meta">模型 {job.job.research_model ?? '未知'} · 配置 v{job.job.model_config_version ?? '历史任务'}{job.job.upstream_cancel_status ? ` · 上游取消：${job.job.upstream_cancel_status}` : ''}</div>
            {researchRunning && (
              <button onClick={() => void handleCancel()} disabled={busy === 'cancel'}>
                取消任务
              </button>
            )}
            {['failed', 'partial', 'incomplete', 'cancelled'].includes(job.job.status) && (
              <button onClick={() => void handleRetry()} disabled={busy === 'retry' || researchExhausted}>使用最新配置重试</button>
            )}
          </>
        )}

        {report && (
          <div className="list-block" style={{ marginTop: 16 }}>
            <div className="page-heading-row">
              <h4>研究报告（{report.status === 'ready' ? '证据完整' : '证据不完整'}）</h4>
              <div className="row-actions">
                {report.pdf_url && (
                  <button onClick={() => void downloadAttachment('pdf')} disabled={busy === 'pdf'}>
                    {busy === 'pdf' ? '下载中…' : '下载 PDF'}
                  </button>
                )}
                {report.docx_url && (
                  <button onClick={() => void downloadAttachment('docx')} disabled={busy === 'docx'}>
                    {busy === 'docx' ? '下载中…' : '下载 Word'}
                  </button>
                )}
                <button onClick={exportReport}>导出 Markdown</button>
              </div>
            </div>
            <MarkdownReport markdown={report.content_markdown} />
            {report.citations.length > 0 && (
              <div className="citation-list">
                <h4>引用与证据</h4>
                {report.citations.map((citation) => (
                  <div className="citation-item" key={citation.evidence_id}>
                    <a href={citation.url} target="_blank" rel="noreferrer noopener">
                      {citation.title}
                    </a>
                    <div style={{ color: 'var(--text-muted)' }}>{citation.claim_text}</div>
                    {citation.quote && (
                      <div style={{ color: 'var(--text-secondary)' }}>「{citation.quote}」</div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {quota && !quota.unlimited && quota.research.used >= (quota.research.limit ?? 0) && (
          <div className="info-box" style={{ marginTop: 12 }}>
            今日深研次数已用完（{quota.research.used}/{quota.research.limit}），明天可继续。
          </div>
        )}
      </div>
    </>
  )
}
