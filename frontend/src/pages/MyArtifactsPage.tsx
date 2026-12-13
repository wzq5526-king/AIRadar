import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import type {
  FavoriteListOut,
  FavoriteOut,
  MyArtifactListOut,
  MyLearningCardOut,
  MyReportOut,
} from '../types'

type Tab = 'reports' | 'cards' | 'favorites'

const PAGE_SIZE = 20

function isReport(row: MyReportOut | MyLearningCardOut): row is MyReportOut {
  return 'job_id' in row
}

/**
 * 下载报告附件。
 * 端点需要会话 Cookie，所以走 fetch 取 blob 再触发下载，
 * 直接用 <a href> 会被浏览器当成未登录请求。
 */
async function downloadAttachment(jobId: number, kind: 'pdf' | 'docx'): Promise<void> {
  const response = await fetch(`/api/v1/research-jobs/${jobId}/report/${kind}`, {
    credentials: 'include',
  })
  if (!response.ok) {
    throw new Error(response.status === 404 ? '该报告没有可下载的附件' : '下载失败')
  }
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `airadar-research-${jobId}.${kind}`
  anchor.click()
  URL.revokeObjectURL(url)
}

export default function MyArtifactsPage() {
  const [tab, setTab] = useState<Tab>('reports')
  const [reports, setReports] = useState<MyReportOut[]>([])
  const [cards, setCards] = useState<MyLearningCardOut[]>([])
  const [favorites, setFavorites] = useState<FavoriteOut[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState('')

  const load = useCallback(async () => {
    setError('')
    try {
      if (tab === 'reports') {
        const payload = await apiFetch<MyArtifactListOut>(
          `/me/reports?limit=${PAGE_SIZE}&offset=${offset}`,
        )
        setReports(payload.items.filter(isReport))
        setTotal(payload.total)
      } else if (tab === 'cards') {
        const payload = await apiFetch<MyArtifactListOut>(
          `/me/learning-cards?limit=${PAGE_SIZE}&offset=${offset}`,
        )
        setCards(payload.items.filter((row): row is MyLearningCardOut => !isReport(row)))
        setTotal(payload.total)
      } else {
        const payload = await apiFetch<FavoriteListOut>(
          `/me/favorites?limit=${PAGE_SIZE}&offset=${offset}`,
        )
        setFavorites(payload.items)
        setTotal(payload.total)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    }
  }, [tab, offset])

  useEffect(() => { void load() }, [load])

  const switchTab = (next: Tab) => {
    setTab(next)
    setOffset(0)
  }

  const download = async (jobId: number, kind: 'pdf' | 'docx') => {
    setBusy(`${kind}-${jobId}`)
    setError('')
    try {
      await downloadAttachment(jobId, kind)
    } catch (err) {
      setError(err instanceof Error ? err.message : '下载失败')
    } finally {
      setBusy('')
    }
  }

  const removeFavorite = async (itemId: number) => {
    setBusy(`fav-${itemId}`)
    setError('')
    setMessage('')
    try {
      await apiFetch(`/me/favorites/${itemId}`, { method: 'DELETE' })
      setMessage('已取消收藏')
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    } finally {
      setBusy('')
    }
  }

  const hasPrev = offset > 0
  const hasNext = offset + PAGE_SIZE < total

  return (
    <>
      <h1 className="page-title">我的产物</h1>
      <p className="page-desc">
        深研报告、学习卡与收藏都在这里。报告可下载 PDF / Word 归档。
      </p>
      <Link to="/feed">← 返回资讯流</Link>

      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}

      <div className="channel-tabs" role="tablist" aria-label="产物分类">
        <button
          role="tab"
          aria-selected={tab === 'reports'}
          className={tab === 'reports' ? 'active' : ''}
          onClick={() => switchTab('reports')}
        >
          研究报告
        </button>
        <button
          role="tab"
          aria-selected={tab === 'cards'}
          className={tab === 'cards' ? 'active' : ''}
          onClick={() => switchTab('cards')}
        >
          学习卡
        </button>
        <button
          role="tab"
          aria-selected={tab === 'favorites'}
          className={tab === 'favorites' ? 'active' : ''}
          onClick={() => switchTab('favorites')}
        >
          我的收藏
        </button>
      </div>

      {tab === 'reports' && (
        <div className="card">
          <h2 className="card-title">研究报告（{total}）</h2>
          {reports.length === 0 && <p className="loading-text">还没有深研报告。</p>}
          {reports.map((row) => (
            <div className="resource-item" key={row.id}>
              <div>
                <strong>{row.question}</strong>
                <div className="item-meta">
                  来自《{row.item_title}》 · {row.status === 'ready' ? '证据完整' : '证据不完整'} ·
                  {' '}{row.citation_count} 条引用
                </div>
              </div>
              <div className="row-actions">
                {row.pdf_url && (
                  <button onClick={() => void download(row.job_id, 'pdf')} disabled={busy === `pdf-${row.job_id}`}>
                    {busy === `pdf-${row.job_id}` ? '下载中…' : 'PDF'}
                  </button>
                )}
                {row.docx_url && (
                  <button onClick={() => void download(row.job_id, 'docx')} disabled={busy === `docx-${row.job_id}`}>
                    {busy === `docx-${row.job_id}` ? '下载中…' : 'Word'}
                  </button>
                )}
                <Link to={`/items/${row.item_id}`}>查看原文</Link>
              </div>
            </div>
          ))}
        </div>
      )}

      {tab === 'cards' && (
        <div className="card">
          <h2 className="card-title">学习卡（{total}）</h2>
          {cards.length === 0 && <p className="loading-text">还没有学习卡。</p>}
          {cards.map((row) => (
            <div className="resource-item" key={row.id}>
              <div>
                <strong>{row.item_title}</strong>
                <div className="item-meta">
                  {row.resource_count} 个参考资源 · {row.status === 'ready' ? '已生成' : row.status}
                </div>
                {row.overview && <p className="page-desc">{row.overview}</p>}
              </div>
              <Link to={`/items/${row.item_id}`}>查看</Link>
            </div>
          ))}
        </div>
      )}

      {tab === 'favorites' && (
        <div className="card">
          <h2 className="card-title">我的收藏（{total}）</h2>
          {favorites.length === 0 && <p className="loading-text">还没有收藏。资讯详情页可以收藏。</p>}
          {favorites.map((row) => (
            <div className="resource-item" key={row.id}>
              <div>
                <strong>{row.item_title}</strong>
                <div className="item-meta">
                  {row.source ?? '未知来源'}
                  {row.published_at ? ` · ${row.published_at.slice(0, 10)}` : ''}
                </div>
              </div>
              <div className="row-actions">
                <a href={row.item_url} target="_blank" rel="noreferrer">打开</a>
                <button
                  onClick={() => void removeFavorite(row.item_id)}
                  disabled={busy === `fav-${row.item_id}`}
                >
                  取消收藏
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="row-actions" style={{ marginTop: 12 }}>
          <button disabled={!hasPrev || busy === 'page'} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
            上一页
          </button>
          <span className="item-meta">
            {offset + 1} – {Math.min(offset + PAGE_SIZE, total)} / {total}
          </span>
          <button disabled={!hasNext || busy === 'page'} onClick={() => setOffset(offset + PAGE_SIZE)}>
            下一页
          </button>
        </div>
      )}
    </>
  )
}
