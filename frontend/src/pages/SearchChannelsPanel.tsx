import { useEffect, useState } from 'react'
import { apiFetch, ApiError } from '../lib/api'

interface SearchChannel {
  name: string
  key: string
  enabled: boolean
  note: string
}

interface ChannelsOut {
  channels: SearchChannel[]
}

export default function SearchChannelsPanel() {
  const [data, setData] = useState<ChannelsOut | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const payload = await apiFetch<ChannelsOut>('/search/channels')
        if (!cancelled) setData(payload)
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : '读取检索通道状态失败')
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <>
      {error && <div className="error-box">{error}</div>}
      <div className="card">
        <h2 className="card-title">检索通道</h2>
        <p className="page-desc">
          主动搜索与深度研究共用这些通道。主路失败时自动降级到备路，
          付费通道的调用量按次计费、不消耗模型 token。
        </p>
        {!data && <p className="loading-text">加载中…</p>}
        {data && (
          <div>
            {data.channels.map((channel) => (
              <div className="resource-item" key={channel.key}>
                <div>
                  <strong>{channel.name}</strong>
                  <div className="item-meta">{channel.note}</div>
                </div>
                <div className="row-actions">
                  <span className={channel.enabled ? 'tag tag-on' : 'tag tag-off'}>
                    {channel.enabled ? '已启用' : '未启用'}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="card">
        <h2 className="card-title">如何启用付费通道</h2>
        <p className="page-desc">
          在服务器部署目录的 env/.env 里填入对应 Key，然后重新部署即可生效，无需改代码：
        </p>
        <ul className="page-desc">
          <li>智谱：open.bigmodel.cn 控制台创建 API Key → ZHIPU_API_KEY</li>
          <li>百度：console.bce.baidu.com 的 API Key 管理页创建 → BAIDU_SEARCH_API_KEY</li>
        </ul>
        <p className="page-desc">
          百度通道只使用免费额度（每月 1500 次、按天发放约 50 次），不需开通后付费；
          额度用尽后当天自动停用、次日恢复。
        </p>
      </div>
    </>
  )
}
