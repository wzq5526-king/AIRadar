export interface UserOut {
  id: number
  username: string
  role: string
  status: string
}

export interface QuotaOut {
  used: number
  limit: number | null
}

export interface QuotaSummary {
  quota_date: string
  unlimited: boolean
  learning_card: QuotaOut
  research: QuotaOut
  global_research: QuotaOut
  concurrency?: Record<string, number>
}

export interface MeOut {
  user: UserOut
  quota: QuotaSummary
  csrf_token: string
}

export interface ItemOut {
  id: number
  title: string
  title_zh: string | null
  url: string
  summary: string | null
  source: string
  source_tier: string
  published_at: string | null
  collected_at: string | null
  time_basis: 'published' | 'collected'
  primary_type: string
  event_type: string
  version: string | null
  score: number
  source_authority_score: number
  actionability_score: number
  freshness_score: number
  interest_score: number
  recommendation_score: number
  entity_names: string[]
  official_mirror: boolean
  tags: string[]
  categories: string[]
}

export interface ItemListOut {
  total: number
  items: ItemOut[]
  page: number
  page_size: number
}

export interface EntityOut {
  id: number
  type: string
  canonical_key: string
  name: string
  aliases: string[]
  version: string | null
}

export interface ResourceOut {
  id: number
  kind: string
  title: string
  url: string
  canonical_url: string
  source_tier: string
  confidence: number
  health_status: string
}

export interface ItemDetailOut {
  item: ItemOut
  entities: EntityOut[]
  resources: ResourceOut[]
  learning_card_id: number | null
  latest_research_job_id: number | null
}

export interface LearningCardOut {
  id: number
  item_id: number
  status: string
  overview: string
  why_it_matters: string
  goals: string[]
  prerequisites: string[]
  steps: string[]
  practices: string[]
  recommended_questions: string[]
  resources: ResourceOut[]
  error: string | null
  model_config_id: number | null
  model_config_version: number | null
  generation: number
  created_at: string
  updated_at: string
}

export interface ResearchJobOut {
  id: number
  item_id: number
  question: string
  mode: string
  status: string
  error: string | null
  progress: number
  current_stage: string | null
  model_config_id: number | null
  model_config_version: number | null
  research_model: string | null
  upstream_cancel_status: string | null
  created_at: string
  updated_at: string
}

export interface TaskEventOut {
  stage: string
  status: string
  error: string | null
  created_at: string
}

export interface ResearchJobDetailOut {
  job: ResearchJobOut
  events: TaskEventOut[]
}

export interface CitationOut {
  evidence_id: number
  claim_text: string
  url: string
  title: string
  quote: string | null
  source_type: string
}

export interface ReportOut {
  id: number
  job_id: number
  content_markdown: string
  status: string
  citations: CitationOut[]
  created_at: string
  pdf_url: string | null
  docx_url: string | null
}

export interface ModelConfigOut {
  id: number
  name: string
  provider_type: string
  base_url: string
  api_key_configured: boolean
  fast_model: string
  research_model: string
  enabled: boolean
  is_default: boolean
  timeout_seconds: number
  max_retries: number
  max_tokens: number
  reasoning_effort: 'low' | 'high' | 'max'
  config_version: number
  last_test_status: string
  last_tested_at: string | null
  last_test_error: string | null
  created_at: string
  updated_at: string
}

export interface SubscriptionOut {
  id: number
  entity_id: number | null
  entity_name: string | null
  keyword: string | null
  candidate_id: number | null
  relation: 'include' | 'exclude'
  content_types: string[]
  notify: boolean
}

export interface CandidateOut {
  id: number
  name: string
  candidate_type: string
  aliases: string[]
  confidence: number
  official_homepage: string | null
  github_repo: string | null
  evidence_links: string[]
  related_item_count: number
  independent_source_count: number
  heat_signals: Record<string, unknown>
  heat_score: number
  status: string
  created_at: string
}

export interface WatchRuleOut {
  id: number
  rule_type: string
  rule_value: string
  enabled: boolean
  poll_interval_seconds: number
  daily_search_budget: number
  priority: number
  last_checked_at: string | null
  last_success_at: string | null
  last_error: string | null
}

export interface AdminEntityOut {
  id: number
  name: string
  canonical_key: string
  type: string
  aliases: string[]
  official_homepage: string | null
  docs_url: string | null
  github_repo: string | null
  status: string
  origin: string
  metadata_schema_version: number
  watch_rules: WatchRuleOut[]
}

export interface AdminSourceOut {
  id: number
  name: string
  adapter_type: string
  url: string
  source_tier: string
  default_primary_type: string
  poll_interval_seconds: number
  enabled: boolean
  config: Record<string, unknown>
  last_success_at: string | null
  last_error: string | null
  last_item_count: number
  last_sync_status: string
}

export interface SearchResultOut {
  title: string
  url: string
  snippet: string | null
  source: string | null
  engine: string | null
  published_at: string | null
  in_library: boolean
  item_id: number | null
}

export interface ManualSearchOut {
  query: string
  results: SearchResultOut[]
  total: number
  engine_used: string | null
  degraded: boolean
}

export interface MyReportOut {
  id: number
  job_id: number
  item_id: number
  item_title: string
  question: string
  status: string
  citation_count: number
  pdf_url: string | null
  docx_url: string | null
  created_at: string
}

export interface MyLearningCardOut {
  id: number
  item_id: number
  item_title: string
  status: string
  overview: string
  resource_count: number
  created_at: string
  updated_at: string
}

export interface MyArtifactListOut {
  total: number
  limit: number
  offset: number
  items: (MyReportOut | MyLearningCardOut)[]
}

export interface FavoriteOut {
  id: number
  item_id: number
  item_title: string
  item_url: string
  source: string | null
  published_at: string | null
  created_at: string
}

export interface FavoriteListOut {
  total: number
  limit: number
  offset: number
  items: FavoriteOut[]
}
