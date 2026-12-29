export function formatTime(iso: string) {
  // Backend timestamps are UTC; SQLite returns them without a zone suffix.
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`)
  return d.toLocaleString()
}
