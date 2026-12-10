import { useCallback, useEffect, useState } from 'react'
import { apiFetch, ApiError } from '../lib/api'
import { encryptSecret } from '../lib/secure'
import type { ModelConfigOut } from '../types'

interface FormState {
  name: string
  base_url: string
  api_key: string
  fast_model: string
  research_model: string
  enabled: boolean
  is_default: boolean
  timeout_seconds: number
  max_retries: number
  max_tokens: number
  reasoning_effort: ReasoningEffort
}

type ReasoningEffort = 'low' | 'high' | 'max'

const REASONING_EFFORT_OPTIONS: { value: ReasoningEffort; label: string; hint: string }[] = [
  { value: 'low', label: 'low（最省）', hint: '思考预算最小。注意：部分厂商的推理模型在 low 下并不会减少思考量，可能仍会占满 max_tokens' },
  { value: 'high', label: 'high（推荐）', hint: '适度思考，兼顾质量与成本。实测在 DeepSeek 上稳定产出结构化结果' },
  { value: 'max', label: 'max（最充分）', hint: '思考最充分，最慢最贵，适合少量高质量深研' },
]

const EMPTY: FormState = {
  name: '', base_url: '', api_key: '', fast_model: '', research_model: '', enabled: true,
  is_default: false, timeout_seconds: 60, max_retries: 2,
  max_tokens: 4096, reasoning_effort: 'high',
}

export default function ModelConfigPanel() {
  const [rows, setRows] = useState<ModelConfigOut[]>([])
  const [editingId, setEditingId] = useState<number | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY)
  const [showKey, setShowKey] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState('')
  const [replacementId, setReplacementId] = useState('')

  const load = useCallback(async () => {
    try {
      setRows(await apiFetch<ModelConfigOut[]>('/admin/model-configs'))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载模型配置失败')
    }
  }, [])
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty) event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const change = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }))
    setDirty(true)
  }

  const reset = () => {
    setEditingId(null)
    setForm(EMPTY)
    setShowKey(false)
    setDirty(false)
  }

  const edit = (config: ModelConfigOut) => {
    if (dirty && !window.confirm('当前表单有未保存修改，确定放弃吗？')) return
    setEditingId(config.id)
    setForm({
      name: config.name, base_url: config.base_url, api_key: '', fast_model: config.fast_model,
      research_model: config.research_model, enabled: config.enabled, is_default: config.is_default,
      timeout_seconds: config.timeout_seconds, max_retries: config.max_retries,
      max_tokens: config.max_tokens, reasoning_effort: config.reasoning_effort,
    })
    setDirty(false)
    setError('')
    setMessage('')
  }

  const submit = async () => {
    setBusy('save')
    setError('')
    setMessage('')
    try {
      const path = editingId ? `/api/v1/admin/model-configs/${editingId}` : '/api/v1/admin/model-configs'
      const method = editingId ? 'PATCH' : 'POST'
      const body: Record<string, unknown> = {
        name: form.name, base_url: form.base_url, fast_model: form.fast_model,
        research_model: form.research_model, enabled: form.enabled, is_default: form.is_default,
        timeout_seconds: form.timeout_seconds, max_retries: form.max_retries,
        max_tokens: form.max_tokens, reasoning_effort: form.reasoning_effort,
      }
      if (!editingId) body.provider_type = 'openai_compatible'
      if (!editingId || form.api_key) {
        body.api_key_encrypted = await encryptSecret(form.api_key, 'model_config_write', method, path)
      }
      await apiFetch(editingId ? `/admin/model-configs/${editingId}` : '/admin/model-configs', { method, body })
      setMessage(editingId ? '配置已更新，新任务将使用新版本' : '配置已保存；保存成功不代表连接测试通过')
      reset()
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存模型配置失败')
    } finally {
      setBusy('')
    }
  }

  const patch = async (config: ModelConfigOut, body: Record<string, unknown>) => {
    setError('')
    try {
      await apiFetch(`/admin/model-configs/${config.id}`, { method: 'PATCH', body })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败')
    }
  }

  const test = async (config: ModelConfigOut, role: 'fast' | 'research') => {
    if (!window.confirm(`将对${role === 'fast' ? '快模型' : '研究模型'}执行最小请求，可能产生少量费用。继续吗？`)) return
    setBusy(`test-${config.id}`)
    try {
      await apiFetch(`/admin/model-configs/${config.id}/test`, { method: 'POST', body: { role } })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '连接测试失败')
    } finally {
      setBusy('')
    }
  }

  const remove = async (config: ModelConfigOut) => {
    if (!window.confirm(`确定删除模型配置“${config.name}”吗？历史任务引用会保留。`)) return
    try {
      const query = config.is_default ? `?replacement_default_id=${replacementId}` : ''
      await apiFetch(`/admin/model-configs/${config.id}${query}`, { method: 'DELETE' })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '删除失败')
    }
  }

  return (
    <>
      <div className="card">
        <h2 className="card-title">{editingId ? '编辑模型配置' : '新增模型配置'}</h2>
        <p className="page-desc">云端地址必须使用 HTTPS；内网 HTTP 需服务端显式允许。API Key 使用一次性 SealedBox 信封提交。</p>
        <div className="form-grid two-columns">
          <div className="field"><label htmlFor="model-name">配置名称</label><input id="model-name" value={form.name} onChange={(e) => change('name', e.target.value)} /></div>
          <div className="field"><label htmlFor="base-url">Base URL</label><input id="base-url" placeholder="https://provider.example.com" value={form.base_url} onChange={(e) => change('base_url', e.target.value)} /></div>
          <div className="field"><label htmlFor="fast-model">快模型</label><input id="fast-model" value={form.fast_model} onChange={(e) => change('fast_model', e.target.value)} /></div>
          <div className="field"><label htmlFor="research-model">研究模型</label><input id="research-model" value={form.research_model} onChange={(e) => change('research_model', e.target.value)} /></div>
        </div>
        <div className="field">
          <label htmlFor="api-key">API Key</label>
          <div className="secret-input"><input id="api-key" type={showKey ? 'text' : 'password'} autoComplete="new-password" placeholder={editingId ? '已配置，留空表示不修改' : '新增配置必填'} value={form.api_key} onChange={(e) => change('api_key', e.target.value)} /><button type="button" onClick={() => setShowKey((value) => !value)}>{showKey ? '隐藏' : '显示'}</button></div>
        </div>
        <div className="toolbar">
          <label className="checkbox-label"><input type="checkbox" checked={form.enabled} onChange={(e) => change('enabled', e.target.checked)} />启用</label>
          <label className="checkbox-label"><input type="checkbox" checked={form.is_default} onChange={(e) => change('is_default', e.target.checked)} />设为默认</label>
          <label>超时（秒）<input className="number-inline" type="number" min={5} max={300} value={form.timeout_seconds} onChange={(e) => change('timeout_seconds', Number(e.target.value))} /></label>
          <label>重试<input className="number-inline" type="number" min={0} max={5} value={form.max_retries} onChange={(e) => change('max_retries', Number(e.target.value))} /></label>
        </div>
        <div className="toolbar">
          <label>输出预算 max_tokens<input className="number-inline" type="number" min={256} max={200000} step={256} value={form.max_tokens} onChange={(e) => change('max_tokens', Number(e.target.value))} /></label>
          <label>推理强度 reasoning_effort
            <select value={form.reasoning_effort} onChange={(e) => change('reasoning_effort', e.target.value as ReasoningEffort)}>
              {REASONING_EFFORT_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>
        <p className="page-desc">{REASONING_EFFORT_OPTIONS.find((option) => option.value === form.reasoning_effort)?.hint}推理模型的思考 token 也计入 max_tokens，建议不低于 4096，否则正文可能被思考占满而为空。</p>
        <div className="item-actions"><button className="primary" disabled={busy === 'save' || !form.name || !form.base_url || !form.fast_model || !form.research_model || (!editingId && !form.api_key)} onClick={() => void submit()}>{busy === 'save' ? '加密并保存中…' : '保存配置'}</button>{editingId && <button onClick={reset}>取消编辑</button>}</div>
      </div>

      {error && <div className="error-box">{error}</div>}
      {message && <div className="info-box">{message}</div>}
      <div className="card">
        <h2 className="card-title">配置列表</h2>
        <div className="toolbar"><label>默认配置的替代项</label><select value={replacementId} onChange={(e) => setReplacementId(e.target.value)}><option value="">请选择</option>{rows.filter((row) => row.enabled).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></div>
        {rows.map((config) => (
          <div className="model-config-row" key={config.id}>
            <div><strong>{config.name}</strong> {config.is_default && <span className="badge official">默认</span>} {!config.enabled && <span className="badge danger">已停用</span>}<div className="item-meta">{config.base_url} · v{config.config_version} · 快 {config.fast_model} · 研究 {config.research_model}</div><div className="item-meta">推理 {config.reasoning_effort} · max_tokens {config.max_tokens}</div><div className="item-meta">Key {config.api_key_configured ? '已配置（不回显）' : '未配置'} · 测试：{config.last_test_status}{config.last_tested_at ? ` · ${config.last_tested_at.slice(0, 19).replace('T', ' ')}` : ''}</div>{config.last_test_error && <div className="error-text">{config.last_test_error}</div>}</div>
            <div className="item-actions"><button onClick={() => edit(config)}>编辑</button>{!config.is_default && <button onClick={() => void patch(config, { is_default: true })}>设为默认</button>}<button onClick={() => void patch(config, { enabled: !config.enabled, replacement_default_id: replacementId ? Number(replacementId) : null })}>{config.enabled ? '停用' : '启用'}</button><button disabled={busy === `test-${config.id}`} onClick={() => void test(config, 'fast')}>测快模型</button><button disabled={busy === `test-${config.id}`} onClick={() => void test(config, 'research')}>测研究模型</button><button className="danger-button" onClick={() => void remove(config)}>删除</button></div>
          </div>
        ))}
      </div>
    </>
  )
}
