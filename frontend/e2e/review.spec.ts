import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// Seeded by tests/e2e_seed.py: the scripted 8-page report, paused for the reviewer (see playwright.review.config.ts).
const ISSUER = 'E2E review fixture'
const d = (subject: string, action: string, rationale = '', extra: object = {}) => ({ subject, action, rationale, ...extra })
const split = (...parts: [string, string][]) => parts.map(([policy_id, share]) => ({ policy_id, share }))

test('Admin receives new budget alerts without reloading or repeating model checks', async ({ page, request }) => {
  // Only the model probe is intercepted: receiving and persisting the webhook uses the real backend.
  let probes = 0
  await page.route('**/api/gateway/model-check', route => {
    probes++
    return route.fulfill({ json: { model: 'claude-haiku-5-5', healthy: true, error: null, checked_at: new Date().toISOString() } })
  })
  await page.route('**/api/health', async route => {
    const response = await route.fetch()
    const health = await response.json()
    await route.fulfill({ json: { ...health, gateway_reachable: true, model_calls_enabled: true } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Admin', exact: true }).click()
  await expect.poll(() => probes).toBeGreaterThan(0)
  const initialProbes = probes
  const sent = await request.post('/api/gateway/alerts', { data: {
    event: 'budget_crossed', spend: 5, max_budget: 5, key_alias: 'bursa-backend',
  } })
  expect(sent.status()).toBe(204)
  await expect(page.getByRole('link', { name: 'Budget alert', exact: true })).toHaveAttribute('title', /Budget used up/, { timeout: 15000 })
  expect(probes).toBe(initialProbes)
})

test('review in the browser, accept, freeze, replay, timeline and dossier', async ({ page, request }) => {
  const list = await (await request.get('/api/assessments')).json()
  const seeded = list.find((a: { metadata: { issuer: string }; status: string }) => a.metadata.issuer === ISSUER && a.status === 'ready_for_review')
  expect(seeded).toBeTruthy()
  const base = `/api/assessments/${seeded.id}`

  // Most decisions go through the API (the same ones as tests/test_review.py); the rest are made by clicking on the Consumer page.
  const ledger = await (await request.get(`${base}/ledger`)).json()
  const decided = await request.post(`${base}/ledger`, { data: { based_on_revision: ledger.revision, decisions: [
    ...[1, 2, 3, 6].map(i => d(`fact:F${i}`, 'accept')), d('treatment:F2', 'accept'), d('treatment:F3', 'accept', 'Associate manages malls (page 2).'),
    d('treatment:F6', 'correct', 'The quoted shares are not Shariah-compliant.', { allocations: split(['SC-BI-NONCOMPLIANT-INVESTMENT', '1']) }),
    d('question:Q1', 'close', 'Company confirmed RM800k of the rent is from cinema tenants.')] } })
  expect(decided.ok()).toBeTruthy()

  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Consumer', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: new RegExp(ISSUER) }).first().click()
  // Consumer: the answer at the top, then tabs; no list of technical views.
  await expect(page.locator('.view-link')).toHaveCount(0)
  await expect(page.getByRole('tab')).toHaveText(['Result', /Check figures/, /Questions/, 'Find in report'])
  await expect(page.getByRole('heading', { name: 'Your check is needed' })).toBeVisible()
  await page.getByRole('button', { name: 'Hide PDF' }).click()
  await page.screenshot({ path: 'test-results/review/m6-consumer-check-needed.png', fullPage: true })

  // Rental income: keep the figure, split it 40% cinema-tenant rent and 60% allowed (percent in, exact shares out).
  await page.getByRole('tab', { name: /Check figures/ }).click()
  const rent = page.getByRole('article', { name: 'Rental income' })
  await rent.getByRole('button', { name: 'Change' }).click()
  await rent.getByLabel('Type of income').first().selectOption('SC-BI-RENT-CINEMA-TENANT')
  await rent.getByLabel('Percent of the figure').first().fill('40')
  await rent.getByRole('button', { name: 'Add a part' }).click()
  await expect(rent.getByLabel('Percent of the figure').nth(1)).toHaveValue('60')
  await rent.getByLabel('Why you changed it').fill('40% of rent is from cinema tenants (lease schedule supplied by the company).')
  await rent.getByRole('button', { name: 'Save change' }).click()
  await expect(rent.getByText('40% of it: Partly not allowed: Rent from cinema tenants (landlord), 65% of it counts')).toBeVisible()
  await expect(rent.getByText('60% of it: Allowed income')).toBeVisible()
  // Interest income: agree with the AI's figure and how it counts.
  const interest = page.getByRole('article', { name: 'Interest income from conventional deposits' })
  await interest.getByRole('button', { name: 'Agree' }).click()
  await expect(interest.locator('.fig-pill')).toHaveText('Checked')
  await page.screenshot({ path: 'test-results/review/m6-consumer-figures.png', fullPage: true })

  // Questions: confirm the cinema-tenant rule applies, and answer the open question.
  await page.getByRole('tab', { name: /Questions/ }).click()
  const rule = page.getByRole('article').filter({ hasText: 'Does this rule apply to this report? Rent from cinema tenants' })
  await rule.getByRole('button', { name: 'Yes, it applies' }).click()
  await rule.getByLabel('Why it applies').fill('Applies to this FY2025 report.')
  await rule.getByRole('button', { name: 'Save' }).click()
  await expect(rule.getByText('Your answer: Yes. Applies to this FY2025 report.')).toBeVisible()
  const question = page.getByRole('article').filter({ hasText: 'RM30k dividend' })
  await question.getByRole('button', { name: 'Answer' }).click()
  await question.getByLabel('Your answer').fill('The quoted shares are not on the SC list.')
  await question.getByRole('button', { name: 'Save' }).click()
  await expect(question.getByText('Your answer: The quoted shares are not on the SC list.')).toBeVisible()
  await expect(page.locator('.case-count')).toHaveCount(0)
  await page.screenshot({ path: 'test-results/review/m6-consumer-questions.png', fullPage: true })

  // Nothing is left; finishing saves version 1 and the answer turns into the result.
  await page.getByRole('tab', { name: 'Result' }).click()
  await expect(page.getByText('Everything is checked. You can finish now.')).toBeVisible()
  await expect(page.locator('.gauge')).toContainText('1.2762%')
  await page.getByRole('button', { name: 'Finish and save result' }).click()
  await expect(page.getByRole('heading', { name: 'Passes' })).toBeVisible({ timeout: 30000 })
  await expect(page.getByText('1.2762% of the company’s income comes from activities that are not allowed. That is under the 5% limit.')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open full report' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Download dossier (JSON)' })).toHaveCount(0)
  await expect(page.getByText(/Ledger revision|Fingerprint|Frozen/)).toHaveCount(0)
  await page.screenshot({ path: 'test-results/review/m6-result-consumer.png', fullPage: true })

  // Admin shows everything else; the choice is remembered after a reload. A budget alert from the gateway
  // (LiteLLM posts it to the backend) shows in the top bar.
  await page.getByRole('button', { name: 'Admin', exact: true }).click()
  expect((await request.post('/api/gateway/alerts', { data: { event: 'threshold_crossed', event_message: 'Key Budget: 15% or less of budget remaining',
    key_alias: 'bursa-backend', spend: 4.31, max_budget: 5 } })).status()).toBe(204)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Admin', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('link', { name: 'Budget alert' })).toHaveAttribute('title', /15% or less of budget remaining.*US\$4\.31 of US\$5\.00/)
  await page.getByRole('button', { name: new RegExp(ISSUER) }).first().click()
  await expect(page.locator('.view-link')).toHaveText(['Overview', 'Pages', 'Search', /Model review/, 'Investigation', /Review & result/, 'Timeline', 'Trace'])
  await expect(page.getByText('Extracted items')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Download dossier (JSON)' })).toBeVisible()
  await page.screenshot({ path: 'test-results/review/m6-result.png', fullPage: true })

  // Replay version 1 without the model.
  await page.locator('.view-link', { hasText: 'Review & result' }).click()
  await page.locator('tr', { hasText: 'Accepted review' }).getByRole('button', { name: 'Replay' }).click()
  await expect(page.getByText('Identical result')).toBeVisible()

  // The timeline shows both runs: up to the review, then the review and the calculation. Model calls, tokens
  // and cost are in the LiteLLM portal, not repeated here.
  await page.locator('.view-link', { hasText: 'Timeline' }).click()
  await expect(page.getByRole('heading', { name: 'Timeline', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Model calls and cost' })).toBeVisible()
  await expect(page.getByText('The model gateway is not running')).toBeVisible()
  await expect(page.getByText(/Estimated cost|Model use by step/)).toHaveCount(0)
  await expect(page.locator('.tl-run')).toHaveCount(2)
  await expect(page.locator('.tl-run').nth(0).locator('.tl-seg')).toHaveText([/Ingest/, /Extract/, /Coverage/, /Investigate/, /Review/])
  await expect(page.locator('.tl-run').nth(1).locator('.tl-seg')).toHaveText([/Review/, /Calculate/])
  await page.screenshot({ path: 'test-results/review/m6-timeline.png', fullPage: true })

  // The printable dossier opens in a new tab; the JSON download re-checks from the file alone.
  await page.locator('.view-link', { hasText: 'Overview' }).click()
  const [dossierPage] = await Promise.all([page.waitForEvent('popup'), page.getByRole('link', { name: 'Open printable dossier' }).click()])
  await expect(dossierPage.getByRole('heading', { name: ISSUER })).toBeVisible()
  await expect(dossierPage.getByText('Passes the business-income screen: 1.2762%')).toBeVisible()
  await expect(dossierPage.getByText('Identical result, no model calls')).toBeVisible()
  await dossierPage.screenshot({ path: 'test-results/review/m6-dossier.png', fullPage: true })
  mkdirSync('test-results/review', { recursive: true })
  await dossierPage.pdf({ path: 'test-results/review/m6-dossier.pdf', format: 'A4' })
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', { name: 'Download dossier (JSON)' }).click()])
  const file = resolve('test-results/review/dossier.json')
  await download.saveAs(file)
  expect(download.suggestedFilename()).toBe('E2E-review-fixture-dossier-v1.json')
  expect(JSON.parse(readFileSync(file, 'utf-8')).result.ratio_percent).toBe('1.2762')
  const python = resolve('..', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const verified = JSON.parse(execFileSync(python, ['-m', 'bursa.dossier', 'verify', file], { cwd: resolve('..'), env: { ...process.env, PYTHONPATH: resolve('..', 'backend') } }).toString())
  expect(verified.reproduced && verified.content_intact).toBeTruthy()
})
