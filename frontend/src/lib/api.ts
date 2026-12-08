/**
 * API 客户端。
 * 统一走 /wzq/api 相对路径，CSRF Token 由登录/会话接口下发。
 */

// API 由 Nginx 的 /api/ location 代理到 FastAPI，
// 不走 /wzq/ 前缀（那会落到 SPA 回退，返回 HTML 而非 JSON）。
const BASE = '/api/v1'

export class ApiError extends Error {
  code: string
  status: number

  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

let csrfToken = ''

export function setCsrfToken(token: string): void {
  csrfToken = token
}

export function getCsrfToken(): string {
  return csrfToken
}

interface RequestOptions {
  method?: string
  body?: unknown
  skipAuth?: boolean
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers: Record<string, string> = { Accept: 'application/json' }

  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }
  if (method !== 'GET' && method !== 'HEAD') {
    headers['X-CSRF-Token'] = csrfToken
  }

  const response = await fetch(`${BASE}${path}`, {
    method,
    headers,
    credentials: 'include',
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  })

  if (response.status === 204) {
    return undefined as T
  }

  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = null
    }
  }

  if (!response.ok) {
    const data = (payload ?? {}) as { code?: string; message?: string }
    throw new ApiError(
      response.status,
      data.code ?? 'UNKNOWN_ERROR',
      data.message ?? `请求失败 (${response.status})`,
    )
  }

  return payload as T
}
