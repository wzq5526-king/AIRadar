export interface FeedFilters {
  channel: string
  primary_type: string
  event_type: string
  time_range: string
  sort: string
  keyword: string
  page: number
  source: string
  source_tier: string
}

const CHANNELS = new Set(['follow', 'model_release', 'agent', 'workflow', 'research', 'all', 'discovery'])
const TIME_RANGES = new Set(['24h', '7d', '30d', 'all'])
const SORTS = new Set(['latest', 'recommended'])

function validValue(value: string | null, allowed: Set<string>, fallback: string): string {
  return value && allowed.has(value) ? value : fallback
}

export function parseFeedFilters(params: URLSearchParams): FeedFilters {
  const page = Number(params.get('page') ?? '1')
  return {
    channel: validValue(params.get('channel'), CHANNELS, 'all'),
    primary_type: params.get('primary_type') ?? '',
    event_type: params.get('event_type') ?? '',
    time_range: validValue(params.get('time_range'), TIME_RANGES, 'all'),
    sort: validValue(params.get('sort'), SORTS, 'latest'),
    keyword: params.get('keyword') ?? '',
    page: Number.isInteger(page) && page > 0 ? page : 1,
    source: params.get('source') ?? '',
    source_tier: params.get('source_tier') ?? '',
  }
}

export function feedSearchParams(filters: FeedFilters): URLSearchParams {
  const params = new URLSearchParams()
  if (filters.channel !== 'all') params.set('channel', filters.channel)
  if (filters.primary_type) params.set('primary_type', filters.primary_type)
  if (filters.event_type) params.set('event_type', filters.event_type)
  if (filters.time_range !== 'all') params.set('time_range', filters.time_range)
  if (filters.sort !== 'latest') params.set('sort', filters.sort)
  if (filters.keyword) params.set('keyword', filters.keyword)
  if (filters.page > 1) params.set('page', String(filters.page))
  if (filters.source) params.set('source', filters.source)
  if (filters.source_tier) params.set('source_tier', filters.source_tier)
  return params
}
