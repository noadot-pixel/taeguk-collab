/** What the userscript build, the extension manifest, and the dev tools agree on. */

export const REPOSITORY_URL = 'https://github.com/mia-cx/Caelestis'

/**
 * Where userscript managers install and update from.
 *
 * taeguk-collab: each deployment serves its own reviewed build, so the installer URL is the
 * deployment's own origin (`USERSCRIPT_INSTALLER_URL`, set by the Docker build) instead of the
 * upstream GitHub release. Without it the upstream URL is kept, for local development.
 */
export const INSTALLER_URL =
  process.env.USERSCRIPT_INSTALLER_URL ||
  `${REPOSITORY_URL}/releases/latest/download/caelestis.user.js`

/**
 * Asked by the running userscript whether a newer release exists.
 *
 * taeguk-collab: empty unless `USERSCRIPT_RELEASE_API_URL` is set, which disables the upstream
 * release check; userscript managers still update from `INSTALLER_URL`.
 */
export const LATEST_RELEASE_API_URL = process.env.USERSCRIPT_RELEASE_API_URL ?? ''

/** Every page Caelestis runs on. */
export const WPLACE_MATCH = 'https://wplace.live/*'

/**
 * The built userscript. Release tooling (`.github/scripts/prepare-userscript-release.mjs`, the
 * userscript CI artifact) reads this path and publishes it as `caelestis.user.js`.
 */
export const USERSCRIPT_BUNDLE = 'dist/wplace-template-server.user.js'
