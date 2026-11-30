// 仅用于上传/会话等时间戳；法律发布日期和施行日期不经过时区转换。
export function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour12: false,
  });
}
