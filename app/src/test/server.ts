import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'

export const DAEMON_URL = 'http://daemon.test'
export const server = setupServer(
  http.get('*/v1/runtimes/marks', () => HttpResponse.json({ enabled: false, logos: {}, unavailable: [], error: null })),
)
