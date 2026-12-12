/** Lets the interface run in a plain browser, for contributors.
 *
 *  `window.studio` is injected by Electron's preload. Open the Vite dev
 *  server directly — which is what the Docker `ui` service serves — and it
 *  does not exist, so the first click on anything native throws.
 *
 *  This installs a stand-in that says what it cannot do instead of failing
 *  silently. Everything that matters for interface work still functions,
 *  because that all goes over HTTP to the engine, not through Electron.
 *
 *  Never active under Electron: the real preload sets window.studio before
 *  any of this runs, and it is left strictly alone.
 */

function pick(accept: string, multiple = false): Promise<File[]> {
  return new Promise(resolve => {
    const el = document.createElement('input'); el.type = 'file'; el.accept = accept; el.multiple = multiple
    el.onchange = () => resolve(Array.from(el.files ?? [])); el.oncancel = () => resolve([]); el.click()
  })
}
async function upload(file: File): Promise<string> {
  const r = await fetch(`/browser/upload?name=${encodeURIComponent(file.name)}`, {method:'POST', body:file})
  if (!r.ok) throw new Error(await r.text()); return (await r.json()).path as string
}
async function files(accept: string, multi = false): Promise<string[]> {
  try { const selected = await pick(accept, multi); const paths: string[] = []; for (const f of selected) paths.push(await upload(f)); return paths }
  catch(e) { window.alert(String(e)); return [] }
}
function external(url: string): boolean {
  try { if (!['https:', 'http:'].includes(new URL(url).protocol)) return false; window.open(url,'_blank','noopener'); return true }
  catch { return false }
}
export function installBrowserShim(): void {
  if (window.studio) return
  window.studio = {
    platform:'browser',
    pickAudioFile:async()=> (await files('.mp3,.wav,.m4a,.aac,.ogg,.flac'))[0] ?? null,
    pickVideoFile:async()=> (await files('.mp4,.mov,.mkv,.webm,.avi,.m4v,.ts'))[0] ?? null,
    pickVideoFiles:()=>files('.mp4,.mov,.mkv,.webm,.avi,.m4v,.ts',true),
    pickImageFile:async()=> (await files('.png,.jpg,.jpeg,.webp,.gif'))[0] ?? null,
    pickThumbnailImage:async()=> {
      const f=(await pick('image/png,image/jpeg,image/webp'))[0]; if(!f)return null
      if(f.size>2*1024*1024)return {error:'Max. 2 MB'}
      const data=await new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=reject;reader.readAsDataURL(f)})
      return {name:f.name,data}
    },
    readClipboardKey:async()=>'',
    getDownloadsPath:async()=>{const r=await fetch('/browser/downloads');return (await r.json()).path},
    pickFolder:async()=>window.prompt('Exportordner auf dem Server (absoluter Pfad):',await window.studio.getDownloadsPath()) || null,
    openDonateWindow:async()=>{external('https://paypal.me/clipsstudio')},
    openExternal:async(url)=>external(url),
    openPluginLink:async(url)=>window.confirm(`Link öffnen? ${url}`)&&external(url),
    openCatalogLink:async(url)=>window.confirm(`Link öffnen? ${url}`)&&external(url),
    pickPluginFolder:async()=>window.prompt('Plugin-Ordner auf dem Server (absoluter Pfad):') || null,
    pluginSession:async()=>{const r=await fetch('/browser/session',{cache:'no-store'});if(!r.ok)throw new Error('Session fehlt');return (await r.json()).secret},
    notify:async(title,body)=>{if('Notification' in window && Notification.permission==='granted'){new Notification(title,{body});return true}return false},
    update:{check:async()=>({ok:false,reason:'browser'}),download:async()=>({ok:false}),install:async()=>({ok:false}),skip:async()=>({ok:false}),prefs:async()=>({channel:'stable'}),openStore:async()=>({ok:false}),onState:()=>()=>undefined}
  }
}
