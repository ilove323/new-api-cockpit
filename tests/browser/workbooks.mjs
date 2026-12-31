// Launched by workbooks.py in a disposable account, profile and database.
import assert from 'node:assert/strict';
import path from 'node:path';
import {chromium} from 'playwright';
const [origin, folder] = process.argv.slice(2);
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({executablePath: process.env.COCKPIT_BROWSER_EXECUTABLE || undefined});
try {
  const page = await browser.newPage({acceptDownloads:true});
  page.setDefaultTimeout(12000);
  const failures = [], downloads = [];
  page.on('pageerror', e => failures.push(e.message));
  page.on('response', response => {
    if (response.status() >= 400) failures.push([response.status(), new URL(response.url()).pathname]);
  });
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) { failures.push(url.origin); return route.abort(); }
    if (url.pathname.endsWith('/export')) downloads.push(url.searchParams);
    return route.continue();
  });
  const save = async (button, name) => {
    const [file] = await Promise.all([page.waitForEvent('download'),page.locator(button).click()]);
    assert.match(file.suggestedFilename(), /RMB.*\.xlsx$/);
    await file.saveAs(path.join(folder, name + '.xlsx'));
    await file.delete();
  };
  await page.goto(origin+'/cockpit/statistics/');
  await page.locator('#export:enabled').waitFor();
  await page.locator('#start').fill('2026-10-09T00:00');
  await page.locator('#end').fill('2026-10-09T23:59:59');
  await page.locator('#query button').click();
  await page.locator('#rows [data-column=amount]').first().waitFor();
  assert.equal(await page.locator('#amount').innerText(), '$ 127');
  assert.equal(await page.locator('#rows tr').count(), 100);
  await page.locator('#user-summary').click();
  await page.locator('#user-options input[value="1"]').check();
  await page.keyboard.press('Escape');
  await page.locator('[data-detail-currency="CNY"]').click();
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(), '906.25');
  await page.locator('[data-detail-currency="USD"]').click();
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(), '125');
  // The web table folds billing into the amount; verify() checks the XLSX columns separately.
  assert.equal(await page.locator('[data-column-toggle="billing_method"], #usage-table [data-column="billing_method"]').count(), 0);
  const cost = page.locator('#rows [data-column=amount]').first();
  await cost.focus();
  const formula = page.locator('#money-tooltip');
  await formula.waitFor();
  assert.equal(await formula.locator('.bill-actual strong').innerText(),'$ 1');
  assert.equal(await formula.locator('.bill-metric strong').first().innerText(),'$ 0.00004');
  await cost.press('Enter');
  assert.equal(await formula.locator('summary:focus').count(),1);
  await page.keyboard.press('Enter');
  const method = formula.locator('.bill-rule').filter({hasText:'计费方式'}).locator('strong');
  await method.waitFor({state:'visible'});
  assert.equal(await method.innerText(), '倍率计费 · Token');
  assert.match(await formula.locator('.bill-formula').innerText(),/计价输入 10 × 2 \+ 输出 2 × 10/);
  await page.keyboard.press('Escape');
  // Unsubmitted edits must not leak into either workbook.
  await page.locator('#start').fill('2026-10-10T00:00');
  await save('#export','ledger');
  await save('#export-filtered','filtered');
  await page.locator('[data-detail-mode="token"]').click();
  await page.getByRole('cell', {name:'=test-name',exact:true}).first().waitFor();
  await page.locator('#model-summary').click();
  await page.getByText('model-84',{exact:true}).filter({visible:true}).first().click();
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#rows tr').count(), 1);
  await save('#export-filtered','one');
  assert(downloads.every(q => q.get('start').startsWith('2026-10-09')));
  assert.deepEqual(downloads.map(q => q.get('export_scope')),['ledger','filtered','filtered']);
  assert.deepEqual(downloads.map(q => q.get('user_id')),[null,'1','1']);
  assert.equal(downloads[2].get('by_token'),'1');
  // This many escaped multibyte names would exceed the request-line budget.
  await page.locator('#model-summary').click();
  const names = Array.from({length:8}, (_,i) => '长'.repeat(90) + (117+i));
  for (const name of names) {
    await page.getByRole('checkbox',{name,exact:true}).check();
  }
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#rows tr').count(), 9);
  const posted = page.waitForRequest(r => r.method()==='POST' && r.url().includes('/export?'));
  await save('#export-filtered','long');
  const request = await posted;
  assert.deepEqual(new Set(request.postDataJSON().model), new Set(['model-84',...names]));
  assert.deepEqual(request.postDataJSON().user_id,['1']);
  assert.equal(downloads[3].has('model'),false);
  assert.equal(downloads.length,4);
  assert.deepEqual(failures,[]);
} finally {
  await browser.close();
}
