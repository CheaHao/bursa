import { test, expect } from '@playwright/test'

test('upload, mock investigation, another review round and completion', async ({ page }) => {
  await page.goto('/')
  // Health also probes gateway readiness; a stopped gateway can delay the initial response on Windows.
  await expect(page.getByText('Mock workflow', { exact: true })).toBeVisible({ timeout: 15000 })
  const company = `Browser Test ${Date.now()}`
  await page.getByLabel('Company', { exact: true }).fill(company)
  await page.getByLabel('Financial year end').fill('2026-12-31')
  await page.getByLabel('Financial report').setInputFiles({ name: 'report.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n% M1 fixture\n%%EOF') })
  await page.getByRole('button', { name: 'Create assessment' }).click()
  await expect(page.getByRole('heading', { name: company })).toBeVisible()
  await page.getByRole('button', { name: 'Run mock workflow' }).click()
  await expect(page.getByRole('heading', { name: 'Review the workflow demonstration' })).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: new RegExp(company) }).click()
  await expect(page.getByRole('heading', { name: 'Review the workflow demonstration' })).toBeVisible()
  await page.getByRole('button', { name: 'Request another investigation' }).click()
  await expect(page.getByText('Your decision is needed (round 2)')).toBeVisible()
  await page.getByLabel('Review note').fill('Verified browser review flow.')
  await page.getByRole('button', { name: 'Accept mock review' }).click()
  await expect(page.getByRole('heading', { name: 'Insufficient evidence' })).toBeVisible()
  await expect(page.getByText('No business-income ratio has been calculated.')).toBeVisible()
  // Consumer (the default) folds the activity list; Admin shows it open. Same records either way.
  await expect(page.getByText('Mock complete; no ratio or compliance decision calculated.')).toBeHidden()
  await page.getByText(/^Activity \(\d+ steps\)$/).click()
  await expect(page.getByText('Mock complete; no ratio or compliance decision calculated.')).toBeVisible()
  await page.getByRole('button', { name: 'Admin', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Timeline', exact: true })).toBeVisible()
  await expect(page.getByText('Mock complete; no ratio or compliance decision calculated.')).toBeVisible()
  await page.screenshot({ path: 'test-results/mock/m1-workflow.png', fullPage: true })
})
