import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import { useQuota } from '../lib/session'
import type { ItemListOut } from '../types'

const TIER_LABEL: Record<string, string> = {
  official: '官方',
  verified: '已验证',
  community: '社区',
  media: '媒体',
  unknown: '未知',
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

export default function FeedPage() {
  const quota = useQuota()
  const [data, setData] = useState<ItemListOut | null>(null)
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      setLoading(true)
      setError('')
      try {
        const params = new URLSearchParams({ page: String(page), page_size: '20' })
        if (keyword) params.set('keyword', keyword)
        const payload = await apiFetch<ItemListOut>(`/items?${params.toString()}`)
        if (!cancelled) setData(payload)
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : '加载失败')
          setData(null)
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [page, keyword])

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <>
      <h1 className="page-title">资讯流</h1>
      <p className="page-desc">
        聚合各平台、社区与新闻论坛的 AI 资讯，点击条目可生成学习卡并按需触发深度研学。
      </p>

      {quota && (
        <div className="quota-row">
          {quota.unlimited ? (
            <div className="quota-chip">
              管理员账号 <strong>不限次数</strong>
            </div>
          ) : (
            <>
              <div className="quota-chip">
                今日学习卡 <strong>{quota.learning_card.used}</strong> / {quota.learning_card.limit}
              </div>
              <div className="quota-chip">
                今日深研 <strong>{quota.research.used}</strong> / {quota.research.limit}
              </div>
              <div className="quota-chip">
                全站深研 <strong>{quota.global_research.used}</strong> / {quota.global_research.limit}
              </div>
            </>
          )}
        </div>
      )}

      <div className="toolbar">
        <input
          placeholder="搜索标题或摘要"
          value={keyword}
          onChange={(e) => {
            setPage(1)
            setKeyword(e.target.value)
          }}
        />
        {loading && <span className="loading-text">加载中…</span>}
      </div>

      {error && <div className="error-box">{error}</div>}

      <div className="card">
        {data && data.items.length === 0 && !loading && (
          <p className="loading-text">暂无资讯。请先在服务器执行 TrendRadar 采集与同步。</p>
        )}

        {data?.items.map((item) => (
          <div className="item-row" key={item.id}>
            <div className="item-title">
              <Link to={`/items/${item.id}`}>{item.title_zh ?? item.title}</Link>
              {item.title_zh && <p className="item-title-origin">{item.title}</p>}
            </div>
            <div className="item-meta">
              <span className={`badge ${item.source_tier}`}>
                {TIER_LABEL[item.source_tier] ?? item.source_tier}
              </span>
              {item.categories.map((category) => (
                <span className={`badge cat-${category}`} key={`cat-${category}`}>
                  {CATEGORY_LABEL[category] ?? category}
                </span>
              ))}
              <span>{item.source}</span>
              {item.published_at && <span>{item.published_at.slice(0, 10)}</span>}
              <span>评分 {item.score.toFixed(2)}</span>
            </div>
            {item.summary && <p className="item-summary">{item.summary}</p>}
          </div>
        ))}

        {data && data.total > data.page_size && (
          <div className="toolbar" style={{ marginTop: 16, marginBottom: 0 }}>
            <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              上一页
            </button>
            <span className="loading-text">
              第 {page} / {totalPages} 页
            </span>
            <button disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>
              下一页
            </button>
          </div>
        )}
      </div>
    </>
  )
}
