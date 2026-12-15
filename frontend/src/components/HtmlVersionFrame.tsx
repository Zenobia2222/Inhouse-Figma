import { useMemo } from 'react'
import { api } from '../api'

interface Props {
  pageId: string
  versionNum: number
  entry: string
  title: string
}

/**
 * Loads an imported HTML version directly from the same-origin version file route.
 * Using `src` (not `srcDoc`) keeps relative CSS, images, scripts and `localStorage` behaving as they would in a browser.
 */
export function HtmlVersionFrame({ pageId, versionNum, entry, title }: Props) {
  const src = useMemo(
    () => api.htmlVersionFileUrl(pageId, versionNum, entry),
    [pageId, versionNum, entry],
  )

  return (
    <iframe
      key={src}
      title={title}
      src={src}
      sandbox="allow-scripts allow-forms allow-same-origin"
      style={{ width: '100%', height: '100%', border: 0, background: '#fff' }}
    />
  )
}
