export interface TikTokItem {
  clip_id: number; title: string; caption: string; status: string; options: string; video_id: string; error: string
}
export interface TikTokState {
  installed: boolean; activity: string; notice: string; accounts: {name: string; status: string}[]; items: TikTokItem[]
}
export async function tikTokRequest<T>(path = '', method = 'GET', body?: unknown): Promise<T> {
  const res = await fetch('/tiktok-manager' + path, { method, headers: {'Content-Type':'application/json','X-LocalShorts-TikTok':'1'}, ...(body === undefined ? {} : {body:JSON.stringify(body)}) })
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : `TikTok Manager: HTTP ${res.status}`)
  }
  return res.json() as Promise<T>
}
export const tikTokLocal = (): boolean => ['localhost','127.0.0.1','[::1]'].includes(window.location.hostname)
