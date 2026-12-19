import { afterEach, expect, it, vi } from 'vitest'
import { imageFilename, prepareStageImage, savePreparedImage } from './image-save'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('builds a safe image filename and appends an extension matching the MIME type when missing', () => {
  expect(imageFilename('Picture 1', 'image/png')).toBe('Picture 1.png')
  expect(imageFilename('photo.jpeg', 'image/jpeg')).toBe('photo.jpeg')
  expect(imageFilename('a/b:c', 'image/webp')).toBe('a-b-c.webp')
  expect(imageFilename('', 'image/svg+xml')).toBe('image.svg')
})

it('prepares a blob image or inline SVG from the stage and falls back to URL when fetch fails', async () => {
  const stage = document.createElement('div')
  const img = document.createElement('img')
  img.src = 'blob:http://localhost/photo'
  img.alt = 'Chart'
  stage.append(img)

  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ blob: async () => new Blob(['png'], { type: 'image/png' }) }))
  const ready = await prepareStageImage(stage, 'Chart')
  expect(ready?.filename).toBe('Chart.png')
  expect(ready?.file?.type).toBe('image/png')

  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('CORS')))
  const fallback = await prepareStageImage(stage, 'Chart')
  expect(fallback).toEqual({ file: null, fallbackUrl: 'blob:http://localhost/photo', filename: 'Chart' })

  const svgStage = document.createElement('div')
  svgStage.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>'
  const svgReady = await prepareStageImage(svgStage, 'Flow')
  expect(svgReady?.filename).toBe('Flow.svg')
  expect(svgReady?.file?.type).toBe('image/svg+xml')
})

it('shares via navigator.share on Apple touch devices and downloads via saveBlob elsewhere', async () => {
  const file = new File(['png'], 'shot.png', { type: 'image/png' })
  const share = vi.fn().mockResolvedValue(undefined)
  const canShare = vi.fn().mockReturnValue(true)
  vi.stubGlobal('navigator', { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', maxTouchPoints: 5, share, canShare })

  await savePreparedImage({ file, fallbackUrl: null, filename: 'shot.png' })
  expect(share).toHaveBeenCalledWith({ files: [file] })

  vi.stubGlobal('navigator', { userAgent: 'Mozilla/5.0 (Linux; Android 15)', maxTouchPoints: 5, share, canShare })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  URL.createObjectURL = vi.fn(() => 'blob:download')
  URL.revokeObjectURL = vi.fn()
  await savePreparedImage({ file, fallbackUrl: null, filename: 'shot.png' })
  expect(share).toHaveBeenCalledTimes(1)
  expect(click).toHaveBeenCalledTimes(1)
})
