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

/** 北京时间墙钟值（时间选择器给出的 YYYY-MM-DDTHH:mm[:ss]）→ ISO 时刻。页面按北京时间展示时刻，输入也按北京时间解释，不随浏览器时区变化 */
export function beijingToIso(wall: string): string {
  const [date = '', clock = ''] = wall.split('T')
  const [hour, minute, second = '0'] = clock.split(':')
  const utc = Date.UTC(Number(date.slice(0, 4)), Number(date.slice(5, 7)) - 1, Number(date.slice(8, 10)), Number(hour), Number(minute), Number(second))
  return new Date(utc - 8 * 60 * 60 * 1000).toISOString()
}
