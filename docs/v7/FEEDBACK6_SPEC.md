# Feedback 6 (owner deck of 28 December 2026): specification

Status: owner requirements, 2026-12-28. Items marked **[choice]** are ours, not in the deck. Cases, code and tests: `FEEDBACK6_TRACE.md`.
Everything here is presentation. `static/engine.js` and `static/advanced_engine.js` are NOT changed; engine output stays identical. Where this file and an
older one disagree about the price axis, session lines, the running candle, the last price, drawing templates or Fibonacci lines, this file rules.

## A. Price axis (slides 2-3)

- The plot ends where the price axis begins. There is no badge gutter and no width breakpoint; both charts of a split follow the same rule.
- The axis is as wide as the longest text on it: gap 6, padding 4, text, padding 4, edge 4 (CSS px). It always has room for ten characters (`100,000.00`),
  so two charts of one size have equal axes and a tick, a pan or a feed state does not move the plot. Only a price that really is longer widens it.
- Level badges (MH, ML, iSH, iSL, S+) stand on the axis: name in the first row, price below it. A level LINE never moves; a badge that has no room steps
  aside with a leader. The last-price label keeps its place, badges avoid it. If not every badge fits, levels show their name only; the last resort is to
  drop the lowest priority (reported in `MSASStudio.badges().hidden`; the strip above the chart names every level).
- Axis prices have no trailing noise; the number of decimals follows the step of the scale, up to 8.
- **[choice]** The future space the user asks for (`ahead`) is not a margin: it is kept as slots through a resize.
- **[choice]** A low chart (top/bottom layout at 20 %) keeps a plot: its upper and lower margins shrink below 186 px. Under 60 px only the background is drawn.

## B. Drawing templates (slide 4)

- One labelled button, "Templates" ("Mẫu"), on the drawing bar and in the settings dialog, opens one menu: Save as, Apply default, the templates of the tool.
- "Save as" shows a preview and asks for a name (1-40 characters after trimming). A taken name asks: another name, cancel, or replace. Replacing keeps id and default.
- A row applies, sets or clears the default, renames, deletes (with Undo). At most one default per tool, at most 100 templates.
- A template holds the look, never anchors. The text of a drawing is saved only on request; applying a template without text keeps the text of the drawing. Applying is one undo step.
- Saving a template is its own action: cancelling the settings afterwards keeps it and restores the drawing.
- Storage that refuses is said ("Only kept in this session"), with Retry. It never says "Saved" then.
- Two charts: a template changed or deleted elsewhere is never overwritten or revived by an older view of it.
- Key `msas.drawings.presets.v1` stays; `text` is an optional new field. What a read would drop is copied once to `msas.drawings.presets.v1.backup` before the first write.

## C. Session lines (slide 5)

- Highs and lows are solid lines, 1 CSS px, in the colour of the session, without a name. The setting for names is gone; an old stored `labels` is ignored, everything else is kept.
- Shown only on timeframes of 30 minutes or less (M1, M3, M5, M15, M30). Above that nothing is calculated, drawn or asked for; back on a valid timeframe the lines return.
- An unknown candle step draws nothing and says so in Settings.
- Calculation, end points, the option "end at the next same session", days and colours are those of Feedback 5.
- On a level that is also MH/ML the session line lies below: its colour shows between the dashes of the Major line.

## D. Running candle and last price (slide 6)

- The running candle is painted by the same function and theme as closed ones, in its own slot. No dashes, no transparency, no "FORMING" in chart, tooltip or synced box.
- It stays display only: never in `candles`, the analysis, sessions, FVG, alerts or an export. In a replay or behind the head it is not shown.
- The last price is ONE line of round dots from the left edge to its label. Label, line and candle come from the same quote in the same frame.
- A price outside a locked scale: the label stands at the edge with an arrow, no line. The scale is never reset by a tick.
- A late feed keeps its amber colour, its state and its age in words, wrapped inside the axis.
- A packet that is older than the newest closed candle, belongs to an already closed one, or has no finite O/H/L/C is ignored.

## E. Fibonacci (slide 7)

- Every level has the one width and opacity of the drawing, in every state (resting, hovered, selected, dragged). No level is special.
- No line joins the two anchors; both anchors stay as handles.
- "Value and price position" and "Level text position" are two settings, each left / middle / right and above / on the line / below. The text of the whole drawing has its own, unchanged.
- Values and texts on one place are one text. Words never overlap each other, never enter the axis and never move a level. What does not fit is cut with "…";
  the full label is the tooltip of the line. Default = the old place (left, above).
- New style fields `fibLabelH`, `fibLabelV`, `fibTextH`, `fibTextV`; drawings and templates without them use the default.
