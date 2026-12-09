import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiFetch, ApiError } from '../lib/api'
import type { SubscriptionOut } from '../types'

export default function SubscriptionsPage() {
  const [rows, setRows] = useState<SubscriptionOut[]>([])
  const [keyword, setKeyword] = useState('')
  const [url, setUrl] = useState('')
  const [relation, setRelation] = useState<'include' | 'exclude'>('include')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      setRows(await apiFetch<SubscriptionOut[]>('/me/subscriptions'))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    }
  }, [])
  useEffect(() => { void load() }, [load])

  const add = async () => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await apiFetch('/me/subscriptions', {
        method: 'POST',
        body: { keyword: keyword || null, url: url || null, relation, content_types: [], notify: false },
      })
      setKeyword('')
      setUrl('')
      setMessage('个人订阅已保存，不会改变全局可信实体')
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  const remove = async (id: number) => {
    try {
      await apiFetch(`/me/subscriptions/${id}`, { method: 'DELETE' })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '删除失败')
    }
  }

  return (
    <>
      <h1 className="page-title">我的关注</h1>
      <p className="page-desc">管理个人关键词、仓库候选和屏蔽项。公共实体只采集一次，订阅不会重复触发公共搜索。</p>
      <Link to="/feed">← 返回资讯流</Link>
      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}
      <div className="card">
        <h2 className="card-title">添加关键词或仓库</h2>
        <div className="form-grid">
          <div className="field"><label htmlFor="keyword">个人关键词</label><input id="keyword" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="例如：Dify、Agent、RAG" /></div>
          <div className="field"><label htmlFor="repo-url">GitHub / Hugging Face 地址</label><input id="repo-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/project" /></div>
          <div className="field"><label htmlFor="relation">关系</label><select id="relation" value={relation} onChange={(e) => setRelation(e.target.value as 'include' | 'exclude')}><option value="include">包含 / 关注</option><option value="exclude">排除 / 屏蔽</option></select></div>
        </div>
        <p className="page-desc">粘贴仓库后会先进入候选池，不会直接成为全局官方实体。</p>
        <button className="primary" disabled={busy || (!keyword && !url)} onClick={() => void add()}>保存订阅</button>
      </div>
      <div className="card">
        <h2 className="card-title">订阅与屏蔽</h2>
        {rows.length === 0 && <p className="loading-text">暂无个人订阅。</p>}
        {rows.map((row) => (
          <div className="resource-item" key={row.id}>
            <div><strong>{row.entity_name ?? row.keyword}</strong><div className="item-meta">{row.relation === 'include' ? '包含' : '屏蔽'}{row.candidate_id ? ' · 候选实体' : ' · 个人规则'}</div></div>
            <button onClick={() => void remove(row.id)}>移除</button>
          </div>
        ))}
      </div>
    </>
  )
}
