import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Vite 설정. 개발 중에는 /api 요청을 FastAPI(8282)로 넘겨 CORS 문제를 피한다.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // 같은 망의 다른 기기에서도 개발 서버 접속 허용
    proxy: {
      '/api': `http://127.0.0.1:${process.env.WIFI_FAST_PORT ?? 8282}`, // dev.sh가 실제 포트를 넘겨줌
    },
  },
})
