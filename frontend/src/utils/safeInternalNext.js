export function safeInternalNext(rawNext, fallback = '/') {
  if (typeof rawNext !== 'string') return fallback
  const trimmed = rawNext.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || trimmed.startsWith('/\\')) {
    return fallback
  }
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return fallback
  const pathPart = trimmed.split(/[?#]/, 1)[0]
  if (pathPart.includes('\\')) return fallback
  try {
    const resolved = new URL(trimmed, 'https://roomink.local')
    if (resolved.origin !== 'https://roomink.local') return fallback
    if (!resolved.pathname.startsWith('/') || resolved.pathname.startsWith('//')) return fallback
  } catch {
    return fallback
  }
  return trimmed
}
