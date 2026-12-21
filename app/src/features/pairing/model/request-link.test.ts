import { expect, it } from 'vitest'
import { buildApproveLink, formatShortCode, isWholeShortCode, parseApproveHash, parseApproveLink, shortCodeChars } from './request-link'

it('builds the QR link with everything in the fragment, and reads it back', () => {
  const link = buildApproveLink('https://build-box.example/', 'req-1', 'secret-xxxxxxxxxxxx')
  expect(link).toBe('https://build-box.example/pair/approve#r=req-1&s=secret-xxxxxxxxxxxx&u=https%3A%2F%2Fbuild-box.example')
  expect(new URL(link).search).toBe('')
  expect(parseApproveLink(link)).toEqual({ id: 'req-1', secret: 'secret-xxxxxxxxxxxx', askedAt: 'https://build-box.example' })
  expect(parseApproveHash('#r=a&s=b')).toEqual({ id: 'a', secret: 'b', askedAt: undefined })
})

it('reads only approve links', () => {
  expect(parseApproveLink('https://build-box.example/pair#c=CODE')).toBeNull()
  expect(parseApproveLink('https://build-box.example/pair/approve')).toBeNull()
  expect(parseApproveLink('https://build-box.example/pair/approve#r=only-an-id')).toBeNull()
  expect(parseApproveLink('not a link')).toBeNull()
})

it('a typed short code: upper-cased, the alphabet only, the dash after four', () => {
  expect(formatShortCode('k7qm')).toBe('K7QM')
  expect(formatShortCode('k7qm3')).toBe('K7QM-3')
  expect(formatShortCode('K7QM - 3XRP')).toBe('K7QM-3XRP')
  expect(formatShortCode('K7QM-3XRPEXTRA')).toBe('K7QM-3XRP')
  expect(shortCodeChars('O0I1-k7')).toBe('K7')
  expect(isWholeShortCode('K7QM-3XR')).toBe(false)
  expect(isWholeShortCode('k7qm3xrp')).toBe(true)
})
