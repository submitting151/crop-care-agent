import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const { CROP_API_TARGET } = loadEnv(mode, process.cwd(), 'CROP_')
  const proxy = {
    '/api': {
      target: CROP_API_TARGET || 'http://127.0.0.1:8000',
      rewrite: (path: string) => path.replace(/^\/api(?=\/)/, ''),
    },
  }

  return {
    plugins: [react(), {
      name: 'field-station-offline',
      apply: 'build',
      enforce: 'post',
      generateBundle(_, bundle) {
        const assets = Object.keys(bundle).filter(name => name.startsWith('assets/'))
        const version = assets.find(name => name.endsWith('.js')) || 'app'
        this.emitFile({ type:'asset', fileName:'station-sw.js', source:
          `const name=${JSON.stringify('station-ui:'+version)}, paths=${JSON.stringify(['/index.html',...assets.map(name=>'/'+name)])};
          self.addEventListener('install',event=>event.waitUntil(caches.open(name).then(cache=>cache.addAll(paths))));
          self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const key of await caches.keys()) if(key.startsWith('station-ui:') && key!==name) await caches.delete(key); await self.clients.claim()})()));
          self.addEventListener('fetch',event=>{const req=event.request,url=new URL(req.url);
            if(req.method!=='GET'||url.origin!==location.origin||url.pathname.startsWith('/api/'))return;
            if(req.mode==='navigate')event.respondWith(fetch(req).catch(()=>caches.open(name).then(c=>c.match('/index.html'))));
            else if(paths.includes(url.pathname))event.respondWith(caches.open(name).then(async c=>(await c.match(url.pathname))||fetch(req)));
          });` })
      },
    }],
    server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy },
    preview: { host: '127.0.0.1', proxy },
  }
})
