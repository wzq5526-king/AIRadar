import { Navigate, Route, Routes } from 'react-router-dom'
import { useSession } from './lib/session'
import Layout from './components/Layout'
import LoginPage from './pages/LoginPage'
import FeedPage from './pages/FeedPage'
import ItemDetailPage from './pages/ItemDetailPage'
import AdminPage from './pages/AdminPage'
import SubscriptionsPage from './pages/SubscriptionsPage'

export default function App() {
  const { me, loading } = useSession()

  if (loading) {
    return <div className="login-wrap"><p className="loading-text">正在加载会话…</p></div>
  }

  if (!me) {
    return (
      <Routes>
        <Route path="*" element={<LoginPage />} />
      </Routes>
    )
  }

  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Navigate to="/feed" replace />} />
        <Route path="/feed" element={<FeedPage />} />
        <Route path="/items/:id" element={<ItemDetailPage />} />
        <Route path="/subscriptions" element={<SubscriptionsPage />} />
        <Route path="/admin" element={<AdminPage />} />
        <Route path="*" element={<Navigate to="/feed" replace />} />
      </Routes>
    </Layout>
  )
}
