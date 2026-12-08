import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { MAX_LOGIN_INPUT } from './use-account-login'

it('limits the login code as the contract does', () => {
  const contract = JSON.parse(readFileSync('../openapi.json', 'utf8')) // vitest runs in app/
  expect(contract.components.schemas.LoginInput.properties.text.maxLength).toBe(MAX_LOGIN_INPUT)
})
