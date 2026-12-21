import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { safeInternalNext } from '../src/utils/safeInternalNext.js'

const root = fileURLToPath(new URL('../', import.meta.url))
const read = relativePath => readFileSync(path.join(root, relativePath), 'utf8')

function cssBlock(source, selectorPattern) {
  const match = source.match(new RegExp(`${selectorPattern}\\s*\\{([^}]*)\\}`, 's'))
  assert.ok(match, `Expected CSS rule matching ${selectorPattern}`)
  return match[1]
}

test('PublicBooking cast cards constrain width and truncate long cast names cleanly on mobile', () => {
  const source = read('src/pages/public/PublicBooking.vue')
  const card = cssBlock(source, '\\.cast-card')
  assert.match(card, /\bwidth:\s*100%/)
  assert.match(card, /\bmin-width:\s*0/)
  assert.match(card, /\bmax-width:\s*100%/)
  assert.match(card, /\boverflow:\s*hidden/)

  const content = cssBlock(source, '\\.cast-card__content')
  assert.match(content, /\bwidth:\s*100%/)
  assert.match(content, /\bmax-width:\s*100%/)
  assert.match(content, /\bmin-width:\s*0/)
  assert.match(content, /\boverflow:\s*hidden/)

  const strong = cssBlock(source, '\\.cast-card__content\\s+strong')
  assert.match(strong, /\bdisplay:\s*block/)
  assert.match(strong, /\bwidth:\s*100%/)
  assert.match(strong, /\bmax-width:\s*100%/)
  assert.match(strong, /\boverflow:\s*hidden/)
  assert.match(strong, /\btext-overflow:\s*ellipsis/)
  assert.match(strong, /\bwhite-space:\s*nowrap/)

  assert.match(source, /@media\s*\(min-width:\s*640px\)\s*\{[\s\S]*?\.cast-card__content\s*\{[^}]*\bflex:\s*1\s+1\s+0%/)
})

test('Operator Dashboard mobile tabs use non-overlapping 2-column grid up to 640px', () => {
  const source = read('src/pages/op/Dashboard.vue')
  assert.doesNotMatch(source, /grid-template-columns:\s*repeat\(4,\s*minmax\(0,\s*1fr\)\)/)

  const mobileMedia = source.match(/@media\s*\(max-width:\s*640px\)\s*\{([\s\S]*?)\n\}/)
  assert.ok(mobileMedia, 'Expected @media (max-width: 640px) block in Dashboard.vue')
  assert.match(mobileMedia[1], /\.dashboard-tabs\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/)
  assert.match(mobileMedia[1], /\.dashboard-tabs\s+button\s*\{[^}]*\bmin-width:\s*0/)
  assert.match(mobileMedia[1], /\.dashboard-tabs\s+button\s*\{[^}]*\bwhite-space:\s*normal/)
  assert.match(mobileMedia[1], /\.dashboard-tabs\s+button\s*\{[^}]*\boverflow-wrap:\s*anywhere/)
})

test('Staging banner height custom property offsets fixed drawers, sidebars, modals, and sticky headers', () => {
  const appSource = read('src/App.vue')
  assert.match(appSource, /--staging-banner-height:\s*0px/)
  assert.match(appSource, /\.app-root\.has-staging-banner\s*\{[^}]*--staging-banner-height:\s*28px/)
  assert.match(appSource, /classList\.toggle\('is-staging-env',\s*isStaging\)/)

  const themeSource = read('src/assets/css/components/_theme.scss')
  assert.match(themeSource, /--staging-banner-height:\s*0px/)
  assert.match(themeSource, /:root\.is-staging-env\s*\{[^}]*--staging-banner-height:\s*28px/)

  const scheduleSource = read('src/pages/op/Schedule.vue')
  assert.match(scheduleSource, /\.schedule-create-drawer\s*\{[^}]*top:\s*var\(--staging-banner-height,\s*0px\)/)
  assert.match(scheduleSource, /\.schedule-create-drawer__panel\s*\{[^}]*height:\s*calc\(100dvh\s*-\s*var\(--staging-banner-height,\s*0px\)\)/)

  const publicBookingSource = read('src/pages/public/PublicBooking.vue')
  assert.match(publicBookingSource, /\.public-header\s*\{[^}]*top:\s*var\(--staging-banner-height,\s*0px\)/)

  const layoutSource = read('src/assets/css/components/_layout.scss')
  assert.match(layoutSource, /\.sidebar\s*\{[\s\S]*?top:\s*var\(--staging-banner-height,\s*0px\)/)
  assert.match(layoutSource, /\.app-header\s*\{[\s\S]*?top:\s*var\(--staging-banner-height,\s*0px\)/)
  assert.match(layoutSource, /&-header\s*\{[\s\S]*?top:\s*var\(--staging-banner-height,\s*0px\)/)
  assert.match(layoutSource, /\.modal\s*\{[\s\S]*?top:\s*var\(--staging-banner-height,\s*0px\)/)
})

test('Netlify headers script preserves strict script-src self without unsafe-inline or unsafe-eval', () => {
  const redirectsScript = read('scripts/write-netlify-redirects.mjs')
  assert.match(redirectsScript, /"script-src 'self'"/)
  assert.doesNotMatch(redirectsScript, /script-src[^"]*'unsafe-inline'/)
  assert.doesNotMatch(redirectsScript, /script-src[^"]*'unsafe-eval'/)
})

test('safeInternalNext sanitizes login next query targets across Login, CastLogin, and CuLogin', () => {
  assert.equal(safeInternalNext('/op/schedule?date=2026-12-21', '/op/dashboard'), '/op/schedule?date=2026-12-21')
  assert.equal(safeInternalNext('/s/tokyo/mypage#fav', '/cu/mypage'), '/s/tokyo/mypage#fav')
  assert.equal(safeInternalNext('//evil.example', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('///evil.example', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('/\\evil.example', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('/op\\evil.example', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('https://evil.example', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('javascript:alert(1)', '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext(['/op/schedule', '//evil.example'], '/op/dashboard'), '/op/dashboard')
  assert.equal(safeInternalNext('', '/cast/mypage'), '/cast/mypage')
  assert.equal(safeInternalNext(undefined, '/cast/mypage'), '/cast/mypage')

  for (const loginPage of ['src/pages/op/Login.vue', 'src/pages/cast/CastLogin.vue', 'src/pages/cu/CuLogin.vue']) {
    const source = read(loginPage)
    assert.match(source, /safeInternalNext\(route\.query\.next,/)
    assert.doesNotMatch(source, /router\.(push|replace)\(route\.query\.next\b/)
  }
})
