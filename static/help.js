/* MSAS Help center (HELP-01 / HELP-02): non-blocking right slide-over, topic directory -> ONE article, EN/VI.
 * Content: H04-H13 come from static/help_catalog.js (engine-verified, bilingual, ids identical across locales);
 * H01-H03 are UI guides written here (no engine fixtures). Diagrams redraw the catalog fixtures with the exact chart tokens
 * (MSASChartTheme) and anchor every label to the engine's annotation index / price / known-at (never hand-placed).
 * The drawer never dims or blocks the chart, never writes chart / replay / settings state and never touches localStorage.
 * Public API: MSASHelp.open(topicId?) / close() / isOpen() / current() / diagramModel() ; data-help-topic="H09" on any element
 * opens that article. Pure core (annotation derivation, layout, fact text) is exported for node tests.
 */
(function(root,factory){
  const api=factory(root);
  if(typeof module==='object'&&module.exports)module.exports=api.core;
  if(root&&root.document){root.MSASHelp=api.pub;api.boot();}
})(typeof globalThis!=='undefined'?globalThis:this,function(root){
'use strict';
const CAT=root.MsasHelpCatalog||(typeof require==='function'?require('./help_catalog.js'):null);
const THEME=root.MSASChartTheme||(typeof require==='function'?require('./chart-theme.js'):null);
const LOCALES=['en','vi'];
const hasDoc=typeof document!=='undefined';

// ---------------------------------------------------------------- chrome strings (own tables, not i18n.js)
const CHROME={
 en:{help:'Help',dirTitle:'MSAS Help',dirSub:'Open one article at a time · Esc closes',search:'Search topics',searchPh:'Search topics (EN / VI)…',
  noResults:'No topic matches your search.',back:'Back to topics',close:'Close Help',esc:'Esc',topicOf:'Topic {n} of {N}',
  grp_ws:'Workspace & controls',grp_found:'Market structure foundations',grp_rev:'Reversals, gaps & events',
  example:'Example diagram (1 at a time)',accepted:'Accepted',rejected:'Rejected',verdict:'Example type',prev:'Previous example',next:'Next example',
  exampleN:'Example {i} of {n}',synthetic:'illustrative synthetic OHLC',confirms:'What it confirms',notConfirms:'What it does not confirm',
  inputs:'Inputs and valid data',checks:'Numbered checks',steps:'Steps',output:'Expected output',timing:'Event time and pivot time',
  facts:'Engine-verified values',rule:'Rule',fixture:'Fixture',sources:'Source documents',ready:'EN / VI ready',
  gating:'Only features implemented in this build are described here.',
  expHd:'Experimental: thresholds not approved',expTx:'The numeric thresholds quoted for FVG strength are a provisional policy, not approved by the source. Alternative thresholds are research only and switched off. No performance claim is implied.',
  provHd:'Provisional rule',provTx:'Part of this rule is a provisional interpretation of the source slides. The checks above separate what the source requires from what MSAS decided.',
  eduHd:'Educational note',uiGuide:'UI guide',stSource:'Source-backed',stProv:'Provisional parts',stExp:'Experimental thresholds',
  uiRule:'UI guide (no engine fixture)',na:'n/a',figCaption:'Schematic of the controls, not a screenshot.',
  candle:'candle',none:'none',diagram:'Diagram',known:'known',seeAlso:'Open topic {id}: {title}',topics:'Help topics',loc:'en'},
 vi:{help:'Trợ giúp',dirTitle:'Trợ giúp MSAS',dirSub:'Mở từng bài một · Esc để đóng',search:'Tìm chủ đề',searchPh:'Tìm chủ đề (EN / VI)…',
  noResults:'Không có chủ đề nào khớp với tìm kiếm.',back:'Quay lại danh mục',close:'Đóng Trợ giúp',esc:'Esc',topicOf:'Chủ đề {n} trên {N}',
  grp_ws:'Không gian làm việc & điều khiển',grp_found:'Nền tảng cấu trúc thị trường',grp_rev:'Đảo chiều, khoảng trống & sự kiện',
  example:'Sơ đồ ví dụ (mỗi lần một sơ đồ)',accepted:'Chấp nhận',rejected:'Bị loại',verdict:'Loại ví dụ',prev:'Ví dụ trước',next:'Ví dụ kế tiếp',
  exampleN:'Ví dụ {i} trên {n}',synthetic:'OHLC tổng hợp minh họa',confirms:'Xác nhận điều gì',notConfirms:'Không xác nhận điều gì',
  inputs:'Đầu vào và dữ liệu hợp lệ',checks:'Các bước kiểm tra đánh số',steps:'Các bước',output:'Kết quả đầu ra',timing:'Thời điểm sự kiện và thời điểm pivot',
  facts:'Giá trị đã được engine kiểm chứng',rule:'Quy tắc',fixture:'Dữ liệu mẫu',sources:'Tài liệu nguồn',ready:'EN / VI sẵn sàng',
  gating:'Chỉ mô tả các tính năng đã được triển khai trong bản này.',
  expHd:'Thử nghiệm: ngưỡng chưa được duyệt',expTx:'Các ngưỡng số nêu cho độ mạnh của FVG là chính sách tạm thời, chưa được nguồn phê duyệt. Các ngưỡng thay thế chỉ để nghiên cứu và đang tắt. Không hàm ý bất kỳ cam kết hiệu quả nào.',
  provHd:'Quy tắc tạm thời',provTx:'Một phần của quy tắc này là diễn giải tạm thời từ các slide nguồn. Các bước kiểm tra ở trên tách riêng điều nguồn yêu cầu và điều MSAS tự quyết định.',
  eduHd:'Ghi chú giáo dục',uiGuide:'Hướng dẫn giao diện',stSource:'Có nguồn',stProv:'Có phần tạm thời',stExp:'Ngưỡng thử nghiệm',
  uiRule:'Hướng dẫn giao diện (không có dữ liệu mẫu engine)',na:'không có',figCaption:'Sơ đồ minh họa các điều khiển, không phải ảnh chụp màn hình.',
  candle:'nến',none:'không có',diagram:'Sơ đồ',known:'biết',seeAlso:'Mở chủ đề {id}: {title}',topics:'Chủ đề trợ giúp',loc:'vi'}
};
const fmt=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]);
const num=v=>String(Number(v));

// ---------------------------------------------------------------- UI guides H01-H03 (real controls of this revision)
const SAMPLE_CSV='Timestamp,Open,High,Low,Close,Volume\n2025-06-18 06:00:00,3380,3385,3378,3383,\n2025-06-18 06:15:00,3383,3388,3382,3386,';
const UI_ARTICLES=[
{id:'H01',icon:'start',group:'ws',fig:'layout',text:{
 en:{title:'Getting started',subtitle:'Workspace layout, closed-candle basis and navigation',sections:[
  {h:'What MSAS shows',p:['MSAS replays or follows closed OHLC candles and marks market structure (swings, Major and Internal levels, reversals) on a solid chart. Every marker is known only at the close of its candle; nothing is drawn from a forming candle or from the future.']},
  {h:'Layout (numbers match the schematic)',ol:[
   'Top bar: DATA selects a bundled sample or an imported file; + Import adds your own file (also key U); ↓ JSON exports the current analysis; ? opens this Help; Settings and the EN / VI switch.',
   'Chart: closed candles on the fixed palette. The INDICATORS row switches Inside bar, S+, C, B and Candidates on or off; Auto Scale and Go to Live control the view.',
   'Structure bar: MAIN / MAJOR with its direction and MH / ML, and INTERNAL with iSH / iSL. UNKNOWN means the structure is not clear yet; it is never shown as sideways.',
   'Notification rail: the structure at the current candle close, the latest event and the recent events list. It updates after each candle closes.',
   'Transport: first, previous, play, next candle, speed from 0.25x to 8x and the timeline slider. Moving the cursor only reveals candles that were already closed.']},
  {h:'Where to go next',p:['Gestures and keys: topic H03. Modes and importing data: topic H02. How each marker is decided: topics H04 to H13.']}]},
 vi:{title:'Bắt đầu',subtitle:'Bố cục, cơ sở nến đã đóng và cách điều hướng',sections:[
  {h:'MSAS hiển thị gì',p:['MSAS phát lại hoặc theo dõi các nến OHLC đã đóng và đánh dấu cấu trúc thị trường (swing, mức Major và Internal, đảo chiều) trên một biểu đồ nền phẳng. Mỗi dấu chỉ được biết tại lúc nến của nó đóng; không có gì được vẽ từ nến đang hình thành hay từ tương lai.']},
  {h:'Bố cục (số khớp với sơ đồ)',ol:[
   'Thanh trên: DATA chọn dữ liệu mẫu hoặc tệp đã nạp; + Import thêm tệp của bạn (cũng là phím U); ↓ JSON xuất bản phân tích hiện tại; ? mở Trợ giúp này; Cài đặt và nút chuyển EN / VI.',
   'Biểu đồ: các nến đã đóng với bảng màu cố định. Hàng INDICATORS bật hoặc tắt Inside bar, S+, C, B và Candidates; Auto Scale và Go to Live điều khiển khung nhìn.',
   'Thanh cấu trúc: MAIN / MAJOR với hướng và MH / ML, và INTERNAL với iSH / iSL. UNKNOWN nghĩa là cấu trúc chưa rõ; không bao giờ hiển thị là đi ngang.',
   'Cột thông báo: cấu trúc tại lúc nến hiện tại đóng, sự kiện mới nhất và danh sách sự kiện gần đây. Cột này cập nhật sau mỗi lần nến đóng.',
   'Điều khiển phát lại: nến đầu, nến trước, phát, nến sau, tốc độ từ 0.25x đến 8x và thanh thời gian. Di chuyển con trỏ chỉ hiện các nến đã đóng từ trước.']},
  {h:'Đọc tiếp',p:['Thao tác và phím tắt: chủ đề H03. Chế độ và nhập dữ liệu: chủ đề H02. Cách quyết định từng dấu: các chủ đề H04 đến H13.']}]}}},
{id:'H02',icon:'mode',group:'ws',fig:null,text:{
 en:{title:'Live / Replay / Import',subtitle:'Modes, closed vs forming candles, importing and local data',sections:[
  {h:'Offline replay',p:['Bundled samples and imported files replay as a fixed list of closed candles; the status badge reads OFFLINE REPLAY. Use first, previous, play, next or the timeline to move the cursor; speed runs from 0.25x to 8x.']},
  {h:'Live',p:['When a live source is configured, choose Provider, Symbol and Timeframe and press Open. The badge shows the provider and its status (for example SYNCING, CONNECTING, BACKFILLING, LIVE, RECONNECTING, GAP, STALE, DELAYED, MARKET CLOSED, OFFLINE, ERROR). If the cursor is moved behind the newest candle the badge adds REPLAY; Go to Live or Return to live goes back to the head. Live updates keep arriving while this Help is open.']},
  {h:'Closed and forming candles',p:['Only closed candles enter the engine. A candle that is still forming never creates a swing, a level or an event. A disconnection or a data gap is shown by the status badge and a notice on the chart; MSAS does not invent missing candles.']},
  {h:'Importing a file',p:['Import CSV, TSV, TXT, JSON, JSONL or XLSX with + Import, by dropping a file on the chart, or with key U. Volume is optional; a missing Volume stays empty, not 0. Use one closed OHLC candle per row:'],code:SAMPLE_CSV,
   p2:['If the headers or the date order are unclear, confirm the column mapping and DMY / MDY in the dialog. Duplicate timestamps and invalid OHLC rows are rejected.']},
  {h:'Privacy and local service',p:['Imported files stay with your own local MSAS service only: the local server in its data folder, or the browser tab in the single-file offline build. They are not sent to any third party. Use ↓ JSON to export the current analysis snapshot when you need to share it.']},
  {h:'Reading the results',p:['Major / Internal levels follow a provisional interpretation of the source slides; an unclear trend stays UNKNOWN, never SIDEWAYS. MSAS is a replay and market-structure tool, not trading advice.']}]},
 vi:{title:'Trực tiếp / Phát lại / Nhập dữ liệu',subtitle:'Chế độ, nến đã đóng và nến đang hình thành, nhập tệp, dữ liệu cục bộ',sections:[
  {h:'Phát lại ngoại tuyến',p:['Dữ liệu mẫu và tệp đã nạp được phát lại như một danh sách cố định các nến đã đóng; huy hiệu trạng thái ghi OFFLINE REPLAY. Dùng nến đầu, nến trước, phát, nến sau hoặc thanh thời gian để di chuyển con trỏ; tốc độ từ 0.25x đến 8x.']},
  {h:'Trực tiếp',p:['Khi có nguồn trực tiếp được cấu hình, hãy chọn Provider, Symbol và Timeframe rồi nhấn Open. Huy hiệu hiển thị nhà cung cấp và trạng thái (ví dụ SYNCING, CONNECTING, BACKFILLING, LIVE, RECONNECTING, GAP, STALE, DELAYED, MARKET CLOSED, OFFLINE, ERROR). Nếu con trỏ bị kéo lùi sau nến mới nhất, huy hiệu thêm REPLAY; Go to Live hoặc Return to live đưa về nến mới nhất. Dữ liệu trực tiếp vẫn tiếp tục cập nhật khi Trợ giúp đang mở.']},
  {h:'Nến đã đóng và nến đang hình thành',p:['Chỉ nến đã đóng mới vào engine. Nến còn đang hình thành không bao giờ tạo swing, mức hay sự kiện. Mất kết nối hoặc thiếu dữ liệu được báo bằng huy hiệu trạng thái và thông báo trên biểu đồ; MSAS không tự tạo ra nến còn thiếu.']},
  {h:'Nhập tệp',p:['Nhập CSV, TSV, TXT, JSON, JSONL hoặc XLSX bằng + Import, bằng cách thả tệp lên biểu đồ, hoặc phím U. Volume là tùy chọn; Volume thiếu để trống, không phải 0. Mỗi dòng là một nến OHLC đã đóng:'],code:SAMPLE_CSV,
   p2:['Nếu tên cột hoặc thứ tự ngày chưa rõ, hãy xác nhận ánh xạ cột và DMY / MDY trong hộp thoại. Dòng trùng thời gian và OHLC không hợp lệ sẽ bị từ chối.']},
  {h:'Quyền riêng tư và dịch vụ cục bộ',p:['Tệp đã nạp chỉ được giữ bởi dịch vụ MSAS cục bộ của bạn: máy chủ cục bộ trong thư mục dữ liệu, hoặc tab trình duyệt ở bản ngoại tuyến một tệp. Tệp không được gửi cho bên thứ ba. Dùng ↓ JSON để xuất bản phân tích hiện tại khi cần chia sẻ.']},
  {h:'Đọc kết quả',p:['Mức Major / Internal theo diễn giải tạm thời từ các slide nguồn; xu hướng chưa rõ giữ là UNKNOWN, không bao giờ là SIDEWAYS. MSAS là công cụ phát lại và đọc cấu trúc thị trường, không phải lời khuyên giao dịch.']}]}}},
{id:'H03',icon:'controls',group:'ws',fig:'controls',text:{
 en:{title:'Chart controls',subtitle:'Pan, zoom, price axis, Auto Scale, Go to Live and keys',sections:[
  {h:'Pan',ul:['Drag in the plot: a horizontal drag moves the time window, a vertical drag moves the price range, a diagonal drag does both. In an offline dataset a drag never moves the replay cursor; on a live series dragging back replays closed candles and Go to Live returns to the head.','A horizontal mouse-wheel or trackpad scroll also pans time.']},
  {h:'Zoom',ul:['The mouse wheel over the plot zooms the time axis (8 to 200 candles in view); keys + and - do the same, and a pinch zooms on touch screens. Ctrl + wheel (trackpad pinch) is finer.']},
  {h:'Price axis, manual Y and Auto Scale',ul:['Drag the price axis on the right (or turn the wheel over it) to scale the price range. Dragging the plot vertically also makes the Y scale manual.','Auto Scale, key R, or a double-click on the price axis restore the automatic price scale only; the time window is not changed.']},
  {h:'Go to Live',ul:['Go to Live, key End, or the LIVE ▸ / Latest ▸ button return the time window to the newest candle. The price scale is not changed.']},
  {h:'Crosshair and cursor',ul:['The pointer is a crosshair. Hovering a candle shows its O, H, L, C in the top row and in a tooltip. A click or double-click in the plot does nothing: the cursor, the view and the price range stay.']},
  {h:'Time after the newest candle',ul:['With the cursor on the newest candle you can drag further left into empty future time, for example to see upcoming news. No candle or price is ever drawn there. The LIVE ▸ / Latest ▸ button goes back.']},
  {h:'Drawing tools',ul:['The toolbar on the left has line, ray, horizontal, vertical, rectangle, Fibonacci, measure and text. The magnet pulls every point, the first one included, to the O, H, L or C under the pointer. Hold Shift to keep a line exactly horizontal or vertical.','Select a drawing for its colour, line, text and templates; the gear opens all settings (for Fibonacci: levels, colours, background and, in Levels, a place each for value with price and for the level text). Templates, Save as… keeps a look under a name, with the text only if you tick it; the star makes it the default for new drawings of that tool. A template never changes drawings that already exist.','Drawings are yours only: they are saved in this browser and never change the analysis.']},
  {h:'Two charts',ul:['Chart layout (top bar) puts two charts left and right or top and bottom. Drag the bar between them to resize. Each chart has its own symbol and timeframe.','Four switches link them: Symbol, Interval, Crosshair and Visible range. With Visible range on, neither chart shows a candle that closes after the cursor of the other one.','With Crosshair on, the other chart also shows its own tooltip and O, H, L, C for the candle that contains the pointed time.']},
  {h:'USD news',ul:['Flags on the time axis are high-impact USD releases of the Forex Factory calendar at their exact time. Click one for the forecast, the previous value and a short explanation; the chip at the right end counts down to the next release.','The source publishes the current week only, without the actual value. Older weeks appear once this MSAS has been running in them. Data without a time zone gets no flags. The USD news button switches all of it off. The single-file offline build has no news.']},
  {h:'New York time and sessions',ul:['All chart times are New York time; the header shows EST (winter) or EDT (summer). Daily candles keep their own date. A file without a time zone keeps its written times; name its zone in Settings, Data source & instrument.','Solid lines mark the high and the low of the sessions Asia 20:00-00:00, London 02:00-05:00, New York AM 09:30-11:00 and New York PM 13:30-16:00. A line starts at the candle that made the level and ends at the first closed candle that touches it after the session; until then it runs past the newest candle. Settings, Sessions has the switches, colours and days. The lines are shown on timeframes of 30 minutes or less.']},
  {h:'Keyboard shortcuts',kv:[['← / →','Previous / next candle'],['Space','Play / pause'],['+ / -','Zoom in / out'],['End','Go to Live'],['R','Auto Scale'],['U','Import a file'],['?','Open Help'],['Esc','Close Help'],['Alt+T R H V F M B','Drawing tools (when the drawing toolbar is enabled in Settings): trend, ray, horizontal, vertical, Fibonacci, measure, rectangle'],['Delete / Ctrl+Z / Ctrl+Y','Remove the selected drawing / undo / redo'],['Shift, Ctrl (while drawing)','Shift: keep a line exactly horizontal or vertical. Ctrl: switch the magnet on or off while held'],['Double-click a drawing','Open its settings (style, text, levels); Ctrl+D duplicates it']],
   note:'Chart keys act when the focus is not in a form control.'}]},
 vi:{title:'Điều khiển biểu đồ',subtitle:'Kéo, thu phóng, trục giá, Auto Scale, Go to Live và phím tắt',sections:[
  {h:'Kéo (pan)',ul:['Kéo trong vùng vẽ: kéo ngang di chuyển cửa sổ thời gian, kéo dọc di chuyển khoảng giá, kéo chéo làm cả hai. Với dữ liệu ngoại tuyến, thao tác kéo không bao giờ di chuyển con trỏ phát lại; với chuỗi trực tiếp, kéo lùi sẽ phát lại các nến đã đóng và Go to Live đưa về nến mới nhất.','Cuộn ngang bằng con lăn chuột hoặc bàn di chuột cũng kéo trục thời gian.']},
  {h:'Thu phóng',ul:['Con lăn chuột trên vùng vẽ thu phóng trục thời gian (hiển thị 8 đến 200 nến); phím + và - cũng vậy, và chụm hai ngón để thu phóng trên màn hình cảm ứng. Ctrl + con lăn (chụm trên bàn di chuột) mịn hơn.']},
  {h:'Trục giá, Y thủ công và Auto Scale',ul:['Kéo trục giá bên phải (hoặc lăn chuột trên trục) để co giãn khoảng giá. Kéo dọc trong vùng vẽ cũng đặt thang Y ở chế độ thủ công.','Auto Scale, phím R, hoặc nhấp đúp trên trục giá chỉ khôi phục thang giá tự động; cửa sổ thời gian không đổi.']},
  {h:'Go to Live',ul:['Go to Live, phím End, hoặc nút LIVE ▸ / Latest ▸ đưa cửa sổ thời gian về nến mới nhất. Thang giá không đổi.']},
  {h:'Đường chữ thập và con trỏ',ul:['Con trỏ là đường chữ thập. Rê lên một nến hiện O, H, L, C ở hàng trên cùng và trong chú giải. Nhấp hoặc nhấp đúp trong vùng vẽ không làm gì: con trỏ phát lại, khung nhìn và khoảng giá giữ nguyên.']},
  {h:'Thời gian sau nến mới nhất',ul:['Khi con trỏ ở nến mới nhất, có thể kéo tiếp sang trái để thấy khoảng thời gian tương lai còn trống, ví dụ để xem tin sắp ra. Không có nến hay giá nào được vẽ ở đó. Nút TRỰC TIẾP ▸ / Mới nhất ▸ đưa về lại.']},
  {h:'Công cụ vẽ',ul:['Thanh công cụ bên trái có đường xu hướng, tia, ngang, dọc, hình chữ nhật, Fibonacci, đo và chữ. Nam châm hút mọi điểm, kể cả điểm đầu tiên, vào O, H, L hoặc C dưới con trỏ. Giữ Shift để đường ngang hoặc dọc tuyệt đối.','Chọn một hình vẽ để đổi màu, nét, chữ và mẫu; nút cài đặt mở toàn bộ tùy chọn (với Fibonacci: mức, màu, nền và, trong thẻ Mức, vị trí riêng cho giá trị kèm giá và cho chữ của mức). Mẫu, Lưu thành… lưu lại một kiểu theo tên, chỉ kèm nội dung chữ khi bạn chọn; dấu sao đặt mẫu làm mặc định cho hình vẽ mới của công cụ đó. Mẫu không bao giờ làm đổi các hình đã có.','Hình vẽ là của riêng bạn: được lưu trong trình duyệt này và không bao giờ làm thay đổi kết quả phân tích.']},
  {h:'Hai biểu đồ',ul:['Bố cục biểu đồ (thanh trên) đặt hai biểu đồ trái và phải hoặc trên và dưới. Kéo thanh ở giữa để đổi kích thước. Mỗi biểu đồ có mã và khung thời gian riêng.','Bốn công tắc liên kết hai biểu đồ: mã, khung thời gian, đường chữ thập và vùng hiển thị. Khi bật đồng bộ vùng hiển thị, không biểu đồ nào hiện nến đóng sau con trỏ của biểu đồ kia.','Khi bật đường chữ thập, biểu đồ kia cũng hiện chú giải và O, H, L, C của chính nó cho nến chứa thời điểm đang trỏ.']},
  {h:'Tin USD',ul:['Cờ trên trục thời gian là tin USD ảnh hưởng cao theo lịch Forex Factory, đặt đúng thời điểm ra tin. Nhấp vào cờ để xem dự báo, kỳ trước và giải thích ngắn; ô ở cuối trục đếm ngược tới tin kế tiếp.','Nguồn chỉ công bố tuần hiện tại và không có số liệu thực tế. Các tuần cũ chỉ có nếu MSAS này đã chạy trong tuần đó. Dữ liệu không có múi giờ sẽ không có cờ. Nút Tin USD tắt toàn bộ. Bản ngoại tuyến một tệp không có tin.']},
  {h:'Giờ New York và phiên giao dịch',ul:['Mọi giờ trên biểu đồ là giờ New York; dòng đầu ghi EST (mùa đông) hoặc EDT (mùa hè). Nến ngày giữ nguyên ngày của nó. File không có múi giờ giữ đúng giờ ghi trong file; hãy chọn múi giờ trong Cài đặt, mục Nguồn dữ liệu & mã.','Đường nét liền đánh dấu đỉnh và đáy của các phiên Á 20:00-00:00, London 02:00-05:00, New York sáng 09:30-11:00 và New York chiều 13:30-16:00. Đường bắt đầu tại nến tạo mức và kết thúc tại nến đã đóng đầu tiên chạm vào mức sau khi phiên kết thúc; trước đó đường chạy qua nến mới nhất. Cài đặt, mục Phiên giao dịch có công tắc, màu và số ngày. Đường chỉ hiển thị trên khung thời gian từ 30 phút trở xuống.']},
  {h:'Phím tắt',kv:[['← / →','Nến trước / nến sau'],['Space','Phát / tạm dừng'],['+ / -','Phóng to / thu nhỏ'],['End','Go to Live'],['R','Auto Scale'],['U','Nhập tệp'],['?','Mở Trợ giúp'],['Esc','Đóng Trợ giúp'],['Alt+T R H V F M B','Công cụ vẽ (khi thanh công cụ vẽ được bật trong Cài đặt): đường xu hướng, tia, ngang, dọc, Fibonacci, đo, hình chữ nhật'],['Delete / Ctrl+Z / Ctrl+Y','Xóa hình vẽ đang chọn / hoàn tác / làm lại'],['Shift, Ctrl (khi đang vẽ)','Shift: giữ đường ngang hoặc dọc tuyệt đối. Ctrl: tạm bật / tắt nam châm khi giữ'],['Nhấp đúp vào hình vẽ','Mở cài đặt (kiểu, chữ, mức); Ctrl+D để nhân bản']],
   note:'Phím biểu đồ chỉ hoạt động khi tiêu điểm không nằm trong ô nhập liệu.'}]}}}
];
const GROUP={H01:'ws',H02:'ws',H03:'ws',H04:'found',H05:'found',H06:'found',H07:'found',H08:'found',H09:'rev',H10:'rev',H11:'rev',H12:'rev',H13:'rev'};
const GROUP_ORDER=['ws','found','rev'];
const ICONS={
 help:'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.2 9.3a2.9 2.9 0 0 1 5.6 1c0 1.9-2.8 2.3-2.8 4M12 17.2h.01',back:'M19 12H5m0 0 6-6m-6 6 6 6',x:'M18 6 6 18M6 6l12 12',
 search:'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.5-4.5',chev:'m9 6 6 6-6 6',book:'M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5zM4 20.5A2.5 2.5 0 0 0 6.5 23H20',
 swing:'M3 17l5-8 4 5 4-9 5 12','inside-bar':'M5 4h14v16H5zM9 9h6v6H9z',filter:'M3 5h18l-7 8v6l-4 2v-8z',trend:'M3 17l6-6 4 4 8-9M15 6h6v6',
 layers:'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',reversal:'M7 4v13m0 0-3-3m3 3 3-3M17 20V7m0 0-3 3m3-3 3 3',cisd:'M4 18h16M7 18V9m5 9V5m5 13v-7',
 mss:'M3 8h18M3 16h18M8 4 4 8l4 4M16 12l4 4-4 4',gap:'M5 4v6m0 4v6M19 4v6m0 4v6M9 10h6v4H9z',audit:'M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7',
 start:'M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6-5.3-3-5.3 3 1.2-6L3.4 9.3l6-.7z',mode:'M3 12h4l3-8 4 16 3-8h4',controls:'M12 3v18M3 12h18M12 3 9.5 5.5M12 3l2.5 2.5M12 21l-2.5-2.5M12 21l2.5-2.5M3 12l2.5-2.5M3 12l2.5 2.5M21 12l-2.5-2.5M21 12l-2.5 2.5'
};

// ---------------------------------------------------------------- pure core: fact text, annotations, layout
const DIR={up:{en:'UP',vi:'TĂNG'},down:{en:'DOWN',vi:'GIẢM'},unknown:{en:'UNKNOWN',vi:'UNKNOWN'}};
const STR={strong:{en:'strong',vi:'mạnh'},weak:{en:'weak',vi:'yếu'}};
const PHASE={start:{en:'start',vi:'bắt đầu'},continue:{en:'continue',vi:'tiếp diễn'}};
const ACT={ignore:{en:'ignore',vi:'bỏ qua'},replace:{en:'replace',vi:'thay thế'}};
const L=(m,k,loc)=>(m[k]?m[k][loc]:String(k));
const nz=(v,loc)=>v==null?CHROME[loc].none:num(v);
function factText(x,loc){
 const vi=loc==='vi',d=k=>L(DIR,k,loc),C=vi?'nến':'candle';
 switch(x.check){
  case 'swing':return vi?`${x.id}: ${C} ${x.index}, giá ${num(x.price)}, biết tại ${C} ${x.knownAt}, trạng thái ${x.status}${x.structStatus?', '+x.structStatus:''}${x.supersededAt!=null?` (bị thay tại ${C} ${x.supersededAt})`:''}`
   :`${x.id}: ${C} ${x.index}, price ${num(x.price)}, known at ${C} ${x.knownAt}, status ${x.status}${x.structStatus?', '+x.structStatus:''}${x.supersededAt!=null?` (superseded at ${C} ${x.supersededAt})`:''}`;
  case 'noSwing':return x.at!=null?(vi?`${x.id} chưa tồn tại tại ${C} ${x.at}`:`${x.id} does not exist yet at ${C} ${x.at}`):(vi?`Không có swing ${x.id}`:`No swing ${x.id}`);
  case 'basicEvent':{const e=x.data||{};
   if(x.kind==='inside')return vi?`Inside Bar ${L(PHASE,e.phase,loc)} tại ${C} ${x.at}: biên nến mẹ ${num(e.low)}–${num(e.high)}`:`Inside Bar ${L(PHASE,e.phase,loc)} at ${C} ${x.at}: mother range ${num(e.low)}–${num(e.high)}`;
   if(x.kind==='breakout')return vi?`Phá biên ${d(e.direction)} tại ${C} ${x.at}`:`Breakout ${d(e.direction)} at ${C} ${x.at}`;
   if(x.kind==='classification'){const ty=e.type||(/H$/.test(e.classification)?'SH':'SL');return vi?`${e.classification} ${num(e.price)} (${ty}) được chấp nhận tại ${C} ${x.at}`:`${e.classification} ${num(e.price)} (${ty}) accepted at ${C} ${x.at}`;}
   if(x.kind==='trend')return vi?`Xu hướng ${d(e.direction)} tại ${C} ${x.at}`:`Trend ${d(e.direction)} at ${C} ${x.at}`;
   if(x.kind==='replace')return vi?`${e.type} ${L(ACT,e.action,loc)} tại ${C} ${x.at}`:`${e.type} ${L(ACT,e.action,loc)} at ${C} ${x.at}`;
   return `${x.kind} @${x.at}`;}
  case 'noBasicEvent':return vi?`Không có sự kiện ${x.kind}`:`No ${x.kind} event`;
  case 'trend':return vi?`Xu hướng tại ${C} ${x.at}: ${d(x.value)}`:`Trend at ${C} ${x.at}: ${d(x.value)}`;
  case 'event':{const e=x.data||{};
   switch(x.kind){
    case 'major_established':return vi?`Major được thiết lập tại ${C} ${x.at}: ${d(e.direction)}, MH ${num(e.majorHigh)}, ML ${num(e.majorLow)}`:`Major established at ${C} ${x.at}: ${d(e.direction)}, MH ${num(e.majorHigh)}, ML ${num(e.majorLow)}`;
    case 'internal_established':return vi?`Internal được thiết lập tại ${C} ${x.at}: ${d(e.direction)}`:`Internal established at ${C} ${x.at}: ${d(e.direction)}`;
    case 'internal_reversal':return vi?`Internal đảo chiều ${d(e.direction)} tại ${C} ${x.at}: phá mức ${num(e.brokenLevel)}`:`Internal reversal ${d(e.direction)} at ${C} ${x.at}: broke level ${num(e.brokenLevel)}`;
    case 'major_reversal':{const part=e.close!=null?(vi?`: Close ${num(e.close)} so với mức ${num(e.brokenLevel)} (${e.majorPivotId})`:`: Close ${num(e.close)} vs level ${num(e.brokenLevel)} (${e.majorPivotId})`):'';return vi?`${e.label} ${d(e.direction)} tại ${C} ${x.at}${part}`:`${e.label} ${d(e.direction)} at ${C} ${x.at}${part}`;}
    case 'mss_weak':return vi?`${e.label} ${d(e.direction)} tại ${C} ${x.at}: râu ${num(e.wick)}, Close ${num(e.close)}, mức ${num(e.brokenLevel)}`:`${e.label} ${d(e.direction)} at ${C} ${x.at}: wick ${num(e.wick)}, Close ${num(e.close)}, level ${num(e.brokenLevel)}`;
    case 'cisd':return vi?`${e.label} ${d(e.direction)} tại ${C} ${x.at}: Close ${num(e.close)} vượt Open tham chiếu ${num(e.referenceOpen)} (từ ${C} ${e.referenceStartIndex}); Main ${d(e.mainTrend)}`:`${e.label} ${d(e.direction)} at ${C} ${x.at}: Close ${num(e.close)} beyond reference Open ${num(e.referenceOpen)} (from ${C} ${e.referenceStartIndex}); Main ${d(e.mainTrend)}`;
    default:return `${x.kind} @${x.at}`;}}
  case 'noEvent':return vi?`Không có sự kiện ${x.kinds.join(', ')}`:`No ${x.kinds.join(', ')} event`;
  case 'state':{const p=[];
   p.push(`Main ${d(x.main)}`);if('majorHigh' in x)p.push(`MH ${nz(x.majorHigh,loc)}`);if('majorLow' in x)p.push(`ML ${nz(x.majorLow,loc)}`);if('internal' in x)p.push(`Internal ${d(x.internal)}`);
   return `${vi?'Trạng thái tại':'State at'} ${C} ${x.at}: ${p.join(', ')}`;}
  case 'fvg':return vi?`FVG ${d(x.direction)} ${L(STR,x.strength,loc)} tại ${C} ${x.at}: vùng ${num(x.bottom)}–${num(x.top)}`:`FVG ${d(x.direction)} ${L(STR,x.strength,loc)} at ${C} ${x.at}: zone ${num(x.bottom)}–${num(x.top)}`;
  case 'noFvg':return vi?'Không có FVG (so sánh nghiêm ngặt: bằng nhau không phải khoảng trống)':'No FVG (strict comparison: equal is not a gap)';
  case 'projection':return vi?`Đảo chiều đang hoạt động tại ${C} ${x.at}: ${x.active||CHROME.vi.none}${x.superseded?`; bị thay: ${x.superseded.join(', ')}`:''}`:`Active reversal at ${C} ${x.at}: ${x.active||CHROME.en.none}${x.superseded?`; superseded: ${x.superseded.join(', ')}`:''}`;
  case 'audit':return vi?`Nhật ký giữ ${x.count} sự kiện ${x.kinds.join(' / ')}`:`Audit keeps ${x.count} ${x.kinds.join(' / ')} events`;
  default:return String(x.check);
 }
}

// Nearest earlier candle whose high/low equals the engine price (levels carry no pivot index in the catalog).
function pivotIndex(rows,price,side,atMax){
 for(let j=Math.min(atMax,rows.length-1);j>=0;j--)if(rows[j][side]===price)return j;
 return Math.min(atMax,rows.length-1);
}
function deriveAnnotations(rows,expected,loc){
 const out=[],vi=loc==='vi',kn=new Map();
 const dot=(key,i,price,text,tone)=>out.push({key,kind:'dot',index:i,price,text,tone});
 const level=(key,i0,i1,price,text,tone)=>out.push({key,kind:'level',index:i0,index2:i1,price,text,tone});
 const zone=(key,i0,i1,lo,hi,text,tone)=>out.push({key,kind:'zone',index:i0,index2:i1,price:hi,priceLow:lo,priceHigh:hi,text,tone});
 const known=(i,text)=>{if(!kn.has(i))kn.set(i,{key:'known:'+i,kind:'known',index:i,text:null});if(text&&!kn.get(i).text)kn.get(i).text=text;};
 const K=i=>`${vi?'biết':'known'} @${i}`;
 const dirArrow=d=>d==='up'?'↑':'↓';
 expected.forEach((x,n)=>{
  const k='a'+n,e=x.data||{};
  if(x.check==='swing'){
   const rej=['inside_rejected','isb_rejected'].includes(x.status)||['ignored','superseded'].includes(x.structStatus);
   dot(k,x.index,x.price,`${x.id} ${num(x.price)}`,rej?'rej':'swing');known(x.knownAt,K(x.knownAt));
  }else if(x.check==='noSwing'&&x.at==null){
   const side=x.id.startsWith('SH')?'high':'low',vals=rows.map(r=>r[side]),best=side==='high'?Math.max(...vals):Math.min(...vals),first=vals.indexOf(best),eq=vals.filter(v=>v===best).length>1;
   dot(k,first,best,vi?`không có ${x.id.slice(0,2)}: ${eq?'bằng ':''}${num(best)}`:`no ${x.id.slice(0,2)}: ${eq?'equal ':''}${num(best)}`,'rej');
   if(eq)level(k+'l',first,rows.length-1,best,null,'rej');
  }else if(x.check==='basicEvent'){
   if(x.kind==='inside'){
    let m=x.at-1;if(x.data.phase!=='start'){m=-1;for(let j=x.at-1;j>=0;j--)if(rows[j].high===e.high&&rows[j].low===e.low){m=j;break;}if(m<0)m=Math.max(0,x.at-1);}
    zone(k,m,x.at,e.low,e.high,vi?`mẹ ${num(e.low)}–${num(e.high)}`:`mother ${num(e.low)}–${num(e.high)}`,'zone');
   }else if(x.kind==='breakout'){
    const p=e.direction==='up'?rows[x.at].high:rows[x.at].low;
    dot(k,x.at,p,`${vi?'phá':'breakout'} ${dirArrow(e.direction)} ${num(p)}`,'event');known(x.at,K(x.at));
   }else if(x.kind==='classification'){
    const side=(e.type||(/H$/.test(e.classification)?'SH':'SL'))==='SH'?'high':'low',j=pivotIndex(rows,e.price,side,x.at);
    dot(k,j,e.price,`${e.classification} ${num(e.price)}`,'swing');known(x.at,K(x.at));
   }else if(x.kind==='trend'){
    dot(k,x.at,rows[x.at].close,`${vi?'xu hướng':'trend'} ${dirArrow(e.direction)}`,'event');known(x.at,K(x.at));
   }
  }else if(x.check==='event'){
   if(x.kind==='major_established'){
    const a=pivotIndex(rows,e.majorHigh,'high',x.at),b=pivotIndex(rows,e.majorLow,'low',x.at);
    level(k+'h',a,x.at,e.majorHigh,`MH ${num(e.majorHigh)}`,'level');level(k+'l',b,x.at,e.majorLow,`ML ${num(e.majorLow)}`,'level');known(x.at,K(x.at));
   }else if(x.kind==='internal_established'){known(x.at,`internal ${dirArrow(e.direction)} @${x.at}`);
   }else if(x.kind==='internal_reversal'){
    const side=e.direction==='down'?'low':'high',j=pivotIndex(rows,e.brokenLevel,side,x.at);
    level(k,j,x.at,e.brokenLevel,`${e.direction==='down'?'iSL':'iSH'} ${num(e.brokenLevel)}`,'level');
    dot(k+'c',x.at,rows[x.at].close,`Close ${num(rows[x.at].close)}`,'event');known(x.at,K(x.at));
   }else if(x.kind==='major_reversal'&&e.brokenLevel!=null){
    const side=e.direction==='down'?'low':'high',j=pivotIndex(rows,e.brokenLevel,side,x.at);
    level(k,j,x.at,e.brokenLevel,`${e.direction==='down'?'ML':'MH'} ${num(e.brokenLevel)}`,'level');
    dot(k+'c',x.at,e.close,`${e.label} Close ${num(e.close)}`,'rev');known(x.at,K(x.at));
   }else if(x.kind==='mss_weak'){
    const side=e.direction==='down'?'high':'low',j=pivotIndex(rows,e.brokenLevel,e.direction==='down'?'high':'low',x.at);void side;
    level(k,j,x.at,e.brokenLevel,`${e.direction==='down'?'MH':'ML'} ${num(e.brokenLevel)}`,'level');
    dot(k+'w',x.at,e.wick,`C ${vi?'râu':'wick'} ${num(e.wick)}`,'weak');dot(k+'c',x.at,e.close,`Close ${num(e.close)}`,'weak');known(x.at,K(x.at));
   }else if(x.kind==='cisd'){
    level(k,e.referenceStartIndex,x.at,e.referenceOpen,`${vi?'Open tham chiếu':'ref Open'} ${num(e.referenceOpen)}`,'cisd');
    dot(k+'c',x.at,e.close,`B Close ${num(e.close)}`,'cisd');known(x.at,K(x.at));
   }
  }else if(x.check==='fvg'){
   zone(k,x.at-2,x.at,x.bottom,x.top,`FVG${x.direction==='up'?'+':'-'} ${L(STR,x.strength,loc)} ${num(x.bottom)}–${num(x.top)}`,'fvg');known(x.at,K(x.at));
  }else if(x.check==='noFvg'&&rows.length>=3){
   const a=rows[0].high,b=rows[rows.length-1].low;
   if(a===b)level(k,0,rows.length-1,a,`High(c1) = Low(c3) = ${num(a)}`,'rej');
   else{level(k+'a',0,rows.length-1,a,`High(c1) ${num(a)}`,'rej');level(k+'b',0,rows.length-1,b,`Low(c3) ${num(b)}`,'rej');}
  }
 });
 return [...out,...[...kn.values()].sort((p,q)=>p.index-q.index)];
}

const FONT='10px ui-monospace,"SFMono-Regular",Consolas,"Liberation Mono",monospace';
let measureCtx=null;
function textW(s){
 if(hasDoc){if(!measureCtx){measureCtx=document.createElement('canvas').getContext('2d');measureCtx.font=FONT;}return measureCtx.measureText(s).width;}
 return s.length*6;
}
const hit=(a,b,g=2)=>a.x<b.x+b.w+g&&b.x<a.x+a.w+g&&a.y<b.y+b.h+g&&b.y<a.y+a.h+g;

// Data-to-pixel mapping + label layout for one fixture. Pure: the same numbers feed the canvas and the tests.
function buildModel(fixtureId,loc,W,H,dpr){
 const rows=CAT.candles(fixtureId),f=CAT.FIXTURES[fixtureId],n=rows.length;
 const ann=deriveAnnotations(rows,f.expected,loc);
 let lo=Math.min(...rows.map(r=>r.low)),hi=Math.max(...rows.map(r=>r.high));
 for(const a of ann){if(a.price!=null){lo=Math.min(lo,a.price);hi=Math.max(hi,a.price);}if(a.priceLow!=null)lo=Math.min(lo,a.priceLow);}
 const span=hi-lo||1,pad=span*.06;
 const g={left:10,top:44,bottomGutter:18,W,H};
 g.innerW=W-g.left-10;g.bottom=H-52-0;g.innerH=g.bottom-g.top;
 g.min=lo-pad;g.max=hi+pad;g.step=g.innerW/n;g.dpr=dpr||1;
 const slotDev=g.step*g.dpr,wickDev=Math.max(1,Math.round(g.dpr));
 let bodyDev=Math.max(wickDev,Math.round(slotDev*.62));if(bodyDev>wickDev&&(bodyDev-wickDev)%2)bodyDev-=1;
 g.bodyDev=bodyDev;g.wickDev=wickDev;g.bodyW=bodyDev/g.dpr;
 const yAt=p=>g.top+(g.max-p)/(g.max-g.min)*g.innerH,xAt=i=>g.left+(i+.5)*g.step;
 const candles=rows.map((r,i)=>({i,x:xAt(i),yHigh:yAt(r.high),yLow:yAt(r.low),yTop:yAt(Math.max(r.open,r.close)),yBottom:yAt(Math.min(r.open,r.close)),up:r.close>=r.open}));
 const obstacles=candles.map(c=>({x:c.x-g.bodyW/2-1,y:c.yHigh-1,w:g.bodyW+2,h:c.yLow-c.yHigh+2,kind:'candle'}));
 const model={fixtureId,locale:loc,W,H,n,rows,geo:g,yAt,xAt,candles,zones:[],levels:[],dots:[],knowns:[],labels:[]};
 const labelReq=[];
 for(const a of ann){
  if(a.kind==='zone'){const z={key:a.key,x0:xAt(a.index)-g.step/2,x1:xAt(a.index2)+g.step/2,y0:yAt(a.priceHigh),y1:yAt(a.priceLow),priceHigh:a.priceHigh,priceLow:a.priceLow,tone:a.tone,text:a.text};model.zones.push(z);
   labelReq.push({key:a.key,text:a.text,ax:z.x0+4,ay:z.y0,tone:a.tone,price:a.priceHigh,index:a.index,kind:'zone'});}
  else if(a.kind==='level'){const l={key:a.key,x0:xAt(a.index),x1:xAt(a.index2)+g.step/2,y:yAt(a.price),price:a.price,tone:a.tone,text:a.text,index:a.index,index2:a.index2};model.levels.push(l);
   if(a.text)labelReq.push({key:a.key,text:a.text,ax:l.x1,ay:l.y,tone:a.tone,price:a.price,index:a.index2,kind:'level'});}
  else if(a.kind==='dot'){const d={key:a.key,x:xAt(a.index),y:yAt(a.price),price:a.price,index:a.index,tone:a.tone,text:a.text};model.dots.push(d);
   labelReq.push({key:a.key,text:a.text,ax:d.x,ay:d.y,tone:a.tone,price:a.price,index:a.index,kind:'dot'});}
  else if(a.kind==='known'){const x=xAt(a.index)+g.step/2;model.knowns.push({key:a.key,x,index:a.index,text:a.text});
   if(a.text)labelReq.push({key:a.key,text:a.text,ax:x,ay:g.top-6,tone:'known',price:null,index:a.index,kind:'known'});}
 }
 // dot anchors are obstacles too (small), then place labels nearest-first without touching candles, anchors or each other
 for(const d of model.dots)obstacles.push({x:d.x-4,y:d.y-4,w:8,h:8,kind:'dot'});
 const placed=[];
 for(const r of labelReq){
  const w=Math.ceil(textW(r.text))+10,h=15,ax=r.ax,ay=r.ay;let best=null;
  const ok=rc=>rc.x>=2&&rc.y>=2&&rc.x+rc.w<=W-2&&rc.y+rc.h<=H-20&&![...obstacles,...placed].some(o=>hit(rc,o));
  search:for(let rad=0;rad<=520;rad+=5){
   const steps=rad===0?1:Math.max(8,Math.round(rad/4));
   for(let s=0;s<steps;s++){
    const th=-Math.PI/2+(s%2?1:-1)*Math.floor((s+1)/2)*(2*Math.PI/steps);   // above first, then alternate sides
    const cx=ax+Math.cos(th)*rad*1.6,cy=ay+Math.sin(th)*rad;
    const rc={x:Math.round(cx-w/2),y:Math.round(cy-h/2),w,h,kind:'label'};
    if(ok(rc)){best=rc;break search;}
   }
  }
  if(!best)best={x:Math.max(2,Math.min(W-w-2,Math.round(ax-w/2))),y:2+placed.length*17%(H-30),w,h,kind:'label'};
  placed.push(best);
  const nx=Math.max(best.x,Math.min(ax,best.x+best.w)),ny=Math.max(best.y,Math.min(ay,best.y+best.h));
  model.labels.push({key:r.key,text:r.text,tone:r.tone,kind:r.kind,price:r.price,index:r.index,anchor:{x:ax,y:ay},rect:best,leader:(nx!==ax||ny!==ay)?{x:nx,y:ny}:null});
 }
 return model;
}
function topicIdsOf(CATALOG){return CATALOG?CATALOG.ARTICLES.map(a=>a.id):[];}

// ---------------------------------------------------------------- topic registry (UI guides + catalog articles)
function allTopics(loc){
 const ui=UI_ARTICLES.map(a=>({id:a.id,icon:a.icon,title:a.text[loc].title,subtitle:a.text[loc].subtitle,group:GROUP[a.id],ui:true}));
 const cat=CAT?CAT.topics(loc).map(t=>({...t,group:GROUP[t.id]||'rev',ui:false})):[];
 return [...ui,...cat];
}
function statusOf(id){
 if(id==='H12')return 'exp';
 const u=UI_ARTICLES.find(a=>a.id===id);if(u)return 'ui';
 const a=CAT&&CAT.ARTICLES.find(x=>x.id===id);return a&&/provisional/.test(a.rule.status)?'prov':'source';
}
const core={CHROME,UI_ARTICLES,GROUP,factText,deriveAnnotations,buildModel,allTopics,statusOf,pivotIndex,topicIdsOf,textW};

// ---------------------------------------------------------------- DOM
if(!hasDoc)return {core,pub:null,boot(){}};

const SVGNS='http://www.w3.org/2000/svg';
const st={open:false,view:'dir',topic:null,verdict:'accepted',ex:{accepted:0,rejected:0},query:'',dirScroll:0,opener:null,lastTopic:null,model:null,fixture:null};
let drawer=null,body=null,headEl=null,footEl=null,ro=null,mounted=null;
const lang=()=>document.documentElement.lang==='vi'?'vi':'en';
const T=()=>CHROME[lang()];
function el(tag,attrs,...kids){
 const e=document.createElement(tag);
 if(attrs)for(const [k,v] of Object.entries(attrs)){
  if(v==null||v===false)continue;
  if(k==='class')e.className=v;else if(k==='text')e.textContent=v;else if(k.startsWith('on'))e.addEventListener(k.slice(2),v);else e.setAttribute(k,v===true?'':v);
 }
 for(const c of kids.flat())if(c!=null)e.append(c.nodeType?c:document.createTextNode(String(c)));
 return e;
}
function svgEl(tag,attrs,...kids){
 const e=document.createElementNS(SVGNS,tag);
 for(const [k,v] of Object.entries(attrs||{}))e.setAttribute(k,v);
 for(const c of kids.flat())if(c!=null)e.append(c.nodeType?c:document.createTextNode(String(c)));
 return e;
}
const icon=(name,cls)=>svgEl('svg',{viewBox:'0 0 24 24','aria-hidden':'true',class:'mh-ic'+(cls?' '+cls:''),focusable:'false'},svgEl('path',{d:ICONS[name]||ICONS.book}));
const norm=s=>String(s).normalize('NFD').replace(/[̀-ͯ]/g,'').replace(/đ/g,'d').toLowerCase();
const topicTitle=id=>{const t=allTopics(lang()).find(x=>x.id===id);return t?t.title:id;};

// text with clickable topic cross-references (H05) and a badge for the catalog's "not defined" phrase
function rich(parent,text){
 const nd=CAT?[CAT.NOT_DEFINED.en,CAT.NOT_DEFINED.vi]:[],ids=new Set(allTopics('en').map(t=>t.id));
 const re=new RegExp('('+nd.map(s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).concat(['\\bH(?:0[1-9]|1[0-3])\\b']).join('|')+')','g');
 text.split(re).forEach(part=>{
  if(!part)return;
  if(nd.includes(part))parent.append(el('span',{class:'mh-nd',text:part}));
  else if(/^H(?:0[1-9]|1[0-3])$/.test(part)&&ids.has(part))parent.append(el('button',{type:'button',class:'mh-xref','data-help-topic':part,'aria-label':fmt(T().seeAlso,{id:part,title:topicTitle(part)}),text:part}));
  else parent.append(document.createTextNode(part));
 });
 return parent;
}
const para=t=>rich(el('p',{class:'mh-p'}),t);
const section=(h,...kids)=>el('section',{class:'mh-sec'},el('h4',{class:'mh-h'},h),...kids);
const list=(tag,items)=>{const l=el(tag,{class:'mh-list'});items.forEach(t=>l.append(rich(el('li'),t)));return l;};

// ---------------------------------------------------------------- figures for UI guides (schematics, not screenshots)
function svgText(x,y,t,o={}){return svgEl('text',{x,y,'font-size':o.s||9,fill:o.f||'#0b1b2b','text-anchor':o.a||'start','font-weight':o.w||600,'font-family':'ui-sans-serif,system-ui,sans-serif'},t);}
function callout(x,y,n){return svgEl('g',{},svgEl('circle',{cx:x,cy:y,r:7,fill:'#0b1b2b'}),svgText(x,y+3,String(n),{a:'middle',f:'#fff',s:9,w:700}));}
function figLayout(loc){
 const vi=loc==='vi',s=svgEl('svg',{viewBox:'0 0 400 230',class:'mh-svg',role:'img','aria-label':vi?'Sơ đồ bố cục MSAS: thanh trên, biểu đồ, thanh cấu trúc, cột thông báo, điều khiển phát lại':'Schematic of the MSAS layout: top bar, chart, structure bar, notification rail, replay transport'});
 s.append(svgEl('title',{},vi?'Bố cục MSAS':'MSAS layout'),svgEl('rect',{x:0,y:0,width:400,height:230,rx:6,fill:'#0f1c26'}));
 s.append(svgEl('rect',{x:8,y:8,width:384,height:26,rx:4,fill:'#17303d'}));
 ['DATA','+ Import','↓ JSON','?','Settings','EN/VI'].forEach((t,i)=>s.append(svgText(18+i*58,25,t,{f:'#e6f5fa',s:9})));
 s.append(svgEl('rect',{x:8,y:40,width:270,height:128,rx:4,fill:'#c6d2df'}));
 [[40,120,24],[56,104,26],[72,98,28],[88,86,30],[104,92,22],[120,76,30],[136,70,24],[152,60,26],[168,66,22],[184,52,28],[200,58,24],[216,46,26]].forEach(([x,y,h],i)=>{s.append(svgEl('rect',{x,y,width:7,height:h,fill:i%3===1?'#66bb6a':'#fff',stroke:'#000','stroke-opacity':.6}));});
 s.append(svgText(14,52,'INDICATORS  Inside · S+ · C · B',{s:8}),svgText(200,162,'Auto Scale · Go to Live',{s:8,a:'start'}));
 s.append(svgEl('rect',{x:8,y:172,width:270,height:20,rx:4,fill:'#17303d'}),svgText(14,185,'MAIN / MAJOR  MH ML   ·   INTERNAL  iSH iSL',{f:'#e6f5fa',s:8.5}));
 s.append(svgEl('rect',{x:284,y:40,width:108,height:152,rx:4,fill:'#10202b',stroke:'#294151'}),svgText(292,56,vi?'THÔNG BÁO':'NOTIFICATIONS',{f:'#9db0be',s:8}),svgText(292,74,vi?'Cấu trúc tại nến đóng':'Structure at close',{f:'#e6f5fa',s:8}),svgText(292,92,vi?'Sự kiện mới nhất':'Latest event',{f:'#e6f5fa',s:8}),svgText(292,110,vi?'Sự kiện gần đây':'Recent events',{f:'#e6f5fa',s:8}));
 s.append(svgEl('rect',{x:8,y:198,width:384,height:24,rx:4,fill:'#17303d'}),svgText(18,214,'|◀  ◀  ▶ Play  ▶  1× ────────●──────────',{f:'#e6f5fa',s:9}));
 [[16,20,1],[262,60,2],[262,182,3],[374,50,4],[380,210,5]].forEach(([x,y,n])=>s.append(callout(x,y,n)));
 return s;
}
function figControls(loc){
 const vi=loc==='vi',s=svgEl('svg',{viewBox:'0 0 400 220',class:'mh-svg',role:'img','aria-label':vi?'Sơ đồ điều khiển biểu đồ: kéo ngang, dọc, chéo, thu phóng bằng con lăn, kéo trục giá, Auto Scale, Go to Live':'Schematic of the chart controls: horizontal, vertical and diagonal drag, wheel zoom, price-axis drag, Auto Scale, Go to Live'});
 s.append(svgEl('title',{},vi?'Điều khiển biểu đồ':'Chart controls'),svgEl('rect',{x:0,y:0,width:400,height:220,rx:6,fill:'#0f1c26'}),svgEl('rect',{x:10,y:10,width:300,height:170,fill:'#c6d2df'}),svgEl('rect',{x:310,y:10,width:80,height:170,fill:'#b3c1d1'}));
 [[40,70,40],[66,60,44],[92,64,36],[118,50,46],[144,56,38],[170,44,44],[196,50,34],[222,40,42],[248,46,30]].forEach(([x,y,h],i)=>s.append(svgEl('rect',{x,y,width:10,height:h,fill:i%3===1?'#66bb6a':'#fff',stroke:'#000','stroke-opacity':.6})));
 const arrow=(x1,y1,x2,y2)=>svgEl('path',{d:`M${x1} ${y1}L${x2} ${y2}`,stroke:'#a3202f','stroke-width':2,'marker-start':'url(#mhA)','marker-end':'url(#mhA)',fill:'none'});
 s.append(svgEl('defs',{},svgEl('marker',{id:'mhA',viewBox:'0 0 8 8',refX:4,refY:4,markerWidth:6,markerHeight:6,orient:'auto-start-reverse'},svgEl('path',{d:'M0 0L8 4L0 8z',fill:'#a3202f'}))));
 s.append(arrow(60,30,180,30),svgText(120,24,vi?'kéo ngang = thời gian':'drag = time',{a:'middle',s:8.5}),arrow(30,50,30,150),svgText(34,158,vi?'kéo dọc = giá (Y thủ công)':'drag = price (Y manual)',{s:8.5}),arrow(210,90,270,140),svgText(236,128,vi?'chéo = cả hai':'diagonal = both',{s:8.5}));
 s.append(svgText(150,172,vi?'con lăn = thu phóng 8-200 nến':'wheel = zoom 8–200 candles',{a:'middle',s:8.5}),arrow(350,40,350,150),svgText(350,166,vi?'kéo trục giá':'drag price axis',{a:'middle',s:8.5}),svgText(350,176,vi?'nhấp đúp = Auto':'dbl-click = Auto',{a:'middle',s:7.5}));
 s.append(svgEl('rect',{x:10,y:188,width:120,height:22,rx:4,fill:'#17303d'}),svgText(70,203,'Auto Scale · R',{a:'middle',f:'#e6f5fa',s:9}),svgEl('rect',{x:140,y:188,width:130,height:22,rx:4,fill:'#17303d'}),svgText(205,203,'Go to Live · End',{a:'middle',f:'#e6f5fa',s:9}));
 return s;
}

// ---------------------------------------------------------------- diagram canvas
function paintDiagram(canvas,model,dpr){
 const g=model.geo,W=model.W,H=model.H,ctx=canvas.getContext('2d');
 canvas.width=Math.round(W*dpr);canvas.height=Math.round(H*dpr);canvas.style.width=W+'px';canvas.style.height=H+'px';
 ctx.setTransform(1,0,0,1,0,0);ctx.fillStyle=THEME.background;ctx.fillRect(0,0,canvas.width,canvas.height);   // solid, no grid
 ctx.setTransform(dpr,0,0,dpr,0,0);
 const px=1/dpr,TONE={swing:'#1f4f8f',event:'#1b3a5c',level:'#1b3a5c',rej:'#9a1b2b',rev:'#a3202f',weak:'#7a5200',cisd:'#5b32a0',fvg:'#7a5200',zone:'#1b3a5c',known:'#33475b'};
 const fillRow=(x,y,w,h,color,alpha)=>{ctx.save();ctx.globalAlpha=alpha==null?1:alpha;ctx.fillStyle=color;ctx.fillRect(x,y,w,h);ctx.restore();};
 const rowOf=y=>Math.round(y*dpr)/dpr;
 // zones, then dashed levels (1 device px, on the row of the annotated price), then known-at dotted lines: all behind the candles
 for(const z of model.zones){const c=z.tone==='fvg'?'#e0a030':'#5b7fa6';fillRow(z.x0,rowOf(z.y0),z.x1-z.x0,rowOf(z.y1)-rowOf(z.y0),c,.32);
  for(const y of [z.y0,z.y1])for(let x=z.x0;x<z.x1;x+=7)fillRow(x,rowOf(y),Math.min(4,z.x1-x),px,TONE[z.tone]||'#1b3a5c');}
 for(const l of model.levels){const c=TONE[l.tone]||'#1b3a5c';for(let x=l.x0;x<l.x1;x+=8)fillRow(x,rowOf(l.y),Math.min(5,l.x1-x),px,c);}
 for(const k of model.knowns){const x=Math.round(k.x*dpr)/dpr;for(let y=g.top-8;y<g.bottom+6;y+=5)fillRow(x,y,px,2.5,TONE.known,.8);}
 // candles: wicks only outside the body (opaque), then body, then a 1 device px border; same geometry rules as the chart
 const R=(a,b,c,d)=>ctx.fillRect(a/dpr,b/dpr,c/dpr,d/dpr);
 for(const c of model.candles){
  const r=model.rows[c.i],s=c.up?THEME.candles.up:THEME.candles.down,left=Math.round(c.x*dpr-g.bodyDev/2),wl=left+(g.bodyDev-g.wickDev)/2;
  const yt=Math.round(c.yTop*dpr),bh=Math.max(1,Math.round(c.yBottom*dpr)-yt),yh=Math.round(c.yHigh*dpr),yl=Math.round(c.yLow*dpr);void r;
  const paint=(color,alpha,fn)=>{ctx.save();ctx.globalAlpha=alpha;ctx.fillStyle=color;fn();ctx.restore();};
  paint(s.wick,s.wickOpacity,()=>{if(yh<yt)R(wl,yh,g.wickDev,yt-yh);if(yl>yt+bh)R(wl,yt+bh,g.wickDev,yl-yt-bh);});
  paint(s.body,s.bodyOpacity,()=>R(left,yt,g.bodyDev,bh));
  paint(s.border,s.borderOpacity,()=>{R(left,yt,g.bodyDev,1);if(bh>1)R(left,yt+bh-1,g.bodyDev,1);if(bh>2){R(left,yt+1,1,bh-2);if(g.bodyDev>1)R(left+g.bodyDev-1,yt+1,1,bh-2);}});
 }
 // anchors, leaders, label pills
 for(const d of model.dots){ctx.beginPath();ctx.arc(d.x,d.y,3.4,0,Math.PI*2);ctx.fillStyle=TONE[d.tone]||'#1b3a5c';ctx.fill();ctx.lineWidth=1.2;ctx.strokeStyle='#fff';ctx.stroke();}
 ctx.font=FONT;ctx.textBaseline='middle';
 for(const lb of model.labels){
  const c=TONE[lb.tone]||'#1b3a5c',r=lb.rect;
  if(lb.leader){ctx.beginPath();ctx.moveTo(lb.anchor.x,lb.anchor.y);ctx.lineTo(lb.leader.x,lb.leader.y);ctx.lineWidth=1;ctx.strokeStyle=c;ctx.stroke();}
  ctx.fillStyle='rgba(255,255,255,.94)';ctx.fillRect(r.x,r.y,r.w,r.h);ctx.lineWidth=1;ctx.strokeStyle=c;ctx.strokeRect(r.x+.5,r.y+.5,r.w-1,r.h-1);
  ctx.fillStyle='#0b1b2b';ctx.fillText(lb.text,r.x+5,r.y+r.h/2+.5);
 }
 // candle index row (the "candle N" numbers used by the known-at labels and the facts list)
 ctx.fillStyle='#2a3d50';ctx.font='9px ui-sans-serif,system-ui,sans-serif';ctx.textAlign='center';
 const every=g.step>=15?1:2;for(let i=0;i<model.n;i+=every)ctx.fillText(String(i),model.candles[i].x,H-8);
 ctx.textAlign='start';
}

function diagramBlock(loc,fixtureId,exampleCaption,factsId){
 const t=CHROME[loc],wrap=el('div',{class:'mh-canvas-wrap'});
 const canvas=el('canvas',{class:'mh-canvas',role:'img','aria-label':`${exampleCaption||fixtureId} (${t.synthetic})`,'aria-describedby':factsId});
 wrap.append(canvas);
 const render=()=>{
  const W=Math.max(220,Math.floor(wrap.clientWidth||canvas.parentNode?.clientWidth||340)),H=Math.max(230,Math.min(300,Math.round(W*.62))),dpr=window.devicePixelRatio||1;
  st.model=buildModel(fixtureId,loc,W,H,dpr);st.fixture=fixtureId;paintDiagram(canvas,st.model,dpr);
  canvas.dataset.fixture=fixtureId;canvas.dataset.dpr=String(dpr);
 };
 return {wrap,render};
}

// ---------------------------------------------------------------- views
function buildShell(){
 if(drawer)return;
 const closeBtn=el('button',{type:'button',class:'mh-icon-btn mh-close','data-fid':'close',onclick:()=>close()},icon('x'));
 const backBtn=el('button',{type:'button',class:'mh-back','data-fid':'back',hidden:true,onclick:()=>showDirectory({restore:true})},icon('back'),el('span',{class:'mh-back-t'}));
 headEl=el('header',{class:'mh-bar'},backBtn,el('div',{class:'mh-brand'},icon('book','mh-brand-ic'),el('div',{class:'mh-brand-t'},el('b',{class:'mh-title'}),el('small',{class:'mh-sub'}))),el('span',{class:'mh-esc','aria-hidden':'true'}),closeBtn);
 body=el('div',{class:'mh-body',tabindex:'-1',id:'mhBody'});
 footEl=el('footer',{class:'mh-foot'},el('span',{class:'mh-foot-l'}),el('span',{class:'mh-foot-r'}));
 const label=el('h2',{id:'mhDlgTitle',class:'sr-only'});
 drawer=el('aside',{class:'mh-drawer',id:'helpDrawer',role:'dialog','aria-modal':'false','aria-labelledby':'mhDlgTitle',hidden:true},label,headEl,body,footEl);
 drawer.addEventListener('keydown',onDrawerKey);
 document.body.append(drawer);
 if(window.ResizeObserver){ro=new ResizeObserver(()=>{if(mounted&&mounted.wrap.isConnected){const w=Math.floor(mounted.wrap.clientWidth);if(w&&w!==mounted.w){mounted.w=w;mounted.render();}}});}
}
function chromeText(){
 const t=T(),loc=lang();
 drawer.setAttribute('lang',loc);
 drawer.querySelector('#mhDlgTitle').textContent=t.dirTitle;
 drawer.setAttribute('aria-label',t.dirTitle);
 headEl.querySelector('.mh-title').textContent=t.dirTitle;headEl.querySelector('.mh-sub').textContent=t.dirSub;
 headEl.querySelector('.mh-back-t').textContent=t.back;headEl.querySelector('.mh-esc').textContent=t.esc;
 const c=headEl.querySelector('.mh-close');c.setAttribute('aria-label',t.close);c.title=t.close+' (Esc)';
 headEl.classList.toggle('is-article',st.view==='article');headEl.querySelector('.mh-back').hidden=st.view!=='article';
}
function setFoot(left,right){footEl.querySelector('.mh-foot-l').textContent=left;footEl.querySelector('.mh-foot-r').textContent=right;}

function renderDirectory(){
 const t=T(),loc=lang(),topics=allTopics(loc),others=allTopics(loc==='vi'?'en':'vi'),q=norm(st.query.trim());
 body.replaceChildren();
 const search=el('div',{class:'mh-search'},icon('search'),el('input',{type:'search',class:'mh-search-in','data-fid':'search',placeholder:t.searchPh,'aria-label':t.search,value:st.query,autocomplete:'off',spellcheck:'false',
  oninput:e=>{st.query=e.target.value;renderList(list,e.target.value);}}));
 const list=el('nav',{class:'mh-dir','aria-label':t.topics});
 const renderList=(host,query)=>{
  host.replaceChildren();const qq=norm(query.trim());let shown=0;
  for(const g of GROUP_ORDER){
   const items=topics.filter(x=>x.group===g&&(!qq||[x.id,x.title,x.subtitle,others.find(o=>o.id===x.id)?.title,others.find(o=>o.id===x.id)?.subtitle].some(s=>s&&norm(s).includes(qq))));
   if(!items.length)continue;shown+=items.length;
   const ul=el('ul',{class:'mh-topics'});
   items.forEach(x=>ul.append(el('li',null,el('button',{type:'button',class:'mh-topic','data-topic':x.id,'data-fid':'t-'+x.id,onclick:()=>showArticle(x.id)},icon(x.icon,'mh-topic-ic'),
    el('span',{class:'mh-topic-t'},el('b',{text:x.title}),el('small',{text:x.subtitle})),icon('chev','mh-chev')))));
   host.append(el('h3',{class:'mh-grp'},t['grp_'+g]),ul);
  }
  if(!shown)host.append(el('p',{class:'mh-empty',role:'status',text:t.noResults}));
 };
 renderList(list,st.query);void q;
 body.append(search,list);
 chromeText();setFoot(t.gating,t.ready);
 detachDiagram();
}
function detachDiagram(){if(ro&&mounted)ro.disconnect();mounted=null;st.model=null;st.fixture=null;}

function renderArticle(){
 const t=T(),loc=lang(),id=st.topic;
 body.replaceChildren();detachDiagram();
 const all=allTopics(loc),idx=all.findIndex(x=>x.id===id),ui=UI_ARTICLES.find(a=>a.id===id),art=ui?null:(CAT&&CAT.article(id,loc));
 if(!ui&&!art){body.append(el('p',{class:'mh-empty',text:t.noResults}));return;}
 const tt=all[idx],group=t['grp_'+(GROUP[id]||'rev')];
 const stKey=statusOf(id),stLabel={ui:t.uiGuide,source:t.stSource,prov:t.stProv,exp:t.stExp}[stKey];
 const a=el('article',{class:'mh-article','aria-labelledby':'mhArtTitle','data-topic':id,'data-status':stKey});
 a.append(el('div',{class:'mh-eyebrow'},`${group} · ${fmt(t.topicOf,{n:idx+1,N:all.length})}`),
  el('h3',{id:'mhArtTitle',class:'mh-art-title',tabindex:'-1',text:tt.title}),
  el('p',{class:'mh-lead',text:tt.subtitle}),
  el('span',{class:'mh-chip mh-chip-'+stKey,text:stLabel}));
 let footLeft='';
 if(ui){
  const tx=ui.text[loc];
  tx.sections.forEach(s=>{
   const parts=[];
   if(s.p)s.p.forEach(p=>parts.push(para(p)));
   if(s.code)parts.push(el('pre',{class:'mh-code mono'},s.code));
   if(s.p2)s.p2.forEach(p=>parts.push(para(p)));
   if(s.ul)parts.push(list('ul',s.ul));
   if(s.ol)parts.push(list('ol',s.ol));
   if(s.kv){const dl=el('dl',{class:'mh-kv'});s.kv.forEach(([k,v])=>dl.append(el('dt',{class:'mono',text:k}),el('dd',{text:v})));parts.push(dl);if(s.note)parts.push(el('p',{class:'mh-note',text:s.note}));}
   a.append(section(s.h,...parts));
   if(s===tx.sections[0]&&ui.fig){
    const fig=el('figure',{class:'mh-fig'},ui.fig==='layout'?figLayout(loc):figControls(loc),el('figcaption',{text:t.figCaption}));a.append(fig);
   }
  });
  footLeft=`${t.rule}: ${t.uiRule}`;
 }else{
  a.append(section(t.confirms,para(art.confirms)),section(t.notConfirms,para(art.notConfirms)),section(t.inputs,para(art.inputs)));
  a.append(section(t.checks,list('ol',art.checks)));
  const heading=t.example;
  const exBox=el('section',{class:'mh-sec mh-examples'},el('div',{class:'mh-ex-head'},el('h4',{class:'mh-h',text:heading})));
  const byV={accepted:art.examples.filter(e=>e.verdict==='accepted'),rejected:art.examples.filter(e=>e.verdict==='rejected')};
  if(!byV[st.verdict].length)st.verdict=byV.accepted.length?'accepted':'rejected';
  const tabs=el('div',{class:'mh-tabs',role:'tablist','aria-label':t.verdict});
  ['accepted','rejected'].forEach(v=>{if(!byV[v].length)return;
   tabs.append(el('button',{type:'button',role:'tab',class:'mh-tab','data-fid':'tab-'+v,'data-verdict':v,id:'mhTab-'+v,'aria-selected':String(st.verdict===v),'aria-controls':'mhPanel',tabindex:st.verdict===v?'0':'-1',
    onclick:()=>{st.verdict=v;rerender();}},t[v]));});
  exBox.firstChild.append(tabs);
  const cur=byV[st.verdict],ix=Math.min(st.ex[st.verdict]||0,cur.length-1),ex=cur[ix];
  const panel=el('div',{class:'mh-panel',role:'tabpanel',id:'mhPanel','aria-labelledby':'mhTab-'+st.verdict,'data-fixture':ex.fixture});
  if(cur.length>1)panel.append(el('div',{class:'mh-pager'},el('button',{type:'button',class:'mh-pg','data-fid':'ex-prev','aria-label':t.prev,title:t.prev,onclick:()=>{st.ex[st.verdict]=(ix+cur.length-1)%cur.length;rerender();}},icon('back')),
   el('span',{class:'mh-pg-n','aria-live':'polite',text:fmt(t.exampleN,{i:ix+1,n:cur.length})}),
   el('button',{type:'button',class:'mh-pg','data-fid':'ex-next','aria-label':t.next,title:t.next,onclick:()=>{st.ex[st.verdict]=(ix+1)%cur.length;rerender();}},icon('chev'))));
  const factsId='mhFacts';
  const dg=diagramBlock(loc,ex.fixture,ex.caption,factsId);
  panel.append(el('figure',{class:'mh-fig'},dg.wrap,el('figcaption',{class:'mh-figcap'},el('b',{text:ex.caption}),el('span',{class:'mh-synth',text:` · ${t.synthetic}`}))));
  const facts=el('ul',{class:'mh-facts',id:factsId,'aria-label':t.facts});
  CAT.FIXTURES[ex.fixture].expected.forEach(x=>facts.append(el('li',{text:factText(x,loc)})));
  panel.append(el('div',{class:'mh-facts-wrap'},el('h5',{class:'mh-h5',text:t.facts}),facts));
  exBox.append(panel);a.append(exBox);
  mounted={wrap:dg.wrap,render:dg.render,w:0};
  // notices: FVG experimental box exactly as the catalog flags it; provisional parts; H07 educational note
  if(id==='H12'){const thr=art.checks.find(c=>/provisional policy/.test(c)||/chính sách tạm thời/.test(c))||t.expTx;a.append(el('div',{class:'mh-warn mh-warn-exp',role:'note'},el('b',{text:t.expHd}),para(thr),para(t.expTx)));}
  else if(stKey==='prov')a.append(el('div',{class:'mh-warn mh-warn-prov',role:'note'},el('b',{text:t.provHd}),para(t.provTx)));
  if(id==='H07')a.append(el('div',{class:'mh-warn mh-warn-edu',role:'note'},el('b',{text:t.eduHd}),para(art.subtitle)));
  a.append(section(t.steps,list('ol',art.steps.map(s=>`${s.title}: ${s.text}`))));
  a.append(section(t.output,para(art.output)),section(t.timing,para(art.timing)));
  a.append(section(t.sources,list('ul',art.rule.docs)));
  footLeft=`${t.rule}: ${art.rule.ids.join(', ')} · ${t.fixture}: ${ex.fixture}`;
 }
 body.append(a);
 chromeText();setFoot(footLeft,t.ready);
 if(mounted){mounted.w=Math.floor(mounted.wrap.clientWidth);mounted.render();if(ro)ro.observe(mounted.wrap);}
}

function render(){if(!drawer)return;if(st.view==='article')renderArticle();else renderDirectory();}
// re-render in place keeping scroll and the focused control (language switch, example / tab change)
function rerender(){
 const fid=document.activeElement&&drawer.contains(document.activeElement)?document.activeElement.getAttribute('data-fid'):null,top=body.scrollTop,inDrawer=fid!=null;
 render();body.scrollTop=top;
 if(inDrawer){const n=drawer.querySelector(`[data-fid="${CSS.escape(fid)}"]`);if(n)n.focus({preventScroll:true});}
}

function showDirectory(o){
 const focusTopic=st.topic;st.view='dir';st.topic=null;render();
 if(o&&o.restore){body.scrollTop=st.dirScroll;const b=focusTopic&&drawer.querySelector(`[data-topic="${CSS.escape(focusTopic)}"]`);(b||drawer.querySelector('.mh-title')).focus({preventScroll:true});}
 else{body.scrollTop=0;headEl.querySelector('.mh-title').setAttribute('tabindex','-1');headEl.querySelector('.mh-title').focus({preventScroll:true});}
}
function showArticle(id){
 if(!allTopics(lang()).some(x=>x.id===id))return false;
 if(st.view==='dir')st.dirScroll=body?body.scrollTop:0;
 st.view='article';st.topic=id;st.lastTopic=id;st.verdict='accepted';st.ex={accepted:0,rejected:0};render();body.scrollTop=0;
 const h=body.querySelector('#mhArtTitle');if(h)h.focus({preventScroll:true});return true;
}

// ---------------------------------------------------------------- open / close / keys
function setExpanded(v){const b=document.getElementById('helpData');if(b){b.setAttribute('aria-expanded',String(v));b.setAttribute('aria-controls','helpDrawer');b.setAttribute('aria-haspopup','dialog');}}
function open(topicId){
 buildShell();
 if(!st.open){
  const a=document.activeElement;st.opener=a&&a!==document.body&&a!==document.documentElement?a:document.getElementById('helpData');
  st.open=true;drawer.hidden=false;setExpanded(true);
  if(topicId&&showArticle(topicId))return true;
  showDirectory();   // opening Help always starts at the directory
  return true;
 }
 if(topicId)return showArticle(topicId);
 return true;
}
function close(){
 if(!st.open)return;
 st.open=false;drawer.hidden=true;setExpanded(false);detachDiagram();
 const o=st.opener&&st.opener.isConnected?st.opener:document.getElementById('helpData');st.opener=null;
 if(o&&o.focus)o.focus({preventScroll:true});
}
function onDrawerKey(e){
 if(e.key==='Tab'){e.stopPropagation();return;}
 const tgt=e.target,typing=tgt&&(tgt.tagName==='INPUT'||tgt.tagName==='TEXTAREA');
 if(e.key==='Escape'){e.preventDefault();close();}
 else if(st.view==='article'&&((e.altKey&&e.key==='ArrowLeft')||(e.key==='Backspace'&&!typing))){e.preventDefault();showDirectory({restore:true});}
 else if(tgt&&tgt.getAttribute&&tgt.getAttribute('role')==='tab'&&(e.key==='ArrowRight'||e.key==='ArrowLeft')){
  const tabs=[...drawer.querySelectorAll('[role=tab]')];if(tabs.length>1){e.preventDefault();const n=tabs[(tabs.indexOf(tgt)+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length];st.verdict=n.dataset.verdict;rerender();const f=drawer.querySelector(`[data-fid="tab-${st.verdict}"]`);if(f)f.focus({preventScroll:true});}
 }
 e.stopPropagation();   // chart keys (arrows, space, R, End, drawing tools) must never act through the drawer
}
const editable=t=>t&&(t.isContentEditable||['INPUT','TEXTAREA','SELECT'].includes(t.tagName));
function onDocKey(e){
 if(e.defaultPrevented||e.ctrlKey||e.metaKey)return;
 if(e.key==='Escape'&&st.open&&!drawer.contains(e.target)){
  if(document.querySelector('dialog[open]')||editable(e.target))return;
  close();return;
 }
 if(e.key==='?'&&!e.altKey&&!editable(e.target)&&!document.querySelector('dialog[open]')){
  if(drawer&&drawer.contains(e.target)&&!st.open)return;
  e.preventDefault();e.stopPropagation();st.open?close():open();
 }
}
function onDocClick(e){
 const t=e.target&&e.target.closest?e.target:null;if(!t)return;
 const hb=t.closest('#helpData');
 if(hb){e.preventDefault();e.stopImmediatePropagation();if(st.open)close();else open();return;}   // replaces the old modal dialog
 const link=t.closest('[data-help-topic]');
 if(link){e.preventDefault();open(link.getAttribute('data-help-topic'));}
}
function boot(){
 document.addEventListener('click',onDocClick,true);
 document.addEventListener('keydown',onDocKey,true);
 new MutationObserver(()=>{if(st.open)rerender();}).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
 window.addEventListener('resize',()=>{if(st.open&&mounted&&mounted.wrap.isConnected){mounted.w=Math.floor(mounted.wrap.clientWidth);mounted.render();}});
}
const pub={
 open,close,isOpen:()=>st.open,
 current:()=>({open:st.open,view:st.open?st.view:'closed',topic:st.topic,verdict:st.verdict,example:st.ex[st.verdict],fixture:st.fixture,locale:lang()}),
 diagramModel:()=>st.model?JSON.parse(JSON.stringify({...st.model,rows:undefined})):null,
 topics:()=>allTopics(lang()),
 version:'help-ui-1.0'
};
return {core,pub,boot};
});
