export { cn } from "cn"

/** ISO 时间 → 北京时间 YYYY-MM-DD HH:mm */
export function formatBeijing(iso: string): string {
  const d = new Date(Date.parse(iso) + 8 * 60 * 60 * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`
}

/** ISO 日期或时间 → 北京时间 YYYY-MM-DD */
export function beijingDay(iso: string): string {
  return formatBeijing(iso).slice(0, 10)
}
