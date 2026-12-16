# Icon manifest (Slate Atelier shell)

All icons are one **inline SVG sprite** at the top of `static/index.html` (`<symbol id="i-...">`, referenced with
`<use href="#i-...">`). No CDN, no icon font, no external request, no build step. This keeps the standalone HTML,
the Windows/macOS desktop payload and the Docker image identical.

Grid and style: 24 x 24 viewBox, `stroke: currentColor`, `fill: none`, stroke-width 1.75, round caps and joins
(`.ico` in `static/studio.css`). Colour always comes from the surrounding control, so focus, pressed and disabled
states recolour the icon with the text. Icons are decorative (`aria-hidden="true"`); every icon-only button carries
`aria-label` / `title` through `data-i18n-aria` / `data-i18n-title`, and status icons are always paired with text.

## Source and licence

The shapes follow the geometry of the [Lucide](https://lucide.dev) icon set (ISC licence), redrawn by hand into
this sprite; only the shapes listed below are included. Lucide's licence text is reproduced here as required:

> ISC License
>
> Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT). All other
> copyright (c) for Lucide are held by Lucide Contributors 2022.
>
> Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby
> granted, provided that the above copyright notice and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING
> ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL,
> DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
> WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE
> USE OR PERFORMANCE OF THIS SOFTWARE.

## Manifest

| Symbol | Used by | Lucide shape |
|---|---|---|
| `i-help` | Help button | circle-help |
| `i-settings` | Settings button | settings |
| `i-globe` | language chip | globe |
| `i-candles` | symbol chip | candlestick-chart (simplified) |
| `i-zoom-in`, `i-zoom-out` | chart tools | zoom-in, zoom-out |
| `i-move` | Pan tool | move |
| `i-crosshair` | Crosshair tool | crosshair |
| `i-reset` | Auto Scale, first candle, "connecting" status | rotate-ccw |
| `i-to-live` | Go to Live | arrow-right-to-line |
| `i-play`, `i-pause` | transport (reference only; the play button swaps its own path) | play, pause |
| `i-skip-back`, `i-skip-forward` | previous / next candle | skip-back, skip-forward |
| `i-upload`, `i-download` | Import, JSON | upload, download |
| `i-wifi`, `i-wifi-off` | status pill live / offline | wifi, wifi-off |
| `i-alert` | status pill error / gap / stale, pinned alerts | circle-alert |
| `i-minus-circle` | UNKNOWN trend, market closed | circle-minus |
| `i-layers` | overlay strip | layers |
| `i-trend-up`, `i-trend-down` | MAJOR / INTERNAL trend chips | trending-up, trending-down |
| `i-panel-right` | Event Rail toggle | panel-right |
| `i-chevron-right`, `i-chevron-down` | rail tab, audit, layers menu | chevron-right, chevron-down |
| `i-trash` | remove imported dataset | trash-2 (simplified) |
| `i-arrow-left`, `i-x`, `i-book`, `i-search` | reserved for the Help centre and dialogs | arrow-left, x, book-open, search |

The drawing toolbar (`static/drawings.js`) keeps its own existing path icons; they are not part of this sprite.
`#playIcon` is the one icon whose `innerHTML` the transport code replaces (play and pause paths), so it stays an
`<svg>` element and is not a `<use>` reference.
