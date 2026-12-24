export function bookingMessage(start) {
  const date = new Date(start)
  if (!start || !Number.isFinite(date.getTime())) throw new Error('予約日時を確認してください。')
  const parts = new Intl.DateTimeFormat('ja-JP', {
    timeZone: 'Asia/Tokyo', year: 'numeric', month: '2-digit', day: '2-digit',
    weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(date)
  const { year, month, day, weekday, hour, minute } = Object.fromEntries(parts.map(p => [p.type, p.value]))
  return `下記の日時でご予約をいただきました。
詳細はアプリからご確認ください。

オプション内容が決まりましたら、アプリから入力をお願いいたします。

日時 : ${year}/${month}/${day}(${weekday}) ${hour}:${minute}`
}
