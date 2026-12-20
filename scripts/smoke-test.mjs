import http from "node:http"
// 배포 직후 점검: 토큰-계정 묶기가 실제로 동작하는지 백엔드 안에서 확인한다.
//   docker compose exec -T backend node --input-type=module - < scripts/smoke-test.mjs
// 시험용 토큰은 만들고 끝나면 회수한다.
const base = `http://127.0.0.1:${process.env.PORT}/backend/v1`
const admin = { authorization: `Bearer ${process.env.ADMIN_TOKEN}`, 'content-type': 'application/json' }

const mint = async (label) => {
  const r = await fetch(`${base}/admin/tokens`, { method: 'POST', headers: admin, body: JSON.stringify({ label, scope: 'report' }) })
  if (r.status !== 201) throw new Error(`mint ${r.status}`)
  return r.json()
}
const revoke = (hash) => fetch(`${base}/admin/tokens/${hash}`, { method: 'DELETE', headers: admin })

// UUIDv7 형태의 clientId
const uuidv7 = () => {
  const b = crypto.getRandomValues(new Uint8Array(16))
  const t = BigInt(Date.now())
  for (let i = 0; i < 6; i++) b[i] = Number((t >> BigInt(8 * (5 - i))) & 0xffn)
  b[6] = (b[6] & 0x0f) | 0x70
  b[8] = (b[8] & 0x3f) | 0x80
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

// fetch는 Upgrade 헤더를 막으므로 http로 웹소켓 핸드셰이크를 직접 보낸다. 101이면 접속 허용.
const presence = (token, painterId) =>
  new Promise((resolve, reject) => {
    const season = process.env.SEASON ?? '0'
    const q = new URLSearchParams({ season, painterId: String(painterId), painterName: 'smoke', clientId: uuidv7() })
    const req = http.request(`${base}/telemetry/presence?${q}`, {
      headers: {
        connection: 'Upgrade',
        upgrade: 'websocket',
        'sec-websocket-version': '13',
        'sec-websocket-key': Buffer.from(crypto.getRandomValues(new Uint8Array(16))).toString('base64'),
        'sec-websocket-protocol': 'caelestis.presence.v1',
        authorization: `Bearer ${token}`,
      },
    })
    req.on('upgrade', (res, socket) => {
      socket.destroy()
      resolve(res.statusCode)
    })
    req.on('response', (res) => {
      res.resume()
      resolve(res.statusCode)
    })
    req.on('error', reject)
    req.end()
  })

let failed = 0
const expect = (name, ok, detail) => {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? ` (${detail})` : ''}`)
  if (!ok) failed++
}

const health = await fetch(`http://127.0.0.1:${process.env.PORT}/health/ready`)
expect('backend ready', health.ok, health.status)

const bound = await mint('smoke#111 [wplace:111]')
const unbound = await mint('smoke unbound')
try {
  const other = await presence(bound.token, 222)
  expect('bound token refused as another account', other === 403, other)
  const own = await presence(bound.token, 111)
  expect('bound token accepted as its own account', own !== 403 && own !== 401, own)
  const loose = await presence(unbound.token, 111)
  const required = process.env.REQUIRE_PAINTER_BINDING === 'true'
  expect(`unbound token ${required ? 'refused' : 'accepted'}`, required ? loose === 403 : loose !== 403, loose)
} finally {
  await revoke(bound.tokenHash)
  await revoke(unbound.tokenHash)
}
const after = await presence(bound.token, 111)
expect('revoked token refused', after === 401 || after === 403, after)
process.exit(failed ? 1 : 0)
