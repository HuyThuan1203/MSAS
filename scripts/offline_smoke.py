#!/usr/bin/env python3
"""Chromium offline document smoke; uses page.set_content to avoid file:// policy restrictions.
QA runner only. No browser fetch, external connection, or hosted API is needed.
"""
from __future__ import annotations
import asyncio,os,shutil
import json
from pathlib import Path
from playwright.async_api import async_playwright
ROOT=Path(__file__).resolve().parents[1]
HTML=Path(os.environ.get('MSAS_OFFLINE_HTML') or ROOT/'dist/MSAS_Standalone_Offline.html')   # override only for local runs against a scratch build
OUT=ROOT/'qa-artifacts'
async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    html=HTML.read_text('utf8')
    async with async_playwright() as p:
        executable=os.environ.get('MSAS_BROWSER_EXECUTABLE') or shutil.which('chromium') or shutil.which('google-chrome')
        browser=await p.chromium.launch(executable_path=executable if executable else None,args=['--no-sandbox'])
        try:
            for name,viewport in [('desktop',{'width':1440,'height':900}),('mobile',{'width':390,'height':844})]:
                page=await browser.new_page(viewport=viewport)
                errs=[]; requests=[]
                page.on('pageerror',lambda exc:errs.append(str(exc)))
                page.on('request',lambda req:requests.append(req.url))
                await page.set_content(html,wait_until='load',timeout=30000)
                assert await page.locator('meta[name="msas-version"]').get_attribute('content') == (ROOT/'VERSION').read_text().strip()
                await page.wait_for_function('document.querySelector("#progressCount").textContent.includes("40")',timeout=12000)
                assert await page.locator('#languageSelect').input_value()=='en'
                assert await page.locator('#datasetSelect option').count()==4
                assert await page.locator('#eventCount').inner_text() is not None
                async def scrub(i):
                    await page.locator('#scrubber').fill(str(i))
                    await page.locator('#scrubber').dispatch_event('input')
                async def audit_kinds():
                    return await page.evaluate('[...document.querySelectorAll("#auditList .audit-row")].map(r=>r.dataset.kind)')
                async def slot_is_empty():
                    return not await page.locator('#chartSignal').is_visible()
                await page.evaluate('document.getElementById("auditSection").open=true')
                # Feedback 3: the MSS pullback filter (delta, default 20-40 %) is part of the calculation. The engine default is what a user gets.
                assert await page.evaluate('MSASSettings.structure.isDefault()')
                # User screenshot 25/40 (21:00), XAU40. V7.1 (filter open) showed 3,996.50 / 3,991.00; with the default 20-40 % filter the Major
                # pair of that candle is 4,001.50 / 3,991.00 (delta 67.9 % at index 23 is too deep: MH stays on the earlier pair).
                await page.locator('#datasetSelect').select_option('xauusd-sample')
                await scrub(24)
                assert (await page.locator('#feedMajorHigh').inner_text()).startswith('4,001.50 ·')
                assert (await page.locator('#feedMajorLow').inner_text()).startswith('3,991.00 ·')
                assert (await page.locator('#majorDirection').inner_text()).startswith('DOWN')
                await page.locator('#datasetSelect').select_option('xauusd-20250618')
                await page.wait_for_function('document.querySelector("#progressCount").textContent.includes("48")',timeout=12000)
                # Every price-action classification must be visible on the correct CLOSED bar, without leaking an event from the future.
                # Feedback 2: ONE active reversal slot = the latest confirmed Major S+. CISD B (29) and wick C (37) are audit-only:
                # they must be ABSENT from the slot / banner / canvas and PRESENT in the audit ledger.
                for cutoff in (28,29,30,36,37):
                    await scrub(cutoff)
                    hero=await page.locator('#hero').inner_text()
                    kinds=await audit_kinds()
                    if cutoff==28:
                        assert 'S+' not in await page.locator('#events').inner_text()
                        assert 'cisd' not in kinds and 'major_reversal' not in kinds,kinds
                    if cutoff==29:
                        assert 'cisd' in kinds,kinds                      # B exists in the audit...
                        assert await page.locator('#hero').get_attribute('data-state')=='none',hero   # ...and never occupies the slot
                    if cutoff==30:
                        assert 'major_reversal' in kinds and await page.locator('#hero').get_attribute('data-state')=='active',(kinds,hero)
                        assert (await page.locator('#majorDirection').inner_text()).startswith('UP')
                    if cutoff==37:
                        assert 'mss_weak' in kinds,kinds                  # C exists in the audit...
                        assert await page.locator('#hero').get_attribute('data-state')=='active' and 'MSS' in hero,hero   # ...the slot still holds the S+ of candle 30, not the C
                        assert (await page.locator('#majorDirection').inner_text()).startswith('UP')   # no S+ at 37 with the default filter
                    if cutoff==30:
                        # ONE active reversal: the banner states the S+ that closed on THIS candle.
                        assert await page.locator('#chartSignal').is_visible(), cutoff
                        assert (await page.locator('#chartSignal').inner_text()).startswith('MSS '), cutoff
                    else:
                        assert await slot_is_empty(), (cutoff,await page.locator('#chartSignal').inner_text())
                # Spy on actual canvas text to verify the signal is drawn at its closed bar, not merely listed in the side panel.
                if name=='desktop':
                    await page.evaluate('''() => {
                      window.__signalDrawn=[];
                      const proto=CanvasRenderingContext2D.prototype;
                      const original=proto.fillText;
                      proto.fillText=function(value,...args){
                        if(/^MSS |^CISD /.test(String(value))) window.__signalDrawn.push(String(value));
                        return original.call(this,value,...args);
                      };
                    }''')
                    await scrub(37)
                    await page.wait_for_timeout(180)
                    drawn=await page.evaluate('window.__signalDrawn')
                    assert all(label.startswith('MSS ') for label in drawn),drawn   # the active S+ only, never a C / CISD text
                await scrub(47)
                # Default filter: XAU48 delta 43.6 % at index 35 is too deep -> ML 3,378.745, Close 3,382.348 at index 37 stays above it, Main UP.
                assert (await page.locator('#majorDirection').inner_text()).startswith('UP')
                assert await page.locator('#internalDirection').inner_text()=='UP'
                assert (await page.locator('#feedMajorHigh').inner_text()).startswith('3,396.648')
                assert (await page.locator('#feedMajorLow').inner_text()).startswith('3,378.745')
                signal=await page.locator('#hero').inner_text()+await page.locator('#events').inner_text()
                assert 'S+' in signal,signal
                assert 'LOCAL SWING' not in signal and 'INSIDE BAR' not in signal,signal
                # JSON export must contain only data known in this replay prefix and preserve both Main/Internal and the S+/C/B audit.
                if name=='desktop':
                    async with page.expect_download() as download_info:
                        await page.locator('#exportAudit').click()
                    download=await download_info.value
                    report=json.loads(Path(await download.path()).read_text('utf8'))
                    assert report['last_closed_index']==47
                    assert report['main']['trend']=='up' and report['internal']['trend']=='up'
                    assert report['policy']['mssTolerance']==0
                    assert report['structure_policy']['deltaMin']==0.2 and report['structure_policy']['deltaMax']==0.4,report.get('structure_policy')
                    kinds={e['kind'] for e in report['events']}
                    assert {'major_reversal','mss_weak','cisd'} <= kinds,kinds
                    assert all(e['at']<=47 for e in report['events'])
                # Filter open (0-200 % = V7.1 Major selection): the owner's earlier annotations come back exactly, and S+ DOWN fires at 37.
                await page.evaluate('MSASSettings.structure.set(0,200)')
                await page.wait_for_timeout(250)
                assert (await page.locator('#majorDirection').inner_text()).startswith('DOWN')
                assert (await page.locator('#feedMajorHigh').inner_text()).startswith('3,396.648')
                assert (await page.locator('#feedMajorLow').inner_text()).startswith('3,373.545')
                await scrub(37)
                assert await page.locator('#chartSignal').is_visible() and (await page.locator('#chartSignal').inner_text()).startswith('MSS ')
                await page.locator('#datasetSelect').select_option('xauusd-sample')
                await scrub(24)
                assert (await page.locator('#feedMajorHigh').inner_text()).startswith('3,996.50 ·')
                assert (await page.locator('#feedMajorLow').inner_text()).startswith('3,991.00 ·')
                assert (await page.locator('#majorDirection').inner_text()).startswith('DOWN')
                await page.evaluate('MSASSettings.structure.reset()')
                await page.locator('#datasetSelect').select_option('xauusd-20250618')
                await page.wait_for_function('document.querySelector("#progressCount").textContent.includes("48")',timeout=12000)
                await scrub(47)
                assert (await page.locator('#feedMajorLow').inner_text()).startswith('3,378.745')
                await page.screenshot(path=str(OUT/f'xau-structural-{name}.png'),full_page=True)
                await page.locator('#languageSelect').select_option('vi')
                assert 'CHÍNH' in await page.locator('#chartStructureSummary').inner_text()
                await page.locator('#languageSelect').select_option('en')
                # Built-in dataset is read from HTML. Import a small alternative file.
                await page.locator('#csvFile').set_input_files(str(ROOT/'fixtures/input_cases/case_insensitive_reordered.csv'))
                await page.wait_for_function('document.querySelector("#importToast").textContent.includes("Imported")',timeout=12000)
                assert await page.locator('#datasetSelect option').count()==5
                await page.screenshot(path=str(OUT/f'offline-{name}.png'),full_page=True)
                assert not requests,requests
                assert not errs,errs
                print('PASS',name,'offline HTML, XAU Major (default + open filter), S+ only in the slot, B/C audit-only, languages, imported CSV, no network/runtime error')
                await page.close()
        finally:await browser.close()
if __name__=='__main__':asyncio.run(main())
