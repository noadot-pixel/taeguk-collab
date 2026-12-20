// taeguk-collab addition. Subject to the MCX License (mia.cx), v1.0; see core/LICENSE.
import { afterEach, describe, expect, it } from 'vitest'
import type { Caller } from './middleware.js'
import { boundWplaceUserId, painterBindingError } from './painter-binding.js'

const callerWithLabel = (label: string | null): Caller =>
  ({
    scope: 'report',
    token:
      label === null
        ? null
        : { tokenHash: 'a'.repeat(64), label, scope: 'report', createdWithToken: 'b'.repeat(64), createdAt: 0 },
    tokenHash: 'a'.repeat(64),
    canSeeDrafts: false,
  }) as unknown as Caller

describe('boundWplaceUserId', () => {
  it('reads the trailing binding tag', () => {
    expect(boundWplaceUserId('홍길동#123 [wplace:123]')).toBe(123)
    expect(boundWplaceUserId('name [wplace:42]  ')).toBe(42)
  })
  it('ignores labels without a trailing tag', () => {
    expect(boundWplaceUserId('plain label')).toBeNull()
    expect(boundWplaceUserId('[wplace:7] not at the end')).toBeNull()
    expect(boundWplaceUserId(undefined)).toBeNull()
  })
})

describe('painterBindingError', () => {
  afterEach(() => {
    delete process.env.REQUIRE_PAINTER_BINDING
  })
  it('lets a bound token act only as its own account', () => {
    const caller = callerWithLabel('a#5 [wplace:5]')
    expect(painterBindingError(caller, 5)).toBeNull()
    expect(painterBindingError(caller, 6)).not.toBeNull()
  })
  it('leaves the operator secret unrestricted', () => {
    process.env.REQUIRE_PAINTER_BINDING = 'true'
    expect(painterBindingError(callerWithLabel(null), 99)).toBeNull()
  })
  it('refuses unbound stored tokens only when binding is required', () => {
    const caller = callerWithLabel('legacy token')
    expect(painterBindingError(caller, 1)).toBeNull()
    process.env.REQUIRE_PAINTER_BINDING = 'true'
    expect(painterBindingError(caller, 1)).not.toBeNull()
  })
})
