import { describe, expect, it } from 'vitest'
import { feedSearchParams, parseFeedFilters } from './feedQuery'

describe('feed URL filters', () => {
  it('round-trips channels, filters, sorting, search and page', () => {
    const original = new URLSearchParams(
      'channel=workflow&primary_type=project&event_type=release&time_range=7d&sort=recommended&keyword=dify&page=3',
    )
    const filters = parseFeedFilters(original)
    expect(filters.channel).toBe('workflow')
    expect(filters.page).toBe(3)
    expect(feedSearchParams(filters).get('keyword')).toBe('dify')
    expect(feedSearchParams(filters).get('sort')).toBe('recommended')
    expect(parseFeedFilters(feedSearchParams(filters))).toEqual(filters)
  })

  it('falls back to safe defaults for invalid values', () => {
    const filters = parseFeedFilters(new URLSearchParams('channel=unknown&time_range=forever&page=-4'))
    expect(filters.channel).toBe('all')
    expect(filters.time_range).toBe('all')
    expect(filters.page).toBe(1)
  })
})
