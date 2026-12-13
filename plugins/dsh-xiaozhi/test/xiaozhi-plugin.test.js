import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import test from 'node:test'

import { XiaozhiGatewayClient } from '../src/client.js'

test('XiaozhiGatewayClient bridges devices, hardware MCP calls, camera photo, notify, and pairing', async () => {
  const requests = []
  const server = createServer(async (req, res) => {
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    const bodyText = Buffer.concat(chunks).toString('utf-8')
    const body = bodyText ? JSON.parse(bodyText) : null
    requests.push({
      method: req.method,
      url: req.url,
      auth: req.headers.authorization,
      body,
    })

    res.setHeader('Content-Type', 'application/json')
    if (req.url === '/v1/xiaozhi/devices') {
      res.end(JSON.stringify({
        pairing_mode: 'code',
        online_count: 1,
        total_count: 2,
        pending_activations: [{ device_id: '02:00:00:00:00:02', code: '842910' }],
        devices: [
          {
            device_id: '02:00:00:00:00:01',
            label: '客厅小智',
            room: '客厅',
            online: true,
            tools: [
              { name: 'self.audio_speaker.set_volume' },
              { name: 'self.camera.take_photo' },
            ],
          },
        ],
      }))
      return
    }
    if (req.url?.endsWith('/mcp/call')) {
      res.end(JSON.stringify({ ok: true, tool: body.name, arguments: body.arguments }))
      return
    }
    if (req.url?.endsWith('/notify')) {
      res.end(JSON.stringify({ ok: true, emotion: body.emotion, audio_sent: body.speak }))
      return
    }
    if (req.url === '/v1/xiaozhi/approve') {
      res.end(JSON.stringify({ ok: true, device: { device_id: '02:00:00:00:00:02', label: body.label } }))
      return
    }
    res.statusCode = 404
    res.end(JSON.stringify({ detail: 'not found' }))
  })

  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address()

  try {
    const client = new XiaozhiGatewayClient({
      gatewayUrl: `http://127.0.0.1:${port}`,
      token: 'unit-token',
    })

    const fleet = await client.listDevices()
    assert.equal(fleet.online_count, 1)

    const prompt = client.promptText()
    assert.match(prompt, /客厅/)
    assert.match(prompt, /self\.audio_speaker\.set_volume/)
    assert.match(prompt, /842910/)

    const volRes = await client.callTool({
      deviceId: '客厅',
      toolName: 'self.audio_speaker.set_volume',
      args: { volume: 55 },
    })
    assert.equal(volRes.ok, true)
    assert.deepEqual(volRes.arguments, { volume: 55 })

    const photoRes = await client.takePhoto({ question: '我手里拿的是什么？' })
    assert.equal(photoRes.tool, 'self.camera.take_photo')

    const notifyRes = await client.notifyDevice({
      deviceId: '02:00:00:00:00:01',
      message: '外卖到啦',
      title: '提醒',
      emotion: 'delicious',
    })
    assert.equal(notifyRes.emotion, 'delicious')

    const approveRes = await client.approveDevice({
      identifier: '842910',
      label: '卧室小智',
      room: '卧室',
    })
    assert.equal(approveRes.ok, true)
    assert.ok(requests.every(r => r.auth === 'Bearer unit-token'))
  } finally {
    await new Promise(resolve => server.close(resolve))
  }
})
