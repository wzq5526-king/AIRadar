import { useCallback, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import type { ManualSearchOut, SearchResultOut } from '../types'

export default function SearchPage() {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(10)
  const [result, setResult] = useState<ManualSearchOut | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [collecting, setCollecting] = useState<number | null>(null)
  const [collected, setCollected] = useState<Record<string, number>>({})

  const runSearch = useCallback(async () => {
    const q = query.trim()
    if (!q) {
      setError('请输入搜索关键词')
      return
    }
    setBusy(true)
    setError('')
    try {
      const payload = await apiFetch<ManualSearchOut>(
        `/search?q=${encodeURIComponent(q)}&limit=${limit}`,
      )
      setResult(payload)
      if (payload.total === 0) {
        setError('没有搜到结果，换个关键词试试')
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '搜索失败')
      setResult(null)
    } finally {
      setBusy(false)
    }
  }, [query, limit])

  const collect = useCallback(async (row: SearchResultOut, index: number) => {
    setCollecting(index)
    setError('')
    try {
      const payload = await apiFetch<{ item_id: number; created: boolean }>(
        '/search/collect',
        {
          method: 'POST',
          body: {
            title: row.title,
            url: row.url,
            snippet: row.snippet,
            source: row.source,
            published_at: row.published_at,
          },
        },
      )
      setCollected((prev) => ({ ...prev, [row.url]: payload.item_id }))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '收录失败')
    } finally {
      setCollecting(null)
    }
  }, [])

  return (
    <>
      <h1 className="page-title">主动搜索</h1>
      <p className="page-desc">
        实时检索全网，把有价值的内容收录进资讯库。收录后可以像普通资讯一样生成学习卡、发起深度研究。
      </p>

      {error && <div className="error-box">{error}</div>}

      <div className="card">
        <h2 className="card-title">搜索</h2>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="q">关键词</label>
            <input
              id="q"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void runSearch()
              }}
              placeholder="例如：MCP 协议、Dify 插件开发、RAG 评测"
            />
          </div>
          <div className="field">
            <label htmlFor="limit">返回条数</label>
            <select
              id="limit"
              value={limit}
              onChange={(e) => setLimit(Number(e.target.value))}
            >
              <option value={5}>5 条</option>
              <option value={10}>10 条</option>
              <option value={20}>20 条</option>
              <option value={30}>30 条</option>
              <option value={50}>50 条</option>
            </select>
          </div>
        </div>
        <button className="primary" disabled={busy} onClick={() => void runSearch()}>
          {busy ? '搜索中…' : '搜索'}
        </button>
      </div>

      {result && result.total > 0 && (
        <div className="card">
          <h2 className="card-title">
            搜索结果（{result.total}）
            {result.engine_used && <span className="item-meta"> · 来源：{result.engine_used}</span>}
          </h2>
          {result.degraded && (
            <p className="page-desc">
              主检索通道暂时不可用，当前展示的是备用通道的结果，覆盖面可能有限。
            </p>
          )}
          {result.results.map((row, index) => {
            const collectedId = collected[row.url]
            const alreadyIn = row.in_library || collectedId !== undefined
            return (
              <div className="resource-item" key={row.url}>
                <div>
                  <strong>{row.title}</strong>
                  {row.snippet && <div className="item-meta">{row.snippet}</div>}
                  <div className="item-meta">
                    {row.source && <span>{row.source}</span>}
                    {row.published_at && <span> · {row.published_at.slice(0, 10)}</span>}
                  </div>
                </div>
                <div className="row-actions">
                  <a href={row.url} target="_blank" rel="noreferrer">
                    原文
                  </a>
                  {alreadyIn ? (
                    <Link to={`/items/${collectedId ?? row.item_id}`}>
                      {collectedId ? '已收录' : '已在库'}
                    </Link>
                  ) : (
                    <button
                      disabled={collecting === index}
                      onClick={() => void collect(row, index)}
                    >
                      {collecting === index ? '收录中…' : '收录'}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </>
  )
}
