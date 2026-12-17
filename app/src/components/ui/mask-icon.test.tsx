import { render } from '@testing-library/react'
import { expect, it } from 'vitest'
import { MaskIcon } from './mask-icon'

it('draws the image as a mask over the text colour, hidden from screen readers, in the box it is given', () => {
  const { container } = render(<MaskIcon url="blob:http://app.example/1" className="size-3.5" />)
  const icon = container.firstElementChild as HTMLElement
  expect(icon.tagName).toBe('SPAN')
  expect(icon).toHaveAttribute('aria-hidden', 'true')
  expect(icon).toHaveClass('bg-current', 'size-3.5')
  expect(icon.style.maskImage || icon.style.webkitMaskImage).toBe('url("blob:http://app.example/1")')
  expect(container.querySelector('svg, img, script')).toBeNull() // never the image's markup
})

it('cannot be led out of its url()', () => {
  const { container } = render(<MaskIcon url={'blob:x") red; background: url("y'} />)
  const icon = container.firstElementChild as HTMLElement
  expect(icon.style.maskImage || icon.style.webkitMaskImage).toBe('url("blob:x) red; background: url(y")')
})
