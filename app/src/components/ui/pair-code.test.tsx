import { render, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Input } from './input'
import { QR_MAX_PX, QR_MIN_PX, QrCode, codeInk, qrSide } from './pair-code'

it('a QR is never under 240 px where it fits, grows with the short side, and never fills the screen', () => {
  expect(QR_MIN_PX).toBe(240)
  expect(qrSide({ width: 1100, height: 700 })).toBe(315) // a car's screen
  expect(qrSide({ width: 1280, height: 800 })).toBe(360) // a desktop
  expect(qrSide({ width: 368, height: 800 })).toBe(240) // a phone: the minimum
  expect(qrSide({ width: 1280, height: 480 })).toBe(240) // a wide, short car screen
  expect(qrSide({ width: 2560, height: 1440 })).toBe(QR_MAX_PX)
  expect(qrSide({ width: 250, height: 500 })).toBe(218) // too narrow for the minimum: what there is
  for (const [width, height] of [
    [1100, 700],
    [1280, 800],
    [1920, 1080],
    [800, 1280],
  ]) {
    const side = qrSide({ width, height })
    expect(side).toBeGreaterThanOrEqual(QR_MIN_PX)
    expect(side).toBeLessThanOrEqual(Math.min(width, height) * 0.6)
  }
})

it('QrCode draws its text as an image of the viewport size, with its label', async () => {
  Object.assign(window, { innerWidth: 1280, innerHeight: 800 })
  render(<QrCode text="https://build-box.example/pair/approve#r=a&s=b" label="QR to scan" />)
  const qr = await waitFor(() => {
    const img = screen.getByRole('img', { name: 'QR to scan' })
    expect(img.tagName).toBe('IMG')
    return img
  })
  expect(qr).toHaveAttribute('width', '360')
  expect(qr.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
})

it('Input `code` is centred, spaced machine text; big for a page’s one field', () => {
  render(<Input aria-label="code" code="big" />)
  expect(screen.getByLabelText('code').className).toMatch(/font-mono/)
  expect(screen.getByLabelText('code').className).toMatch(/h-12/)
  expect(codeInk.hero).toMatch(/font-mono/)
})
