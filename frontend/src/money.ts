// Tiny amounts must not read as zero: a key over a $0.00002 budget showed "$0.0000" (seen on a real install)
export const usd = (v: number | null | undefined, unknown = '—'): string => {
  if (v === null || v === undefined) return unknown
  if (v === 0) return '$0'
  if (Math.abs(v) < 0.0001) return `$${v.toFixed(Math.min(12, 1 - Math.floor(Math.log10(Math.abs(v)))))}`      // two significant digits
  return `$${v.toFixed(v < 1 ? 4 : 2)}`
}
