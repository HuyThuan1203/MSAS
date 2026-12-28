# Feedback 6: requirement trace

Requirements: `FEEDBACK6_SPEC.md`. Case ids are those of the acceptance list; the tests carry them in their names.

| Group | Cause in 1.1.0 | Code | Tests |
|---|---|---|---|
| A price axis | `draw()` reserved 92 px for the axis plus a 104 px badge strip, with breakpoints at 480 and 760 px | `static/studio.js` (`axisWidth`, `axisPill`, `placeBadges`, `draw`), `static/news.js` | `test_fb6_chart_browser.A_*`, `scripts/qa/v71_render_parity.py` |
| B templates | Two unnamed icons and a select; one name field for save, rename and delete; saving under a taken name replaced it silently; refused storage looked saved | `static/drawing_core.js` (`savePreset` ...), `static/drawings.js` (`renderTemplates` ...) | `test_fb6_core.js` B03-B09, `test_fb6_drawings_browser.B_Templates`, `.Split` |
| C sessions | `setLineDash([6,7])`, optional names, limit H4 | `static/sessions.js` (`shows`, `render`) | `test_fb6_core.js` C02/C04, `test_fb6_chart_browser.C_*`, `test_fb5_sessions_browser.py` |
| D running candle, last price | A separate dashed "ghost" with a FORMING label; dash `[7,5]`; partials were compared as strings | `static/studio.js` (`candle`, `lastQuote`, `runs`, `setPartial`) | `test_fb6_chart_browser.D_*`, `test_fb5_chart_ux_browser.F5*`, `test_fb_u1_lastprice.py` |
| E Fibonacci | Width 1.6 for 0.5 and 0.618, a dashed diagonal, selection thickened it; one place for value and text | `static/drawing_core.js` (`fibLayout`), `static/drawings.js` | `test_fb6_core.js` E01-E06, `test_fb6_drawings_browser.E_Fib` |
| X daily use | A chart lower than 100 px stayed blank or showed the stretched picture of another size | `static/studio.js` (`draw`) | `test_fb6_chart_browser.X_DailyUse`, `.A_Split`, `test_fb6_drawings_browser.X_Menus`, `.Split` |
| X template preview | `preview()` scaled only when the end was larger than the start; the price axis runs high to low, so every preview was a flat line | `static/drawings.js` (`preview`) | `test_fb6_drawings_browser` B01 (extent of the preview) |
| X undo buttons | The plot now starts further left, so the undo and redo buttons covered the first time label | `static/drawings.css` (`.draw-history`) | `test_fb6_drawings_browser` X03 |
| X drawing speed | The axis measured every text and scanned 50 candles for each price text, on every frame | `static/studio.js` (`textW`, `priceLabel`) | timed by hand against 1.1.0; no automated check |
| X installed app | The first 1.2.0 desktop build showed an empty live chart: `runs` stood in the part of `studio.js` that the desktop build replaces | `static/studio.js`, `scripts/build_desktop_windows.py` (`stage_payload` now refuses such a loss) | `test_fb6_desktop_page_browser.py` (the staged page in Chromium) |

## Older expectations that Feedback 6 replaces

| Test | Was | Is |
|---|---|---|
| `test_fb_b1_annotation.py`, `v71_render_parity.py`, `v6_browser_parity.py` | badge in a 104 px strip, one row | badge on the axis at every width, name and price in two rows; the badge also makes room for the last-price label |
| `test_fb_u1_lastprice.py` | dash `[7,5]` to the plot edge | round dots up to the label |
| `test_fb5_sessions_browser.py` | dashed, names, up to H4 | solid, no names, up to M30 (the live cases run on M30; H1/H4 must draw and ask nothing) |
| `test_fb5_chart_ux_browser.py` | running candle dashed, "forming" in the box | same rectangles as a closed candle |
| `test_fb4_*` (templates, Fibonacci) | select + icons, silent overwrite, 1.6 px | the menu, a confirmed replacement, one width |
| `test_fb_b1_shell.py` T39 | no grid: a strip at x = 56-58 px, outside the old plot, is one colour | no grid: looked for inside the plot, between two candles and above them |
| `test_fb4_acceptance.Regression*` | same geometry as Feedback 3 | same candles shown, price range, height and engine output; the plot is wider |
