import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { useMemo } from 'react'

export default function MarkdownReport({ markdown }: { markdown: string }) {
  const html = useMemo(() => {
    const rendered = marked.parse(markdown, { async: false, gfm: true, breaks: true })
    return DOMPurify.sanitize(rendered, {
      USE_PROFILES: { html: true },
      FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form'],
      FORBID_ATTR: ['onerror', 'onclick', 'onload', 'srcdoc'],
    })
  }, [markdown])
  return <div className="report-body" dangerouslySetInnerHTML={{ __html: html }} />
}
