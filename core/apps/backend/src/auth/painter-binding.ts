// taeguk-collab addition to Caelestis. This file is subject to the MCX License (mia.cx), v1.0;
// see core/LICENSE.
import type { Caller } from './middleware.js'

/**
 * Upstream Caelestis takes the painter identity (`painterId`, `actor`) a client sends at face
 * value, so any token holder can claim to be any Wplace account. Here a token can be bound to
 * one Wplace account through its label: the Discord bot mints member tokens labelled
 * `name#id [wplace:<id>]` only after verifying that the member owns that account.
 *
 * The label carries the binding, not a new column, so the database schema stays identical to
 * upstream and upstream migrations keep applying cleanly.
 */
const BINDING = /\[wplace:(\d{1,15})\]\s*$/

/** The Wplace account a token label binds to, or null for an unbound label. */
export const boundWplaceUserId = (label: string | undefined): number | null => {
  const match = label === undefined ? null : BINDING.exec(label)
  if (match === null) return null
  const id = Number(match[1])
  return Number.isSafeInteger(id) ? id : null
}

const env = (name: string): string | undefined =>
  (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env?.[name]

/**
 * Null when `caller` may act as `wplaceUserId`, otherwise the reason it may not.
 *
 * The operator secret (`ADMIN_TOKEN`) has no stored row and so no label; it stays unrestricted.
 * Unbound stored tokens are refused only when `REQUIRE_PAINTER_BINDING=true`.
 */
export const painterBindingError = (caller: Caller, wplaceUserId: number): string | null => {
  if (caller.token === null) return null
  const bound = boundWplaceUserId(caller.token.label)
  if (bound === null)
    return env('REQUIRE_PAINTER_BINDING') === 'true'
      ? 'This token is not bound to a Wplace account'
      : null
  return bound === wplaceUserId ? null : 'This token is bound to a different Wplace account'
}
