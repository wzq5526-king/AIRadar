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
  score: number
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
  goals: string[]
  prerequisites: string[]
  steps: string[]
  practices: string[]
  recommended_questions: string[]
  resources: ResourceOut[]
  error: string | null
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
}
