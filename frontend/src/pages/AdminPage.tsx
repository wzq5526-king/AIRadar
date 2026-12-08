import { useCallback, useEffect, useState } from 'react'
import { apiFetch, ApiError } from '../lib/api'
import { useSession } from '../lib/session'

interface AdminUser {
  id: number
  username: string
  role: string
  status: string
  created_at: string
  daily_learning_card_limit: number | null
  daily_research_limit: number | null
}

export default function AdminPage() {
  const { me } = useSession()
  const [users, setUsers] = useState<AdminUser[]>([])
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const payload = await apiFetch<AdminUser[]>('/admin/users')
      setUsers(payload)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  if (me?.user.role !== 'admin') {
    return (
      <>
        <h1 className="page-title">用户管理</h1>
        <div className="error-box">仅管理员可访问该页面。</div>
      </>
    )
  }

  const handleCreate = async () => {
    setError('')
    setMessage('')
    setBusy(true)
    try {
      await apiFetch('/admin/users', {
        method: 'POST',
        body: { username, password },
      })
      setUsername('')
      setPassword('')
      setMessage('账号已创建')
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  const handleToggle = async (user: AdminUser) => {
    setError('')
    setMessage('')
    try {
      await apiFetch(`/admin/users/${user.id}`, {
        method: 'PATCH',
        body: { status: user.status === 'active' ? 'disabled' : 'active' },
      })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    }
  }

  const handleQuota = async (user: AdminUser, field: 'daily_learning_card_limit' | 'daily_research_limit', value: number) => {
    setError('')
    try {
      await apiFetch(`/admin/users/${user.id}`, {
        method: 'PATCH',
        body: { [field]: value },
      })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '配额调整失败')
    }
  }

  return (
    <>
      <h1 className="page-title">用户管理</h1>
      <p className="page-desc">
        不开放注册，由管理员创建命名账号。停用账号会立即撤销其全部会话。
      </p>

      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}

      <div className="card">
        <h2 className="card-title">创建账号</h2>
        <div className="toolbar">
          <input
            placeholder="用户名"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          <input
            placeholder="初始密码（至少 8 位）"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <button className="primary" onClick={() => void handleCreate()} disabled={busy}>
            创建
          </button>
        </div>
      </div>

      <div className="card">
        <h2 className="card-title">账号列表</h2>
        <table className="table">
          <thead>
            <tr>
              <th>用户名</th>
              <th>角色</th>
              <th>状态</th>
              <th>学习卡/天</th>
              <th>深研/天</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <tr key={user.id}>
                <td>{user.username}</td>
                <td>
                  <span className="badge">{user.role === 'admin' ? '管理员' : '普通用户'}</span>
                </td>
                <td>
                  <span className={`badge ${user.status === 'active' ? 'official' : 'danger'}`}>
                    {user.status === 'active' ? '正常' : '已停用'}
                  </span>
                </td>
                <td>
                  <input
                    type="number"
                    min={0}
                    defaultValue={user.daily_learning_card_limit ?? 5}
                    style={{ width: 70 }}
                    onBlur={(e) =>
                      void handleQuota(user, 'daily_learning_card_limit', Number(e.target.value))
                    }
                  />
                </td>
                <td>
                  <input
                    type="number"
                    min={0}
                    defaultValue={user.daily_research_limit ?? 1}
                    style={{ width: 70 }}
                    onBlur={(e) =>
                      void handleQuota(user, 'daily_research_limit', Number(e.target.value))
                    }
                  />
                </td>
                <td>
                  {user.role === 'admin' ? (
                    <span className="loading-text">不可停用</span>
                  ) : (
                    <button onClick={() => void handleToggle(user)}>
                      {user.status === 'active' ? '停用' : '启用'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
