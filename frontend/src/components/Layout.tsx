import type { ReactNode } from 'react'
import { NavLink } from 'react-router-dom'
import { useSession } from '../lib/session'

export default function Layout({ children }: { children: ReactNode }) {
  const { me, logout } = useSession()

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">AIRadar</div>
        <div className="brand-sub">AI 资讯学习与深度研究</div>

        <NavLink to="/feed" className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
          实用资讯
        </NavLink>
        <NavLink to="/search" className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
          主动搜索
        </NavLink>
        <NavLink to="/subscriptions" className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
          我的关注
        </NavLink>
        <NavLink to="/my" className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
          我的产物
        </NavLink>
        {me?.user.role === 'admin' && (
          <NavLink to="/admin" className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
            管理后台
          </NavLink>
        )}

        <div className="sidebar-footer">
          <div>{me?.user.username}</div>
          <div>{me?.user.role === 'admin' ? '管理员' : '普通用户'}</div>
          <button style={{ marginTop: 8, width: '100%' }} onClick={() => void logout()}>
            退出登录
          </button>
        </div>
      </aside>
      <main className="main">{children}</main>
    </div>
  )
}
