import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// Seeded by tests/e2e_seed.py: the scripted 8-page report, paused for the reviewer (see playwright.review.config.ts).
const ISSUER = 'E2E review fixture'
const d = (subject: string, action: string, rationale = '', extra: object = {}) => ({ subject, action, rationale, ...extra })
const split = (...parts: [string, string][]) => parts.map(([policy_id, share]) => ({ policy_id, share }))

test('review in the browser, accept, freeze, replay, timeline and dossier', async ({ page, request }) => {
  const list = await (await request.get('/api/assessments')).json()
  const seeded = list.find((a: { metadata: { issuer: string }; status: string }) => a.metadata.issuer === ISSUER && a.status === 'ready_for_review')
  expect(seeded).toBeTruthy()
  const base = `/api/assessments/${seeded.id}`

  // Most decisions go through the API (the same ones as tests/test_review.py); two are made by clicking.
  const ledger = await (await request.get(`${base}/ledger`)).json()
  const decided = await request.post(`${base}/ledger`, { data: { based_on_revision: ledger.revision, decisions: [
    ...[1, 2, 3, 4, 6].map(i => d(`fact:F${i}`, 'accept')), d('treatment:F2', 'accept'), d('treatment:F3', 'accept', 'Associate manages malls (page 2).'),
    d('treatment:F4', 'correct', '40% of rent is from cinema tenants (lease schedule supplied by the company).', { allocations: split(['SC-BI-RENT-CINEMA-TENANT', '0.4'], ['SC-BI-PERMISSIBLE', '0.6']) }),
    d('treatment:F6', 'correct', 'The quoted shares are not Shariah-compliant.', { allocations: split(['SC-BI-NONCOMPLIANT-INVESTMENT', '1']) }),
    d('policy:SC-BI-RENT-CINEMA-TENANT', 'applies', 'Applies to this FY2025 report.'),
    d('question:Q1', 'close', 'Company confirmed RM800k of the rent is from cinema tenants.')] } })
  expect(decided.ok()).toBeTruthy()

  await page.goto('/')
  await page.getByRole('button', { name: new RegExp(ISSUER) }).first().click()
  await page.getByRole('button', { name: 'Hide PDF' }).click()
  await page.locator('.view-link', { hasText: 'Review & result' }).click()
  await expect(page.getByText('Still needed (3)')).toBeVisible()     // F5, Q2, and other income (F1), whose breakdown waits for F5

  // Accept the interest figure and its treatment, then answer the open question.
  await page.locator('tr', { hasText: 'Interest income from conventional deposits' }).getByRole('button', { name: 'Accept as proposed' }).click()
  await expect(page.getByText('Still needed (1)')).toBeVisible()     // with F5 accepted, other income is assessed through its breakdown
  const question = page.locator('li', { hasText: 'Question Q2' })
  await question.getByRole('button', { name: 'Answer and close' }).click()
  await question.getByLabel('Your answer').fill('The quoted shares are not on the SC list.')
  await question.getByRole('button', { name: 'Save decision' }).click()
  await expect(question.getByText('Your answer: The quoted shares are not on the SC list.')).toBeVisible()
  await expect(page.locator('.ledger-result').first()).toContainText('1.2762')

  // Accept the review: the workflow resumes and freezes version 1.
  await page.locator('.view-link', { hasText: 'Overview' }).click()
  await page.getByRole('button', { name: 'Accept and freeze the result' }).click()
  await expect(page.getByRole('heading', { name: /Passes the business-income screen: 1.2762%/ })).toBeVisible({ timeout: 30000 })
  await expect(page.getByText('Reviewed result, version 1')).toBeVisible()
  await page.screenshot({ path: 'test-results/review/m6-result.png', fullPage: true })

  // Replay version 1 without the model.
  await page.locator('.view-link', { hasText: 'Review & result' }).click()
  await page.locator('tr', { hasText: 'Accepted review' }).getByRole('button', { name: 'Replay' }).click()
  await expect(page.getByText('Identical result')).toBeVisible()

  // The timeline shows both runs: up to the review, then the review and the calculation.
  await page.locator('.view-link', { hasText: 'Timeline & cost' }).click()
  await expect(page.getByRole('heading', { name: 'Timeline & cost' })).toBeVisible()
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
